"""
The four Fairy Trees of "Little Wing's Big Adventure" (421). Each takes its leaf when the hatchling itself hits it, once in a hundred
blows; the player's own count for nothing. A tree strikes back hard but cannot walk, and who fells it has twenty ghosts at the neck
and a poison in the blood: so the owner clears the guards away, looks on from some steps off, calls the hatchling back when it is
hurt, and leaves the tree for the next one before it falls.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from ..knowledge import Point
from .care import HEALS, POTIONS
from .control import PetControl
from .memory import PetMemory

log = logging.getLogger(__name__)

TREES, GHOST, FAIRY_LEAF = (27185, 27186, 27187, 27188), 27189, 4325
#: the tree is left at this share of its HP, and gone back to after so long: it mends about 130 HP a minute
LEFT_AT, MENDS_S = 0.35, 720.0
#: the owner stands so far off; the guards within this are cleared first, for so long at most
STANDS, GUARDS, CLEAR_S, FIGHT_S = 300.0, 1000.0, 300.0, 120.0
#: the hatchling goes in with at least this share of its HP; waited for as long as this
FRESH, MEND_S = 0.9, 300.0
#: the order is given again when it has not struck for so long
AGAIN_S = 6.0
#: one visit lasts no longer than this
VISIT_S = 1500.0
#: potions of a player who cannot heal the hatchling itself: bought when fewer are left, so many, and not asked for again so soon
POTIONS_LEAST, POTIONS_MOST, ASKS_AGAIN_S = 12, 40, 1800.0


class FairyTrees:
    """One character's hatchling at the trees. ``bring``: buys potions (item id -> count) where a merchant has them."""

    def __init__(self, hunter, keeper, bring: Callable[[dict[int, int]], object] = lambda goods: None,
                 memory: PetMemory | None = None):
        self.hunter = hunter
        self.keeper = keeper
        self.control: PetControl = keeper.control
        self.session = keeper.session
        self.bring = bring
        #: the trees that have their leaf, as far as it saw it, are in there
        self.memory = memory or PetMemory()
        #: when it was last at each; how often at any
        self._seen: dict[int, float] = {}
        self._asked_at = -1e9
        self.visits = 0

    @property
    def leaves(self) -> int:
        return self.session.item_count(FAIRY_LEAF)

    def next(self, now: float) -> int | None:
        """The tree to go to, ``None``: all of them still mend."""
        if len(TREES) - self.leaves < len(self.memory.fed):
            self.memory.fed = set()  # a new round of the quest
        open_ = [t for t in TREES if t not in self.memory.fed] or list(TREES)
        ripe = [t for t in open_ if now - self._seen.get(t, -1e9) >= MENDS_S]
        x, y, _ = self.session.position
        points = self.session.knowledge.spawn_points
        return min(ripe, key=lambda t: min((p.distance(x, y) for p in points(t)), default=1e9)) if ripe else None

    def visit(self, stop: Callable[[], bool]) -> bool:
        """To one tree and back off it; whether it took its leaf."""
        s, before = self.session, self.leaves
        tree = self.next(time.time())
        if tree is None:
            return False
        self._potions()
        hunter, must = self.hunter, self.hunter.must
        hunter.must = True  # the guards stand close together whatever the player would choose
        try:
            if hunter.go_to_monsters((tree,), interrupt=stop) is None:
                return False
            self.visits += 1
            self._at(tree, stop, before)
        finally:
            hunter.must = must
        self._seen[tree] = time.time()
        if self.leaves >= before:
            return False
        self.memory.fed |= {tree}
        log.info("%s has its leaf, %d left", s.knowledge.npc_name(tree), self.leaves)
        return True

    def _at(self, tree: int, stop: Callable[[], bool], before: int) -> None:
        s, control, until = self.session, self.control, time.time() + VISIT_S
        strikes_at = 0.0

        def over() -> bool:
            return stop() or s.world.dead or self.leaves < before or time.time() >= until

        while not over():
            npc = s.find_npc(tree)
            if npc is None:
                return  # somebody has felled it
            if self._guards(npc) and not self._clear(npc, over):
                return
            if not self._fit():
                control.follow(True)
                control.stop()
                if not self._mend(over):
                    return
                strikes_at = 0.0
                continue
            if s.distance(npc.x, npc.y) > 2 * STANDS:
                self.hunter.traveller.walk(Point(npc.x, npc.y, npc.z), arrive=STANDS, timeout=60.0, interrupt=over)
                strikes_at = 0.0
                if s.distance(npc.x, npc.y) > 2 * STANDS:
                    return
            if self._share(npc) <= LEFT_AT:
                break
            now, pet = time.time(), control.pet
            busy = pet.get("target_id") == npc.object_id and now - pet.get("attacking_until", 0.0) < AGAIN_S
            if not busy and now - strikes_at >= AGAIN_S:
                control.attack(npc.object_id)
                strikes_at = now
            self.keeper.care.drinks(now)
            s.pump(0.2)
        control.stop()
        control.follow(True)

    def _fit(self) -> bool:
        return self.control.obeys and not self.keeper.care.held_back()

    def _share(self, npc) -> float:
        """What is left of the tree, full while the server has told nothing."""
        entry = self.session.world.char.radar.entries.get(npc.object_id, {})
        return entry.get("cur_hp", 1) / entry["max_hp"] if entry.get("max_hp") else 1.0

    def _guards(self, npc) -> bool:
        ghost = self.session.find_npc(GHOST, near=Point(npc.x, npc.y, npc.z))
        return bool(self.hunter.fighter.attackers()) or ghost is not None and Point(ghost.x, ghost.y, ghost.z).distance(npc.x, npc.y) <= GUARDS

    def _clear(self, npc, over: Callable[[], bool]) -> bool:
        """The guards are the owner's work, with the hatchling at its side."""
        if self.hunter.fighter.attackers():
            self.hunter.fighter.defend(FIGHT_S)
        if self._guards(npc):
            self.hunter.hunt(Point(npc.x, npc.y, npc.z), until=lambda: over() or not self._guards(npc), timeout=CLEAR_S, monsters={GHOST})
        return not self._guards(npc)

    def _mend(self, over: Callable[[], bool]) -> bool:
        """Heal it, or raise it, and wait."""
        s, until = self.session, time.time() + MEND_S
        while not over() and time.time() < until:
            if self.control.obeys and self.keeper.care.health >= FRESH:
                return True
            if self.hunter.fighter.attackers():
                self.hunter.fighter.defend(FIGHT_S)
            self.keeper.tick(time.time(), calm=True)
            if self.control.obeys:
                self.keeper.care.drinks(time.time())
            s.pump(0.1)
        return self._fit() and not over()

    def _potions(self) -> None:
        s, now = self.session, time.time()
        heals = any(k.get("id", k.get("skill_id")) in HEALS for k in s.char.skills)
        left = sum(map(s.item_count, POTIONS))
        if heals or left >= POTIONS_LEAST or now - self._asked_at < ASKS_AGAIN_S:
            return
        self._asked_at = now
        self.bring({POTIONS[1]: POTIONS_MOST - left})


__all__ = ["TREES", "FairyTrees"]

"""
Who goes ahead to see whether a raid boss stands there (:class:`RaidScout`). As players did it: one or two go and look while
another gathers the party; beside a living boss they stay, which tells other parties that it is taken.
"""

from __future__ import annotations

import logging
import time

from ..knowledge import Point
from .book import Boss
from .memory import ALIVE, GONE, RaidMemory
from .road import NEARER, RaidRoad

log = logging.getLogger(__name__)

#: it looks for so long from one spot before it goes nearer, or says that the boss is gone
LOOK_S = 12.0
#: whoever of another party stands this near to the boss waits for it
WAITS = 2500.0
#: the word of the scout (the note of the command): the names of those who stand by it follow ``alive``
FOUGHT = "fought"


class RaidScout:
    """One look at one boss."""

    def __init__(self, session, traveller, boss: Boss, memory: RaidMemory | None = None):
        self.session = session
        self.traveller = traveller
        self.boss = boss
        self.memory = memory
        self.road = RaidRoad(boss, traveller.nav.geomap)

    def go(self) -> tuple[bool, str]:
        """To the boss and a look: (got there, ``alive`` / ``alive: Ann, Bob`` / ``fought`` / ``gone``, or why not)."""
        s = self.session
        start = Point(*map(int, s.position))
        known = self.road.knowledge.way_to(self.road.ground(), s.char.level) or {}
        if known.get("exit") and self.road.ground().distance(*s.position[:2]) > Point(*known["exit"]).distance(
                self.boss.spot.x, self.boss.spot.y):
            start = Point(*map(int, known["exit"]))
        spot = self.road.lookout(start)
        if spot is None:
            return False, "no way there"
        if not self.traveller.reach(spot, arrive=150.0) and not self._seen():
            return False, "did not get there"
        if not self._looks():
            nearer = self.road.before(Point(*map(int, s.position)), NEARER)
            if nearer is None or not self.traveller.walk(nearer, arrive=100.0, interrupt=lambda: bool(self._seen())) and not self._seen() \
                    or not self._looks():
                if self.road.ground().distance(*s.position[:2]) > 2 * NEARER:
                    return False, "did not get there"
                if self.memory is not None:
                    self.memory.saw(self.boss.npc_id, GONE)
                return True, GONE
        if self.memory is not None:
            self.memory.saw(self.boss.npc_id, ALIVE)
        if self._fought():
            return True, FOUGHT
        others = self._others()
        return True, f"{ALIVE}: {', '.join(others)}" if others else ALIVE

    def _seen(self) -> int:
        """The living boss in sight, 0: none."""
        s = self.session
        for oid, e in [*s.world._ignored_entries.items(), *s.char.radar.entries.items()]:
            npc = s.npcs.get(oid)
            if e.get("npc_id") == self.boss.npc_id and npc is not None and not npc.dead:
                return oid
        return 0

    def _looks(self) -> bool:
        until = time.time() + LOOK_S
        while not self._seen() and time.time() < until and not self.session.world.dead:
            self.session.idle(0.5)
        return bool(self._seen())

    def _ours(self) -> set[int]:
        party = self.session.party
        return {self.session.char.object_id, *(party.members if party is not None else ())}

    def _fought(self) -> bool:
        oid, now, ours = self._seen(), time.time(), self._ours()
        return any(target == oid and now - at < 30.0 and who not in ours
                   for who, (target, at) in list(self.session.player_targets.items())) if oid else False

    def _others(self) -> list[str]:
        """Who of no party of ours stands by the boss."""
        s, ours, spot = self.session, self._ours(), self.boss.spot
        names = ((s.player_info.get(oid) or {}).get("name") for oid, (x, y) in list(s.players.items())
                 if oid not in ours and spot.distance(x, y) <= WAITS)
        return sorted(n for n in names if n)

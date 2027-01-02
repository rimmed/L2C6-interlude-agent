"""
The crystal on a monster, in the middle of a fight: once, when it is at half of its HP or less. Whoever strikes the last blow then
has the chance that the crystal grows.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from .growth import CrystalGrowth
from .rules import CAST_MP, CAST_S, QUEST, REACH, WEAK

log = logging.getLogger(__name__)

#: of its own HP it needs so much to stop striking for it
HP_LEAST = 0.3
#: the server lets it be used again after so long; so often at a monster at most
AGAIN_S, TRIES = 3.5, 2


class SoulCatcher:
    """Called each round of a fight (:attr:`~l2_agent.combat.Fighter.catcher`): whether the character is at it, and does nothing else."""

    def __init__(self, session, growth: CrystalGrowth, use: Callable[[int], None]):
        self.session = session
        self.growth = growth
        #: sends the use of a thing of the bag
        self.use = use
        self._until = 0.0
        self._target, self._tries, self._at = 0, 0, 0.0
        self._had: dict[int, int] = {}
        self.used, self.grown = 0, 0

    def __call__(self, now: float) -> bool:
        """``True`` while the crystal is being used: no blow meanwhile, that would break it off."""
        if now < self._until:
            return True
        self._look()
        rules = self.growth.rules()
        s, target = self.session, self.session.world.target_id
        entry = s.world.char.radar.entries.get(target) if target else None
        if rules is None or entry is None or entry.get("npc_id") not in rules.monsters or not entry.get("max_hp") or entry.get("dead"):
            return False
        hp = entry.get("cur_hp") or 0
        if not 0 < hp <= WEAK * entry["max_hp"] or QUEST not in s.quests:
            return False
        one = self.growth.growing()
        if one is None or not rules.raises(entry["npc_id"], one):
            return False
        if target != self._target:
            self._target, self._tries = target, 0
        char = s.char
        if self._tries >= TRIES or now - self._at < AGAIN_S or char.cur_mp < CAST_MP or char.cur_hp < HP_LEAST * max(char.max_hp, 1) \
                or s.distance(entry["x"], entry["y"]) > REACH or s.executor.busy(now):
            return False
        item = next(iter(s.items_of(one)), None)
        if item is None:
            return False
        self._tries += 1
        self._at, self._until = now, now + CAST_S
        self.used += 1
        self.use(item["object_id"])
        return True

    def _look(self) -> None:
        """Note when it has grown."""
        carried = self.growth.bag.carried()
        if carried == self._had:
            return
        rules, before, self._had = self.growth.rules(), self._had, carried
        for i in before.keys() - carried.keys():
            if (after := rules.next(i)) in carried and after not in before:
                self.grown += 1
                self.growth.bag.kept["grown"] = int(self.growth.bag.kept.get("grown") or 0) + 1
                self.growth.choice.forget()
                log.info("The crystal has grown: %s, after %d uses", self.session.knowledge.item_name(after), self.used)
                self.used = 0


__all__ = ["SoulCatcher"]

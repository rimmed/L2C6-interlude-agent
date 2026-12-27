"""
Whether a crafter raises a healer of its own: it gives the crafter the mana the work takes (Recharge, from level 30 on).
"""

from __future__ import annotations

from dataclasses import replace

from ..config import CharacterConfig, State
from ..knowledge import Point
from .mana import RECHARGE
from .twink import TwinkWish

#: the mystic to begin with -> the first class that learns Recharge
HEALERS = {25: 29, 38: 42}
#: the level Recharge is learned at
RECHARGE_LEVEL = 30
#: raised, it is so many levels behind the crafter; it is played again when it falls back farther than the second
#: number. Over the last level it would need its second class, which it does not go for yet
BEHIND, TOO_FAR, LAST_LEVEL = 4, 8, 39
#: hours spent sitting for MP over the work from which on a player thinks of a healer: the keenest on money and the least
WAITED_H = (1.0, 4.0)


class HealerWish(TwinkWish):
    """The wish of the player behind the crafter ``main`` for a healer beside it."""

    SUFFIX = "h"

    def base(self) -> int:
        return sorted(HEALERS)[self._drawn("race") < 0.5]

    def profession(self) -> int:
        return HEALERS[self.base()]

    def reason(self) -> bool:
        """It has sat for MP long enough."""
        waited = State.load(self._state_path(self.main.account)).mana_waited / 3600.0
        return waited >= self._enough(WAITED_H)

    def grown(self) -> bool:
        """It can recharge the crafter as that one is now."""
        raised = State.load(self._state_path(self.account)).raised
        return raised > 0 and raised >= min(self._level() - TOO_FAR, LAST_LEVEL)

    def plays(self) -> bool:
        return self.due() and not self.grown() and self._its_turn()

    def cfg(self, main: CharacterConfig) -> CharacterConfig:
        """It plays by its own judgement, not by the mind's directives, until it can recharge."""
        level = min(max(self._level() - BEHIND, RECHARGE_LEVEL), LAST_LEVEL)
        return replace(super().cfg(main), mind=False, goal_level=level, goal_skill=RECHARGE)

    def meeting(self) -> Point | None:
        """Where the crafter left the game: the healer goes there before it is only a window beside it."""
        spot = self._status(self.main.account).get("position")
        return Point(*(int(v) for v in spot)) if spot else None

    def _level(self) -> int:
        """The crafter's."""
        return int(self._status(self.main.account).get("level") or 0)

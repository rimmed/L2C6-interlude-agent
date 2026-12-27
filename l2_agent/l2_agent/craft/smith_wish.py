"""
Whether a crafter raises a second dwarf: one book has no room for all that is worth making. For one player alone that is
rare; what the two do for one another is :mod:`.circle`'s.
"""

from __future__ import annotations

from dataclasses import replace

from ..config import CharacterConfig, State
from .twink import TwinkWish

DWARVEN_FIGHTER, ARTISAN = 53, 56
#: adena a day the recipes without a place in the book would have earned, from which on a player thinks of a second
#: dwarf: the keenest on money and the least (estimates)
PASSED = (100_000.0, 400_000.0)
#: without a mind it has no goal to stop at once it is an Artisan
NO_GOAL = 80


class SmithWish(TwinkWish):
    """The wish of the player behind the crafter ``main`` for a second dwarf."""

    SUFFIX = "s"
    ECONOMY_LEAST, PATIENCE_LEAST = 0.6, 0.55
    SHARE = (0.3, 0.5)

    def base(self) -> int:
        return DWARVEN_FIGHTER

    def profession(self) -> int:
        return ARTISAN

    def reason(self) -> bool:
        """The book is full, and what had no place in it was worth something."""
        passed = State.load(self._state_path(self.main.account)).recipes_passed
        return passed >= self._enough(PASSED)

    def grown(self) -> bool:
        """It crafts."""
        return int(self._status(self.account).get("class_id") or DWARVEN_FIGHTER) != DWARVEN_FIGHTER

    def plays(self) -> bool:
        """Grown it goes on having its sessions, unlike a healer."""
        return self.due() and self._its_turn()

    def cfg(self, main: CharacterConfig) -> CharacterConfig:
        cfg = replace(super().cfg(main), goal_level=NO_GOAL)
        return cfg if self.grown() else replace(cfg, mind=False)

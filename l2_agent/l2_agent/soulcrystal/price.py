"""
What a soul crystal is worth between players. No merchant has one: it costs the time it takes to grow, ten monsters for a stage
where one in ten makes it grow, and the crystals of gear Alexandria asks are the most anybody pays for stages 7 to 10.
"""

from __future__ import annotations

from collections.abc import Callable

from ..market.time_cost import HALF, KILLS_H, WHOLE
from .rules import FIELD_STAGE, Ability, SoulRules

#: the monsters that raise a crystal stand among others: so many of those killed are theirs (an estimate)
OF_THEM = 0.7
#: an hour of hunting when the service has not told: adena for each level
HOUR_PER_LEVEL = 2500.0
#: a stage only bosses give: the price of stage 10 that often for 11, 12, 13 (estimates, nobody has one)
OF_BOSSES = (4.0, 8.0, 16.0)
#: what a buyer pays of what the smith took for a weapon that has its ability already
RESOLD = 0.6


class CrystalPrice:
    """``value``: what one of an item is worth (for the crystals of gear)."""

    def __init__(self, rules: Callable[[], SoulRules | None], value: Callable[[int], float]):
        self.rules = rules
        self.value = value
        #: what one is worth by what it has seen on the market as well; by default only :meth:`worth`
        self.known: Callable[[int], float] = self.worth
        self._grown: dict[tuple[int, int, float], float] = {}

    def grown(self, start: int, stage: int, share: float = (HALF + WHOLE) / 2) -> float:
        """The time from ``start`` to ``stage`` in adena, ``share`` of it charged."""
        book = self.rules()
        if book is None or stage <= start:
            return 0.0
        key = start, stage, share
        if key not in self._grown:
            total = 0.0
            for n in range(start, min(stage, FIELD_STAGE)):
                hour = book.hours[n] if n < len(book.hours) and book.hours[n] else HOUR_PER_LEVEL * book.from_level[n]
                total += hour * share / (KILLS_H * OF_THEM * 0.1)
            self._grown[key] = total
        return self._grown[key]

    def exchange(self, item_id: int) -> float | None:
        """What Alexandria's crystal costs in crystals of gear, ``None``: she has no such."""
        book = self.rules()
        needs = book.offers.get(int(item_id)) if book is not None else None
        return sum(self.value(i) * n for i, n in needs.items()) or None if needs else None

    def worth(self, item_id: int) -> float:
        """What one is worth; 0: no soul crystal, or one of stage 0, which everybody gets for nothing."""
        book = self.rules()
        crystal = book.crystals.get(int(item_id)) if book is not None else None
        if crystal is None:
            return 0.0
        worth = self.grown(0, crystal.stage)
        if crystal.stage > FIELD_STAGE:
            return worth * OF_BOSSES[crystal.stage - FIELD_STAGE - 1]
        ready = self.exchange(item_id)
        return worth if ready is None else min(worth, ready)

    def weapon(self, ability: Ability) -> float:
        """What a weapon with its ability is worth: the plain one and a part of what it took."""
        return self.value(ability.weapon) + RESOLD * (self.worth(ability.crystal) + ability.adena + ability.gems * self.value(ability.gem))


__all__ = ["CrystalPrice"]

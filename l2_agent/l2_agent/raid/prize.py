"""
What the drop of a raid boss is worth to one character. Parties and clans of players went to many bosses for the drop, not
for the experience: a sword it would wear itself counts for more than its price.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..market.gear_wish import GREAT, WORTH_IT
from .book import Boss, Drop

#: a piece that makes the character so much stronger as :data:`GREAT` is worth this many prices more
OWN = 2.0
#: the drop is whole while the party is at most so many levels above the boss, and falls evenly to a tenth (Rates.ini)
FULL_TO, LEAST_FROM, LEAST = 5, 10, 0.1


def left_of_drop(above: int) -> float:
    """The share of the chance of an item for a killer so many levels above the boss."""
    return 1.0 - (1.0 - LEAST) * min(max(above - FULL_TO, 0) / (LEAST_FROM - FULL_TO), 1.0)


@dataclass(frozen=True)
class Prized:
    """One item of the drop in the eyes of the character."""

    item_id: int
    name: str
    chance: float
    #: adena for the average number that falls, with what it is worth to wear
    worth: float
    wears: bool


class RaidPrize:
    """The drop of a boss by the character's own gear and its own idea of the prices."""

    def __init__(self, knowledge, prices, rater=None):
        self.knowledge = knowledge
        self.prices = prices
        self.rater = rater

    def items(self, boss: Boss, level: int) -> list[Prized]:
        """What may fall for a party whose highest member has ``level``, the most worth first."""
        left = left_of_drop(level - boss.level)
        found = [self._item(d, left) for d in boss.drops]
        return sorted(found, key=lambda p: -p.chance * p.worth)

    def _item(self, drop: Drop, left: float) -> Prized:
        row = self.knowledge.item(drop.item_id) or {}
        better = 0.0
        if self.rater is not None and row.get("type") in ("Weapon", "Armor"):
            better = max(self.rater.better(row), 0.0)
        wears = better >= WORTH_IT
        each = max(self.prices.value(drop.item_id), 0.0) * (1.0 + (OWN * min(better / GREAT, 1.0) if wears else 0.0))
        return Prized(drop.item_id, row.get("name") or str(drop.item_id), drop.chance * left, each * drop.count, wears)

    def worth(self, boss: Boss, level: int, people: int) -> float:
        """The adena one of so many people may expect of the trip: what falls is shared or drawn for."""
        return sum(p.chance * p.worth for p in self.items(boss, level)) / max(people, 1)

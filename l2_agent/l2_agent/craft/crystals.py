"""
Crystals as goods. No merchant has them and no monster drops them: summoners need them for their servitors, crafters for
shots, and only who has Crystallize can make them. A crafter breaks gear the merchant would get half the price for, buys
such gear of players, and, when somebody looks for crystals, a piece of the merchant's as well.

    a piece of the merchants costs 650 to 675 adena a crystal, a crystal sells for about 750: a tenth is left
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import TYPE_CHECKING

from ..market.sources import CRYSTALS

if TYPE_CHECKING:
    from .planner import CraftPlanner

#: a crystal is offered for this much over its reference price (who breaks a piece itself pays 1.0 to 1.04)
ASK = 1.15
#: the chance that they sell where nobody was heard to ask for them, and the one it takes to buy a merchant's piece for it
SELLS, SURE = 0.35, 0.5
#: with so many of one grade for sale it makes no more; it pays players this share of what they bring
STOCK, PAYS = 60, 0.7
#: at most this share of its adena goes into one piece, which must bring so much more than it costs
SPENDS, MARGIN = 0.4, 1.08


class CrystalTrade:
    """What one crafter does with crystals beyond its own work."""

    def __init__(self, planner: CraftPlanner, for_sale: Callable[[int], int]):
        self.planner = planner
        self.sources, self.demand, self.session = planner.sources, planner.demand, planner.session
        #: how many of a crystal it has over its own need
        self.for_sale = for_sale

    def ask(self, crystal: int) -> int:
        """The price of one; what players paid of late counts, but not under what a merchant's piece costs."""
        prices = self.sources.prices
        ask = max(prices.ask(crystal), round(self.sources.knowledge.item_price(crystal) * ASK))
        return min(ask, self.sources.crystal_worth(crystal))

    def least(self, crystal: int) -> int:
        """Under this it sells none to a player: what one of a merchant's piece costs, 0 when it can break none."""
        grade = CRYSTALS[crystal]
        piece = self.sources.scrap(grade, 1) if self.planner.breaks(grade) else None
        return min(math.ceil(piece[1] / self.sources.crystals_in(piece[0])), self.ask(crystal)) if piece is not None else 0

    def keeps(self, crystal: int, need: int) -> int:
        """
        Of the ``need`` for its own work what it does not sell. While players look for crystals of a grade the merchants have
        gear of, no more than for a small batch: a new piece costs less than these bring. 2026-12-30 one broke a ring for
        sale, kept all of it for shots to come and would have bought the next three.
        """
        grade = CRYSTALS[crystal]
        if self.chance(crystal) < SURE or not self.planner.breaks(grade) or self.sources.scrap(grade, 1) is None:
            return need
        return min(need, self.planner.small_batch(crystal))

    def chance(self, crystal: int) -> float:
        return self.demand.chance(crystal, SELLS)

    def room(self, crystal: int) -> int:
        return max(STOCK - self.for_sale(crystal), 0)

    def _brings(self, crystal: int, count: int) -> float:
        """What ``count`` more of them bring on the average: those that do not sell go to the merchant."""
        npc, sold = self.sources.prices.npc_buys(crystal), min(count, self.room(crystal))
        return count * npc + sold * self.chance(crystal) * max(self.ask(crystal) - npc, 0)

    def to_break(self, vendored: set[int]) -> list[dict]:
        """The pieces of the bag among ``vendored`` (item ids that would go to the merchant) that bring more as crystals."""
        out = []
        for grade, crystal in ((g, c) for c, g in CRYSTALS.items() if self.planner.breaks(g)):
            for item in self.planner.spare(grade):
                inside = self.sources.crystals_in(item["item_id"])
                if item["item_id"] in vendored and self._brings(crystal, inside) > self.sources.prices.npc_buys(item["item_id"]):
                    out.append(item)
        return out

    def piece(self) -> tuple[int, int, float] | None:
        """A piece of the merchants here worth breaking for sale: (the item, its price, the gain expected)."""
        found = []
        for crystal, grade in CRYSTALS.items():
            if not self.planner.breaks(grade) or self.chance(crystal) < SURE or self.for_sale(crystal) * 2 > STOCK:
                continue
            piece = self.sources.scrap(grade, 1)
            if piece is None or piece[1] > self.session.adena * SPENDS:
                continue
            inside = self.sources.crystals_in(piece[0])
            if min(inside, self.room(crystal)) * self.ask(crystal) >= piece[1] * MARGIN:
                gain = self._brings(crystal, inside) - piece[1]
                found.append((max(gain, (self.ask(crystal) * inside - piece[1]) * self.chance(crystal)), piece[0], int(piece[1])))
        gain, item_id, price = max(found, default=(0.0, 0, 0))
        return (item_id, price, gain) if item_id else None

    def scrap_worth(self, item_id: int) -> int:
        """What a player's piece is worth to it for the crystals it would sell, 0: nothing, or nobody looks for them."""
        row = self.sources.knowledge.item(item_id)
        grade = row["crystal_type"] if row is not None else None
        crystal = next((c for c, g in CRYSTALS.items() if g == grade), 0)
        inside = self.sources.crystals_in(item_id) if crystal and self.planner.breaks(grade) else 0
        if not 0 < inside <= self.room(crystal) or self.chance(crystal) < SURE:
            return 0
        worth = int(self._brings(crystal, inside) * PAYS)
        return worth if worth > self.sources.prices.npc_buys(item_id) else 0

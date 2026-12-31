"""
Where a thing comes from and what it costs there: the merchants of the town, the players, or, for a crystal, the gear
that breaks into it. Crystals drop from no monster and no merchant has them: somebody has to break gear.
"""

from __future__ import annotations

from collections.abc import Callable

from ..knowledge import GRADED_SHOTS
from .disposition import UNDER_MERCHANT
from .places import MARKETS
from .prices import NPC_TAX, PriceBook
from .time_cost import bench
from .town_shops import TownShops

#: the crystals and the grades of the gear they come from
CRYSTALS = {1458: "D", 1459: "C", 1460: "B", 1461: "A", 1462: "S"}
#: shots no merchant sells are worth this much more than the merchants' price would be
SHOTS_SCARCE = 1.25
#: ... and a crystal so much more than its reference price, to who cannot break gear
CRYSTAL_SCARCE = 1.25


class ItemSources:
    """The ways one character can get a thing, at its own prices."""

    def __init__(self, knowledge, prices: PriceBook, shops: TownShops, town: Callable[[], str]):
        self.knowledge = knowledge
        self.prices = prices
        self.shops = shops
        #: the market town in reach, "": none
        self.town = town

    def merchant(self, item_id: int) -> float | None:
        """What a merchant of the town takes for one, with the tax; ``None``: none has it."""
        price = self.shops.goods(self.town()).get(int(item_id))
        return None if price is None else price * NPC_TAX

    def cost(self, item_id: int) -> float:
        """
        What it takes to get one, and so what one in the bag is worth: the price of the merchant (for a crystal, of the
        gear to break), or what the players were seen to take when that is less.
        """
        here, value = self.merchant(item_id), self.prices.value(item_id)
        if here is None and item_id in CRYSTALS:
            piece = self.scrap(CRYSTALS[item_id], 1)
            here = piece[1] / self.crystals_in(piece[0]) if piece is not None else None
        return value if here is None else min(here, value) if self.prices.market(item_id) is not None else here

    def crystal_worth(self, crystal: int) -> int:
        """The most who needs a crystal and cannot break gear pays for it: everybody knows no merchant has them."""
        cost = self.prices.cost_of(crystal)
        if cost is not None:
            return round(cost.most)
        return round(self.knowledge.item_price(crystal) * CRYSTAL_SCARCE)

    def work(self, recipe) -> float:
        """What the time at the bench costs for one run, where the cost of its product is known."""
        return bench(recipe.mp) if self.prices.cost(recipe.product_id) is not None else 0.0

    def scarce(self, item_id: int) -> bool:
        """Whether it is a shot of a grade that no merchant sells."""
        return item_id in GRADED_SHOTS and not self.knowledge.sellers_of(item_id)

    def worth(self, item_id: int) -> float:
        """
        The most a player pays who needs the thing: a little under the merchant, whether one stands here or it would
        have to be fetched from another town. For shots no merchant has a little over what one would take, and everybody
        knows that price: 2026-12-27 two of seven crafters took it for 9 instead of 10, would not ask over 10 for what
        costs 11 with the margin, and made none. What it takes to get one says how much that is, where that is known.
        """
        cost = self.prices.cost_of(item_id)
        if cost is not None:
            return cost.most
        if self.scarce(item_id):
            return self.knowledge.item_price(item_id) * NPC_TAX * SHOTS_SCARCE
        return (self.merchant(item_id) or self.prices.npc_sells(item_id)) * UNDER_MERCHANT

    def gear(self) -> set[int]:
        """The gear the merchants of any market town sell."""
        return {i for town in MARKETS for i in self.shops.gear(town)}

    def crystals_in(self, item_id: int) -> int:
        """How many crystals a piece of gear breaks into."""
        row = self.knowledge.item(int(item_id))
        return int(row.get("crystal_count") or 0) if row is not None and row["type"] in ("Weapon", "Armor") else 0

    def scrap(self, grade: str, crystals: int) -> tuple[int, float] | None:
        """The piece of ``grade`` the town's merchants sell cheapest with ``crystals`` in it, and its price."""
        found = []
        # the town is asked for once: who runs may leave its reach between two pieces
        for item_id, price in self.shops.gear(self.town()).items():
            row = self.knowledge.item(item_id)
            if row is not None and row["crystal_type"] == grade and self.crystals_in(item_id) >= crystals:
                found.append((price * NPC_TAX, item_id))
        price, item_id = min(found, default=(0.0, 0))
        return (item_id, price) if item_id else None

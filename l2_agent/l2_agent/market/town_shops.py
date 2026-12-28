"""
What the merchants of the market towns sell. The towns differ: Gludin has few pieces of a grade, Gludio and Dion more,
Giran the most, so a thing its own town lacks is worth more to a player there. Every player can look it up; what the
other players pay each agent finds out by itself (:class:`~.prices.PriceBook`).
"""

from __future__ import annotations

from ..knowledge import Area
from .places import MARKETS

#: half of the side of the square around a market spot whose merchants are the town's
TOWN = 5000


class TownShops:
    """The goods of the merchants, town by town."""

    def __init__(self, knowledge):
        self.knowledge = knowledge
        #: town -> item id -> the price before the tax; filled when the reference answers
        self._goods: dict[str, dict[int, float]] = {}
        self._gear: dict[str, dict[int, float]] = {}

    def gear(self, town: str) -> dict[int, float]:
        """The weapons and the armor among the :meth:`goods` of ``town``."""
        if town not in self._gear:
            goods = self.goods(town)
            if not goods:
                return {}
            self._gear[town] = {i: p for i, p in goods.items() if self.knowledge.item(i)["type"] in ("Weapon", "Armor")}
        return self._gear[town]

    def goods(self, town: str) -> dict[int, float]:
        """All the merchants of ``town`` sell (item id -> price before the tax)."""
        if town not in self._goods:
            k, spot = self.knowledge, MARKETS.get(town)
            if spot is None:
                return {}
            area = Area(town, spot.x - TOWN, spot.x + TOWN, spot.y - TOWN, spot.y + TOWN)
            merchants = sorted({int(n["npc_id"]) for n in k.npcs_in(area, ("Merchant",))})
            rows = k.buylist_rows(npc_ids=merchants) if merchants else []
            if not rows:
                return {}  # the reference is unavailable: asked again next time
            found: dict[int, float] = {}
            for row in rows:
                item_id = int(row["item_id"])
                item = k.item(item_id)
                if item is None:
                    continue
                price = row["price"] if row["price"] is not None and row["price"] == row["price"] else item["price"]
                if price and price == price:
                    found[item_id] = min(float(price), found.get(item_id, float("inf")))
            self._goods[town] = found
        return self._goods[town]

    def all_gear(self) -> set[int]:
        return {item_id for town in MARKETS for item_id in self.gear(town)}

    def price(self, item_id: int, town: str) -> float | None:
        """What the merchants of ``town`` ask before the tax, ``None``: none sells it."""
        return self.gear(town).get(int(item_id))

    def sells(self, item_id: int) -> bool:
        """Whether the merchants of any market town sell it."""
        return any(int(item_id) in self.gear(town) for town in MARKETS)

    def elsewhere(self, item_id: int, town: str) -> tuple[str, float] | None:
        """The town other than ``town`` whose merchants sell it cheapest (the nearest of them), and the price before the tax."""
        found = [(t, p) for t in MARKETS if t != town and (p := self.price(item_id, t)) is not None]
        here = MARKETS.get(town)
        return min(found, key=lambda f: (f[1], MARKETS[f[0]].distance(here.x, here.y) if here else 0.0), default=None)

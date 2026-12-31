"""
What a thing costs: the cheapest way to get it, down to the raw resources and the time they take.

    buy     a merchant's price with the tax
    hunt    the time to get a piece of a monster (:mod:`.time_cost`)
    craft   all the ingredients, each at its own cost, over the chance to succeed, and the time at the bench
    break   a crystal: the cheapest piece of gear of its grade, bought or crafted, over the crystals in it

The user's rule (2026-12-31): nothing is worth less than the resources it is made of and the time to obtain them. The same for
everybody, so the knowledge service works it out once.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping

from ..knowledge import Cost
from .prices import NPC_BUYS_AT
from .time_cost import HALF, WHOLE, TimeCost, bench

#: crystal -> the grade of the gear it comes from
CRYSTAL_GRADES = {1458: "D", 1459: "C", 1460: "B", 1461: "A", 1462: "S"}
#: what a player who cannot craft pays over the whole cost of a thing somebody has to make
MAKER = 1.15
#: what counts as cheaper: the rounds stop when nothing changes by more
STEP = 1e-6


class CostPrice:
    """The cost of every thing of the game."""

    def __init__(self, time: TimeCost, sold: Mapping[int, float], recipes: Iterable[dict],
                 crystals: Mapping[int, tuple[str, int]], materials: set[int], npc_pays: Callable[[int], float]):
        """
        ``sold``: what the merchants ask, with the tax; ``crystals``: gear -> its grade and the crystals in it; ``materials``: what is
        gathered for a craft however seldom it falls; ``recipes`` as :meth:`l2_agent.knowledge.Knowledge.recipes` gives them.
        """
        self.time, self.sold, self.recipes, self.crystals = time, sold, list(recipes), crystals
        self.materials, self.npc_pays = materials, npc_pays
        self._makeable = {int(r["product_id"]) for r in self.recipes} | CRYSTAL_GRADES.keys()

    def table(self, items: Iterable[int]) -> dict[int, Cost]:
        """The cost of ``items``; one without a way to get it (a reward of a quest) is left out."""
        items = set(items)
        least, most = self._ways(items, HALF), self._ways(items, WHOLE)
        return {i: Cost(price, max(most[i][0] * (MAKER if most[i][1] in ("craft", "break") else 1.0), price), way)
                for i, (price, way) in least.items() if i in most}

    def _ways(self, items: set[int], share: float) -> dict[int, tuple[float, str]]:
        """Item id -> (its cost, the way), an hour of hunting charged by ``share``."""
        found: dict[int, tuple[float, str]] = {}

        def offer(item_id: int, price: float, way: str) -> bool:
            if item_id not in items or item_id in found and price >= found[item_id][0] - STEP:
                return False
            found[item_id] = price, way
            return True

        for item_id in items:
            if item_id in self.sold:
                offer(item_id, self.sold[item_id], "buy")
            hunt = self.time.hunt(item_id)
            if hunt is not None and (not hunt.rare or item_id in self.materials):  # the merchant gives that much for it anyway
                offer(item_id, max(hunt.price(share), self.npc_pays(item_id)), "hunt")
        changed = True
        while changed:  # until no recipe and no piece to break is cheaper than what is known
            changed = False
            for r in self.recipes:
                goods = [(self._part(found, int(i["item_id"])), int(i["count"])) for i in r["ingredients"]]
                made = int(r["product_count"]) * int(r["success_rate"]) / 100.0
                if made > 0 and all(cost > 0 for cost, _ in goods):
                    price = (sum(cost * n for cost, n in goods) + bench(float(r["mp"]))) / made
                    changed |= offer(int(r["product_id"]), price, "craft")
            for crystal, grade in CRYSTAL_GRADES.items():
                pieces = [found[i][0] / n for i, (g, n) in self.crystals.items() if g == grade and n > 0 and i in found]
                if pieces:
                    changed |= offer(crystal, min(pieces), "break")
        return found

    def _part(self, found: dict[int, tuple[float, str]], item_id: int) -> float:
        """
        What an ingredient costs; 0: not known, or not yet. The recipe itself, which gear of the B grade and up takes as an
        ingredient, counts its reference price: nobody hunts for one.
        """
        if item_id in found:
            return found[item_id][0]
        return 0.0 if item_id in self._makeable or item_id in self.materials else self.npc_pays(item_id) / NPC_BUYS_AT

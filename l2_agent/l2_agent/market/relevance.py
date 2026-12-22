"""
How much an item matters to one character, 0-1: what decides which prices its memory keeps when it is full
(:meth:`PriceBook.forget`). A player remembers the prices of what they carry, want, loot and can wear; the price of a
thing they once saw in passing, for a grade they cannot use, goes first.

    relevance = min(1, held 0.5 + wanted 0.5 + on its spot 0.3 + its grade 0.2 + own deal 0.2 + hoarder 0.1)
                (a trader: at least 0.3 for every material)

The weights are estimates; ``testing/price_memory_sim.py`` compares them.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

#: the grade a character uses from its level on (Interlude)
GRADE_FROM = (("S", 76), ("A", 61), ("B", 52), ("C", 40), ("D", 20))
WEIGHTS = {"held": 0.5, "wanted": 0.5, "spot": 0.3, "grade": 0.2, "own_deal": 0.2, "hoard": 0.1, "trader_floor": 0.3}
#: the monsters within this of the hunting spot make its loot
SPOT_RADIUS = 3000.0


def grade_for(level: int) -> str | None:
    """The grade a character of ``level`` wears; ``None`` under 20."""
    return next((g for g, lv in GRADE_FROM if level >= lv), None)


@dataclass
class Context:
    """What the character has and does now."""

    held: set[int] = field(default_factory=set)  # in the bag (and the warehouse, when known)
    wanted: set[int] = field(default_factory=set)  # it would buy them
    spot: set[int] = field(default_factory=set)  # the monsters of its hunting spot drop or give them to a spoil
    level: int = 1
    hoard: float = 0.5  # 0-1: a hoarder keeps (and remembers) what it has
    trader: bool = False


class Relevance:
    """The relevance of items to one character: ``score(item_id, context, own_deal)``."""

    def __init__(self, grade_of: Callable[[int], str | None], is_material: Callable[[int], bool],
                 weights: dict[str, float] | None = None):
        self.grade_of = grade_of
        self.is_material = is_material
        self.w = {**WEIGHTS, **(weights or {})}

    def parts(self, item_id: int, ctx: Context, own_deal: bool = False) -> dict[str, float]:
        """Each part that counts for the item (for the tests and the simulation's report)."""
        w, out = self.w, {}
        if item_id in ctx.held:
            out["held"] = w["held"]
            if ctx.hoard > 0.6:
                out["hoard"] = w["hoard"]
        if item_id in ctx.wanted:
            out["wanted"] = w["wanted"]
        if item_id in ctx.spot:
            out["spot"] = w["spot"]
        grade = self.grade_of(item_id)
        if grade is not None and grade == grade_for(ctx.level):
            out["grade"] = w["grade"]
        if own_deal:
            out["own_deal"] = w["own_deal"]
        return out

    def score(self, item_id: int, ctx: Context, own_deal: bool = False) -> float:
        total = sum(self.parts(item_id, ctx, own_deal).values())
        if ctx.trader and self.is_material(item_id):
            total = max(total, self.w["trader_floor"])
        return min(total, 1.0)


def importance(strength: float, relevance: float, price: int) -> float:
    """What a remembered item is worth keeping: fresh, relevant to the character, dear."""
    return strength * (0.2 + relevance) * (1.0 + 0.3 * math.log10(max(price, 1)))


def spot_items(npcs, spawns, x: float, y: float, radius: float = SPOT_RADIUS) -> set[int]:
    """What the monsters spawned within ``radius`` of (x, y) drop or give to a spoil (the datapack's lists)."""
    near = spawns[((spawns.cx - x) ** 2 + (spawns.cy - y) ** 2) <= radius * radius]
    out: set[int] = set()
    for npc_id in set(near["npc_id"]):
        if npc_id not in npcs.index or "drop_list" not in npcs.columns:
            continue
        row = npcs.loc[npc_id]
        for column in ("drop_list", "spoil_list"):
            for entry in row[column] if row[column] is not None else ():
                if int(entry["item_id"]) != 57:
                    out.add(int(entry["item_id"]))
    return out

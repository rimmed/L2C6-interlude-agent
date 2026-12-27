"""What the crafters get (``grants.json``, from ``Recipes.xml``): recipes, materials, and what they have to buy of others."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

FILE = Path(__file__).with_name("grants.json")


@dataclass(frozen=True)
class Grant:
    """One crafter: which of the two of its grade, and its things (item id -> count)."""

    grade: str
    dwarf: int
    level: int
    class_id: int
    #: the items of the recipes it learns, those of its parts too
    recipes: tuple[int, ...]
    #: all it gets, a scroll of every recipe to learn among them
    items: dict[int, int]
    #: what it lacks on purpose: an ordinary agent of its grade has it for sale
    sold_by_others: dict[int, int]

    @property
    def materials(self) -> set[int]:
        """What may lie in its warehouse: everything but the scrolls."""
        return set(self.items) - set(self.recipes)

    def left(self) -> dict[int, int]:
        """What is left in the bag once the recipes are learned."""
        return {i: n - (i in self.recipes) for i, n in self.items.items() if n > (i in self.recipes)}


@cache
def grants() -> dict[tuple[str, int], Grant]:
    """The crafters by (grade, number)."""
    out = {}
    for row in json.loads(FILE.read_text(encoding="utf-8")):
        things = [{int(i["item_id"]): int(i["count"]) for i in row[what]} for what in ("items", "sold_by_others")]
        out[row["grade"], row["dwarf"]] = Grant(row["grade"], row["dwarf"], row["level"], row["class_id"],
                                                tuple(int(r["item_id"]) for r in row["recipes"]), *things)
    return out

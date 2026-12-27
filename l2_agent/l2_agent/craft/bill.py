"""One thing taken apart: the parts to make first, what of it is in the bag already and what has to be got."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

from .recipes import Recipe


@dataclass(frozen=True)
class Step:
    """One recipe of a bill, made ``runs`` times."""

    recipe: Recipe
    runs: int


@dataclass
class Bill:
    """What ``runs`` of a recipe take."""

    recipe: Recipe
    runs: int
    #: the work in its order: the parts, then the thing itself
    steps: list[Step] = field(default_factory=list)
    #: what of the bag goes into it, and what is missing (item id -> count)
    taken: dict[int, int] = field(default_factory=dict)
    lacks: dict[int, int] = field(default_factory=dict)

    @classmethod
    def of(cls, recipe: Recipe, runs: int, maker: Callable[[int], Recipe | None] = lambda _item_id: None,
           have: Callable[[int], int] = lambda _item_id: 0) -> "Bill":
        """
        ``maker``: the recipe to make a part by, ``None`` for what is got as it is; ``have``: how many are in the bag.
        What is in the bag is used before anything is made or got.
        """
        bill = cls(recipe, runs)
        left: dict[int, int] = {}
        made: dict[int, int] = {}  # product -> runs
        done: list[Recipe] = []  # every part before what it goes into

        def add(r: Recipe, times: int, inside: frozenset[int]) -> None:
            made[r.product_id] = made.get(r.product_id, 0) + times
            for item_id, count in r.ingredients:
                need = count * times
                use = min(left.setdefault(item_id, have(item_id)), need)
                if use:
                    left[item_id] -= use
                    bill.taken[item_id] = bill.taken.get(item_id, 0) + use
                need -= use
                part = maker(item_id) if need and item_id not in inside else None
                if part is not None:
                    pieces = part.product_count * part.success_rate / 100.0
                    more = math.ceil(need / pieces)
                    add(part, more, inside | {item_id})
                    left[item_id] += int(more * pieces) - need
                elif need:
                    bill.lacks[item_id] = bill.lacks.get(item_id, 0) + need

        def order(r: Recipe, inside: frozenset[int]) -> None:
            for item_id, _ in r.ingredients:
                part = maker(item_id) if item_id in made and item_id not in inside else None
                if part is not None and part not in done:
                    order(part, inside | {item_id})
            done.append(r)

        root = frozenset({recipe.product_id})
        add(recipe, runs, root)
        order(recipe, root)
        bill.steps = [Step(r, made[r.product_id]) for r in done]
        # what a part's runs make over its need was used as well, but is no goods of the bag
        bill.taken = {i: min(n, have(i)) for i, n in bill.taken.items() if min(n, have(i)) > 0}
        return bill

    @property
    def mp(self) -> int:
        return sum(step.recipe.mp * step.runs for step in self.steps)

    @property
    def parts(self) -> dict[int, int]:
        """What it makes on the way (item id -> count)."""
        return {s.recipe.product_id: s.runs * s.recipe.product_count for s in self.steps[:-1]}

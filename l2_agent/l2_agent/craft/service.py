"""Work for others: which recipes a crafter puts into its craft store, and what it takes for a run."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from .planner import CraftPlanner
from .recipes import Recipe

#: the lines the window of a customer shows
OFFERED = 20
#: the crafter takes this share of what the customer saves against the finished thing: a modest one, a keen one
SHARE = (0.25, 0.5)
#: ... and at least this share of what its own work would bring it for the same MP: that work has to be sold yet
OWN_WORK = 0.5
#: a fee under this is no work worth sitting for (adena)
FEE_LEAST = 100
#: a stay without a customer lowers its fees by a tenth, one with several raises them; within these bounds
NOBODY_CAME, BUSY, RATE = 0.9, 1.1, (0.4, 1.3)
#: a fee agreed on in the chat holds as long (seconds)
PROMISED_S = 1800.0
#: so many jobs in one stay are a queue
QUEUE = 3
#: a stay this long without a customer was in vain; after this long half of that is forgotten
VAIN_FROM_S, VAIN_HALF_S = 600.0, 3600.0
#: the runs it hopes for in one stay when somebody asks for the work, and the chance that a customer comes for a thing nobody
#: was heard to ask for. On 2026-12-30 24 of 267 players had the goods for any recipe their dwarves knew (both estimates)
HOPED, UNASKED = 3, 0.15


@dataclass(frozen=True)
class Offer:
    """One line of the craft store."""

    recipe: Recipe
    #: for one run, whether it works or not
    fee: int


class CraftService:
    """What one crafter does for others."""

    def __init__(self, planner: CraftPlanner, clock: Callable[[], float] = time.time):
        self.planner = planner
        self.clock = clock
        #: what the customers taught it about its fees
        self.rate = 1.0
        self._vain = (0.0, 0.0)
        #: product -> (the fee agreed on in the chat, until when)
        self.promised: dict[int, tuple[int, float]] = {}

    def promise(self, item_id: int, fee: int) -> None:
        """It agreed to make the thing for ``fee``: its store asks no more for a while."""
        self.promised[int(item_id)] = int(fee), self.clock() + PROMISED_S

    def _promised(self, recipe: Recipe) -> int:
        fee, until = self.promised.get(recipe.product_id, (0, 0.0))
        return fee if self.clock() < until else 0

    def saving(self, recipe: Recipe) -> float:
        """What a run saves who has the goods: the finished thing in a store against what the goods would bring."""
        planner = self.planner
        made = recipe.product_count * recipe.success_rate / 100.0
        return planner.sources.worth(recipe.product_id) * made - sum(planner.unit(i) * n for i, n in recipe.ingredients)

    def fee(self, recipe: Recipe, mp_worth: float = 0.0) -> int:
        """
        What it takes for one run, 0: nobody would come out ahead. ``mp_worth``: what a point of MP is worth to it
        (:meth:`own_work`).
        """
        saving, economy = self.saving(recipe), self.planner.sources.prices.economy
        share = (SHARE[0] + (SHARE[1] - SHARE[0]) * economy) * self.rate
        fee = max(saving * share, mp_worth * recipe.mp)
        return _round(fee) if FEE_LEAST <= fee < saving else 0

    def own_work(self) -> float:
        """What a point of MP brings at its own bench."""
        order = self.planner.order()
        return 0.0 if order is None or order.own else OWN_WORK * order.gain / (order.recipe.mp * order.runs)

    def offers(self) -> list[Offer]:
        """What it puts up, the most promising first: what it can make and somebody would order."""
        planner, char = self.planner, self.planner.session.char
        found, mp_worth = [], self.own_work()
        for recipe in planner.book.known():
            if recipe.mp > (char.max_mp or 0) or planner.book.refusal(recipe):
                continue
            if fee := (promised := self._promised(recipe)) or self.fee(recipe, mp_worth):  # what was agreed on first
                found.append((float("inf") if promised else self._hoped(Offer(recipe, fee)), recipe.id, Offer(recipe, fee)))
        return [offer for *_, offer in sorted(found, key=lambda f: (-f[0], f[1]))[:OFFERED]]

    def hoped(self, offers: list[Offer]) -> float:
        """What a stay with ``offers`` may bring (adena): more for what players ask for."""
        return HOPED * max(map(self._hoped, offers), default=0.0)

    def _hoped(self, offer: Offer) -> float:
        item_id = offer.recipe.product_id
        return offer.fee * self.planner.interest(item_id) * self.planner.demand.chance(item_id, UNASKED)

    def stayed(self, seconds: float, jobs: list[dict]) -> None:
        """A stay is over: what it says about the fees and about the next one."""
        self._vain = (0.0, 0.0) if jobs else (self.vain() + min(seconds / VAIN_FROM_S, 1.0), self.clock())
        if jobs or seconds >= VAIN_FROM_S:
            factor = NOBODY_CAME if not jobs else BUSY if len(jobs) >= QUEUE else 1.0
            self.rate = min(max(self.rate * factor, RATE[0]), RATE[1])

    def vain(self) -> float:
        """How many stays nobody came to since the last customer, the older ones fading; a short one is a part of one."""
        count, at = self._vain
        return count * 0.5 ** ((self.clock() - at) / VAIN_HALF_S)


def _round(fee: float) -> int:
    """A fee as a player writes it: two digits and zeros."""
    step = 10 ** max(len(str(int(fee))) - 2, 0)
    return int(fee // step * step)

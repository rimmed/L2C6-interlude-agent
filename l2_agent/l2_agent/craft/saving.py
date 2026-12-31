"""
A crafter keeps the adena its work needs: the price of the first batch, and once it works, of the next one. 2026-12-30: four
of eleven dwarves with a shot recipe made none for lack of 28 800 adena, three earned 35 000 to 60 000 an hour and
spent it on gear.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from ..income import Income
from .planner import CraftPlanner, Start

#: hours of hunting it saves for at most: the impatient and the patient
HOURS = (3.0, 9.0)
#: how long one look at the goods and their prices holds (seconds)
LOOKED_S = 120.0


class WorkSaving:
    """What one crafter saves for. ``patience``: 0 to 1; ``other``: adena put aside for something else."""

    def __init__(self, planner: CraftPlanner, income: Income, patience: float = 0.5,
                 other: Callable[[], int] = lambda: 0, clock: Callable[[], float] = time.time):
        self.planner = planner
        self.income = income
        self.patience = patience
        self.other = other
        self.clock = clock
        self._start: Start | None = None
        self._looked = -LOOKED_S

    def start(self) -> Start | None:
        """
        The batch it saves for. Out of the reach of a market it goes on with what it had in mind there: the prices are not
        to be seen.
        """
        if self.clock() - self._looked >= LOOKED_S and self.planner.sources.town():
            self._looked, self._start = self.clock(), self.planner.start()
        return self._start

    def knows(self) -> bool:
        """Whether it has looked at the goods and their prices since it came into the game."""
        return self._looked >= 0.0

    def lacks(self) -> int:
        """The adena still missing for the batch, 0: it has enough or saves for nothing."""
        start = self.start()
        lacks = start.purse - self._has() if start is not None else 0
        return lacks if 0 < lacks <= self._reach() else 0

    def saved(self) -> int:
        """The adena its gear must leave."""
        start = self.start()
        if start is None or start.fresh - self._has() > self._reach():
            return 0  # it would take too long: rather better gear first
        return min(start.fresh, self._has())

    def _has(self) -> int:
        return max(self.planner.session.adena - self.other(), 0)

    def _reach(self) -> float:
        """What it earns in the time it has the patience for."""
        return (HOURS[0] + (HOURS[1] - HOURS[0]) * self.patience) * self.income.an_hour()

"""
When a crafter puts its work before the hunt: while the players look for the shots it can make. 2026-12-31: 12 of 400 agents
knew the Soulshot D, the fighters used eight times what was made, every batch was gone in two minutes, and the twelve spent an
eighth of their time at the bench and half of it out hunting.

It is still a player, who decides for itself: how much of the time goes into the work is up to its ``economy``, about half for
the typical one, in long pieces, and next to nothing for who does not care for trade.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable

from .planner import CraftPlanner

#: what counts as work
WORK_STEPS = frozenset(("craft", "work_trip", "crystallize", "market_sell"))
#: a typical player works until this share of the time went into it, and again when it has fallen to the other one (estimates);
#: it goes with the ``economy`` of the player, up to the last
WORKS_TO, WORKS_FROM, WORKS_MOST = 0.65, 0.45, 0.9
#: ... of so many seconds, and of no less than so many at the beginning
WINDOW_S, LEAST_S = 3 * 3600.0, 1800.0
#: a market where it found nothing to work with: not again before so many seconds
NO_WORK_S = 1800.0
#: how much it likes the work then, and the rest of what it could do beside it
WORK_LIKED, REST_LIKED = 0.97, 0.6
#: what does not wait for the work: its class, skills, supplies, what makes the work possible, and others who count on it
FIRST = frozenset(("change", "skills", "books", "shop", "shots", "recipe", "stockroom", "handover", "crystallize", "clan", "mind",
                   "craft_order", "offline_shop"))


class WorkDay:
    """The time one crafter gives its work. ``economy``: how much it cares for trade, 0 to 1."""

    def __init__(self, planner: CraftPlanner, economy: float = 0.5, clock: Callable[[], float] = time.time):
        self.planner = planner
        self.clock = clock
        self.works_to = min(WORKS_TO * economy / 0.5, WORKS_MOST)
        self.works_from = self.works_to * WORKS_FROM / WORKS_TO
        self._since = clock()
        #: (began, ended) of its pieces of work
        self._worked: deque[tuple[float, float]] = deque()
        self._at_it = True
        self._idle_until = 0.0

    def done(self, step: str, began: float) -> None:
        """A step is over."""
        if step in WORK_STEPS:
            self._worked.append((began, self.clock()))

    def nothing_to_do(self) -> None:
        """It came to the market and could not work there."""
        self._idle_until = self.clock() + NO_WORK_S

    def share(self) -> float:
        """How much of the last hours went into the work."""
        now = self.clock()
        start = max(now - WINDOW_S, self._since)
        while self._worked and self._worked[0][1] <= start:
            self._worked.popleft()
        return sum(end - max(began, start) for began, end in self._worked) / max(now - start, LEAST_S)

    def calls(self) -> bool:
        """The players want what it makes, and it has not worked enough of late."""
        if self.clock() < self._idle_until or not self.planner.sought():
            return False
        self._at_it = self.share() < (self.works_to if self._at_it else self.works_from)
        return self._at_it

    def weigh(self, step: str, score: float) -> float:
        """
        The score of a step while there is work to do. Its goods are sold beside the bench: 2027-01-01 crafters sat in a store
        without shots for 334 minutes of three hours, and sold things for 36 000 adena.
        """
        if step in ("craft", "work_trip"):
            return max(score, WORK_LIKED)
        if step in FIRST:
            return score
        return score * REST_LIKED

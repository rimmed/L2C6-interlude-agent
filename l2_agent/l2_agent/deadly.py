"""
Where the character died lately (:class:`DeadlyPlaces`): whoever dies twice at one place goes somewhere else for a
while, to hunt, for a quest or with a party. In a run of 100 agents 305 of 738 deaths came within ten minutes of the
last one, most of them at a handful of places. Who is alone does not go back to where it has just died at all: 2026-12-26 a lone
shaman died six times at three places, twice at each.
"""

from __future__ import annotations

import math
from collections import deque

#: so many deaths within DEATHS_S this near to a spot: it is left alone until they are forgotten
DEATHS, DEATHS_S, AROUND = 2, 7200.0, 3000.0
#: the place of the last death is nothing for a lone character for so long
LAST_S = 1200.0
#: a character so many levels above its deaths may try again
GROWN = 3


class DeadlyPlaces:
    """The character's own deaths: where, at which level, when."""

    def __init__(self):
        self._deaths: deque[tuple[float, float, int, float]] = deque(maxlen=50)

    def died(self, x: float, y: float, level: int, now: float) -> None:
        self._deaths.append((float(x), float(y), int(level), now))

    def avoids(self, x: float, y: float, level: int, now: float, alone: bool = False) -> bool:
        """Whether (x, y) has killed it too often lately; ``alone``: or has been the last to do so, a moment ago."""
        if alone and self._deaths:
            dx, dy, _, at = self._deaths[-1]
            if now - at < LAST_S and math.hypot(dx - x, dy - y) <= AROUND:
                return True
        return sum(1 for dx, dy, lv, at in self._deaths if now - at < DEATHS_S and level < lv + GROWN
                   and math.hypot(dx - x, dy - y) <= AROUND) >= DEATHS

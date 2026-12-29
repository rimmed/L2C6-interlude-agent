"""
Where the character died lately (:class:`DeadlyPlaces`): whoever dies twice at one place goes somewhere else for a
while, to hunt, for a quest or with a party. In a run of 100 agents 305 of 738 deaths came within ten minutes of the
last one, most of them at a handful of places. Who is alone does not go back to where it has just died at all: 2026-12-26 a lone
shaman died six times at three places, twice at each.

Who dies alone again and again, each time somewhere else, does not suffer from a place: the monsters are too strong for
it. 2026-12-27 a warlock of level 67 died five times in half an hour at five places thousands apart, to two to four
monsters of level 56-65 at once. :meth:`DeadlyPlaces.ceiling` is the level of monsters it goes to then.
"""

from __future__ import annotations

import math
from collections import deque
from typing import Iterable

#: so many deaths within DEATHS_S this near to a spot: it is left alone until they are forgotten
DEATHS, DEATHS_S, AROUND = 2, 7200.0, 3000.0
#: the place of the last death is nothing for a lone character for so long
LAST_S = 1200.0
#: a character so many levels above its deaths may try again
GROWN = 3
#: so many deaths alone within HUMBLE_S, wherever: weaker monsters from then on, by so many levels under the weakest of
#: those that killed it (of each death the strongest counts), a little more for each further death, so many under its own
#: at most. A place may hold fewer aggressive ones, too
HUMBLED, HUMBLE_S, WEAKER, WEAKER_EACH, LOWEST = 2, 3600.0, 3, 1, 14
#: never below this level: the peaceful monsters at the starting villages. 2026-12-29 newbies of level 5 were left with
#: monsters of level 0 and less, found no ground and stood for an hour
WEAKEST = 2


class DeadlyPlaces:
    """The character's own deaths: where, at which level, when."""

    def __init__(self):
        self._deaths: deque[tuple[float, float, int, float]] = deque(maxlen=50)
        #: those alone: (the level of the strongest monster on it, its own level, when)
        self._lost: deque[tuple[int, int, float]] = deque(maxlen=20)
        #: when it died alone
        self._alone: deque[float] = deque(maxlen=20)

    def died(self, x: float, y: float, level: int, now: float, alone: bool = False, by: Iterable[int] = ()) -> None:
        """``by``: the levels of the monsters on it."""
        self._deaths.append((float(x), float(y), int(level), now))
        if alone:
            self._alone.append(now)
            self._lost.append((min(max(by, default=level), level), int(level), now))

    def often_alone(self, now: float) -> bool:
        """Whether it died alone twice within an hour, whatever it did in between (:meth:`proved` changes nothing here)."""
        return sum(now - at < HUMBLE_S for at in self._alone) >= HUMBLED

    @property
    def last_alone(self) -> float:
        """When it died alone last, 0: never."""
        return self._alone[-1] if self._alone else 0.0

    def proved(self) -> None:
        """A hunt alone went well: the oldest of the deaths is forgotten."""
        if self._lost:
            self._lost.popleft()

    def ceiling(self, level: int, now: float) -> int | None:
        """The strongest monsters it goes to alone after its deaths of late, ``None``: they say nothing."""
        lost = [by for by, lv, at in self._lost if now - at < HUMBLE_S and level < lv + GROWN]
        if len(lost) < HUMBLED:
            return None
        return max(min(lost) - WEAKER - WEAKER_EACH * (len(lost) - HUMBLED), level - LOWEST, WEAKEST)

    def avoids(self, x: float, y: float, level: int, now: float, alone: bool = False) -> bool:
        """Whether (x, y) has killed it too often lately; ``alone``: or has been the last to do so, a moment ago."""
        if alone and self._deaths:
            dx, dy, _, at = self._deaths[-1]
            if now - at < LAST_S and math.hypot(dx - x, dy - y) <= AROUND:
                return True
        return sum(1 for dx, dy, lv, at in self._deaths if now - at < DEATHS_S and level < lv + GROWN
                   and math.hypot(dx - x, dy - y) <= AROUND) >= DEATHS

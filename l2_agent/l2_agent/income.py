"""
What an hour of hunting brings a character, measured in the game: the adena of the monsters, and the loot at what a
merchant pays for it. Trade, stores and gifts are no part of it.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable

ADENA = 57
#: what an hour of hunting brings per level (adena): a guess for who has not hunted for :data:`KNOWS_H` yet. On 2026-12-30
#: three dwarves of level 22-25 made 35 000 to 60 000 an hour, this says 53 000 to 60 000
HOUR_PER_LEVEL = 2400.0
#: hours of hunting it takes to know, and how many it remembers: what it made ten levels ago tells nothing
KNOWS_H, KEPT_H = 1.0, 4.0
#: seconds between two looks into the bag; a longer gap was no play
LOOK_S, GAP_S = 10.0, 60.0
#: more than this per level came in between two looks: a trade or a gift, no monster (a kill brings about 20)
LOOK_MOST = 400.0


class Income:
    """The hourly income of one character. ``kept``: the hours and the adena, a list that outlives the session."""

    def __init__(self, session, npc_buys: Callable[[int], float], hunts: Callable[[], bool], kept: list[float],
                 clock: Callable[[], float] = time.time):
        self.session = session
        self.npc_buys = npc_buys
        #: whether it is out hunting now, the rests and the walks between the monsters included
        self.hunts = hunts
        self.kept = kept
        self.clock = clock
        self._at = 0.0
        self._bag: Counter | None = None

    def tick(self, _now: float = 0.0) -> None:
        """A ticker of the session."""
        now = self.clock()
        if now - self._at < LOOK_S:
            return
        passed, self._at = now - self._at, now
        before, self._bag = self._bag, self._look() if self.hunts() else None
        if before is None or self._bag is None or passed > GAP_S:
            return
        got = self._worth(before, self._bag)
        if got > LOOK_MOST * self._level():
            return
        hours, adena = self.kept or (0.0, 0.0)
        hours, adena = hours + passed / 3600.0, adena + got
        share = min(KEPT_H / hours, 1.0)
        self.kept[:] = [hours * share, adena * share]

    def _look(self) -> Counter:
        bag = Counter()
        for item in self.session.char.items:
            bag[int(item["item_id"])] += int(item.get("count", 1))
        return bag

    def _worth(self, before: Counter, now: Counter) -> float:
        # what became less was used up or thrown away
        return sum((n - before[i]) * (1.0 if i == ADENA else self.npc_buys(i)) for i, n in now.items() if n > before[i])

    def _level(self) -> int:
        return max(int(getattr(self.session.char, "level", 1) or 1), 1)

    def an_hour(self) -> float:
        """Adena an hour of hunting brings."""
        hours, adena = self.kept or (0.0, 0.0)
        return adena / hours if hours >= KNOWS_H else HOUR_PER_LEVEL * self._level()

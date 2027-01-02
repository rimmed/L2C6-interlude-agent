"""
What a player remembers of the raid bosses: where one was seen alive, dead or gone, by itself or as others told it, and how
its own trips ended. From the trips it learns how far its judgement is to be trusted.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import asdict, dataclass

from ..store import Record
from .book import Boss

ALIVE, KILLED, GONE = "alive", "killed", "gone"
#: a boss of which nothing is known stands there so likely (estimate: nobody tells how busy the other parties are)
UNKNOWN = 0.6
#: news that it lives are half forgotten after so long: others go there as well
NEWS_HALF_S = 4 * 3600.0
#: what others tell counts for so much of what the player saw itself
HEARSAY = 0.7
#: what is kept at most, and for how long
TRIPS, SIGHT_S = 30, 7 * 86400.0
#: how far the judgement bends by experience: the fights turn out so much harder or easier than it counts
FACTOR = (0.8, 1.5)


@dataclass
class Sight:
    """The last that is known of one boss."""

    boss: int
    state: str
    at: float
    #: who told it, "": seen by itself
    who: str = ""


@dataclass
class Trip:
    """One trip: ``result`` is the word :class:`~.play.RaidPlay` ended with, ``strain`` what was counted before the fight."""

    number: int
    boss: int
    at: float
    result: str
    strain: float = 0.0
    party: int = 0
    deaths: int = 0
    #: of the HP of the boss at the end
    left: float = 0.0


class RaidMemory:
    """``record``: where it is kept, ``None``: for this run only."""

    def __init__(self, record: Record | None = None, clock: Callable[[], float] = time.time):
        self.record = record
        self.clock = clock
        kept = (record.load() if record is not None else None) or {}
        self.sights = {int(s["boss"]): Sight(**s) for s in kept.get("sights", ())}
        self.trips = [Trip(**t) for t in kept.get("trips", ())]

    # -- what becomes known -------------------------------------------------------------------------------------------------

    def saw(self, boss: int, state: str, who: str = "", at: float | None = None) -> bool:
        """``True``: that is news. What it saw itself is not put right by older talk."""
        at, old = self.clock() if at is None else at, self.sights.get(boss)
        if old is not None and old.at > at or old is not None and who and not old.who and at - old.at < 600.0:
            return False
        if old is not None and old.state == GONE == state:
            return False  # still gone: the time when it was first missed tells more
        news = old is None or old.state != state
        self.sights[boss] = Sight(boss, state, at, who)
        if news or at - old.at > 600.0:
            self._save()
        return news

    def went(self, boss: int, result: str, strain: float, party: int, deaths: int, left: float) -> Trip:
        trip = Trip(1 + max((t.number for t in self.trips), default=0), boss, self.clock(), result, round(min(strain, 99.0), 3),
                    party, deaths, round(left, 3))
        self.trips = [*self.trips, trip][-TRIPS:]
        self._save()
        return trip

    def _save(self) -> None:
        now = self.clock()
        self.sights = {b: s for b, s in self.sights.items() if now - s.at < SIGHT_S}
        if self.record is not None:
            self.record.save({"sights": [asdict(s) for s in self.sights.values()], "trips": [asdict(t) for t in self.trips]})

    # -- what follows from it -----------------------------------------------------------------------------------------------

    def up(self, boss: Boss) -> float:
        """How likely the boss stands there now (0-1)."""
        sight, now = self.sights.get(boss.npc_id), self.clock()
        if sight is None:
            return UNKNOWN
        passed, sure = max(now - sight.at, 0.0), HEARSAY if sight.who else 1.0
        if sight.state == ALIVE:
            there = UNKNOWN + (1.0 - UNKNOWN) * 0.5 ** (passed / NEWS_HALF_S)
        else:
            least, most = boss.respawn
            # one that was only missed died at some time before
            first, last = (least, most) if sight.state == KILLED else (0.0, most)
            there = min(max((passed - first) / max(last - first, 1.0), 0.0), 1.0) * UNKNOWN
        return sure * there + (1.0 - sure) * UNKNOWN

    @property
    def last_trip(self) -> float:
        """When it was on a trip last, 0: never."""
        return max((t.at for t in self.trips), default=0.0)

    def wins(self) -> int:
        return sum(t.result == "killed" for t in self.trips)

    def lost(self, boss: int) -> int:
        """How often this boss has beaten its parties since they last won."""
        out = 0
        for t in self.trips:
            if t.boss == boss:
                out = 0 if t.result == "killed" else out + (t.result == "beaten")
        return out

    @property
    def factor(self) -> float:
        """What it multiplies the strain it counts by: a fight lost that should have been won makes careful, and the reverse."""
        out = 1.0
        for t in self.trips:
            if t.strain <= 0.0:
                continue
            felt = t.strain * out
            if t.result == "beaten" and felt < 1.0:
                out *= min(1.0 / felt, 1.0 + 0.5 * max(t.left, 0.2))
            elif t.result == "killed" and felt > 0.9:
                out *= 0.9 / felt
        return min(max(out, FACTOR[0]), FACTOR[1])

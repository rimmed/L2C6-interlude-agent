"""
The life of a party for one member (:class:`PartyLife`): how long it stays, when it has had enough, when it goes back
to the others after a death, when the place is too hard.
"""

from __future__ import annotations

import random
from collections import deque

from ..mind.waiting import REASONS

#: a persona stays about this long in one party (seconds, median), a team player longer
STAY_S = 5400.0
#: this many own deaths within DEATHS_S and it leaves; this many and the leader looks for another place
LEAVES_AFTER, MOVES_AFTER, DEATHS_S = 5, 3, 1800.0
#: ... and so many of all it sees: the leader itself may be the one who gets away each time
PARTY_DEATHS = 5
#: nobody of the party in sight for so long: it is lost
LOST_S = 90.0
#: the leader sees no monster for so long: on to where they are
EMPTY_S = 60.0
#: ways back within DEATHS_S before it gives up
BACKS = 4
#: as tired as this it goes to bed
TIRED = 0.95


class PartyLife:
    """One member's side of one party, from :meth:`begin` on."""

    def __init__(self, persona, rng: random.Random | None = None):
        self.persona = persona
        self.rng = rng or random.Random()
        self.since = 0.0
        self.stays_s = STAY_S
        self.deaths: deque[float] = deque(maxlen=10)
        self.backs: deque[float] = deque(maxlen=10)
        #: the others' deaths it saw, and who of them lies there
        self.falls: deque[float] = deque(maxlen=20)
        self._down: set[str] = set()
        self.alone_since = self.empty_since = 0.0

    def begin(self, now: float) -> None:
        teamplay = float(getattr(self.persona, "teamplay", 0.5))
        self.since, self.alone_since, self.empty_since = now, 0.0, 0.0
        self.stays_s = STAY_S * (0.5 + teamplay) * self.rng.lognormvariate(0.0, 0.35)
        self.deaths.clear()
        self.backs.clear()
        self.falls.clear()
        self._down = set()

    def died(self, now: float) -> None:
        self.deaths.append(now)

    def sees(self, party: list[dict], now: float) -> None:
        """The members' HP in the status: who fell since the last look."""
        down = {str(m.get("name")) for m in party if m.get("hp") == 0}
        self.falls.extend([now] * len(down - self._down))
        self._down = down

    def _recent(self, times, now: float) -> int:
        return sum(1 for t in times if now - t < DEATHS_S)

    def farewell(self, status: dict, now: float) -> str | None:
        """The key of its goodbye when it wants to go."""
        if self._recent(self.deaths, now) >= LEAVES_AFTER:
            return "farewell_deaths"
        if self._recent(self.backs, now) > BACKS:
            return "farewell_lost"
        tired = float((status.get("mood") or {}).get("fatigue") or 0.0) >= TIRED
        return "farewell" if tired or now - self.since > self.stays_s else None

    def too_hard(self, now: float) -> bool:
        """Whether the leader should look for another place."""
        own = self._recent(self.deaths, now)
        return own >= MOVES_AFTER or own + self._recent(self.falls, now) >= PARTY_DEATHS

    def moved(self) -> None:
        self.deaths.clear()
        self.falls.clear()

    def lost(self, status: dict, now: float) -> bool:
        """Nobody of the party has been in sight for a while (it came back to life in a town, or fell behind)."""
        party = status.get("party") or []
        if status.get("dead") or not party or any(m.get("distance") is not None for m in party):
            self.alone_since = 0.0
            return False
        self.alone_since = self.alone_since or now
        return now - self.alone_since > LOST_S

    def empty(self, status: dict, now: float) -> bool:
        """The leader has had nothing to fight where it stands for a while."""
        if status.get("play") != REASONS["nobody"][0]:
            self.empty_since = 0.0
            return False
        self.empty_since = self.empty_since or now
        return now - self.empty_since > EMPTY_S

    def goes_back(self, now: float) -> None:
        self.backs.append(now)
        self.alone_since = 0.0

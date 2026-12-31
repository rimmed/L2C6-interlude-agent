"""
The life of a party for one member (:class:`PartyLife`): how long it stays, when it has had enough, when it goes back
to the others after a death, when the place is too hard.
"""

from __future__ import annotations

import math
import random
from collections import deque

from ..mind.waiting import GO, NOTHING_LEFT, REASONS, stops
from ..talk.phrases import WAITS

#: a persona stays about this long in one party (seconds, median), a team player longer
STAY_S = 5400.0
#: this many own deaths within DEATHS_S and it leaves
LEAVES_AFTER, DEATHS_S = 5, 1800.0
#: so many of all it sees, its own too, and the leader looks for another place. 2026-12-27 two parties went on
#: at the Fortress of Resistance after their third death and lost six more
PARTY_DEATHS = 3
#: nobody of the party in sight for so long: it is lost
LOST_S = 90.0
#: the leader sees no monster for so long: on to where they are
EMPTY_S = 60.0
#: ... or waits for them again and again, this share of so long: others hunt here too, or too few come back. 2026-12-30
#: parties stayed at such a spot for up to forty minutes, as no single wait was as long as EMPTY_S. A gap longer than
#: LOOK_GAP_S between two looks (a trip, a death) is not counted
THIN_S, THIN_SHARE, LOOK_GAP_S = 600.0, 0.4, 30.0
#: another one leads the fight and says that nobody is near: the organizer that stood already or came to stand within
#: LATE_S believes it. Nothing said, it stands STILL_S without a fight, not farther than STEPS from where it stood
LATE_S, STILL_S, STEPS = 15.0, 240.0, 300.0
#: standing for so long, a member goes along to the middle of the place; somebody told to stop: they wait
#: for so long at most, for so long after another word of waiting ("хіл далеко, чекаю")
QUIET_S, STOP_S, WAIT_S = 20.0, 600.0, 180.0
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
        #: where it stands, and since when without a fight; when a member said that nobody is near; until when it waits
        self._stands = (0.0, 0.0)
        self.still_since = self._word_at = self._waits_until = 0.0
        #: the last look at whether there is something to fight, how long it has looked and waited (:meth:`thin`)
        self._looked_at = self._looked_s = self._waited_s = 0.0

    def begin(self, now: float) -> None:
        teamplay = float(getattr(self.persona, "teamplay", 0.5))
        self.since, self.alone_since, self.empty_since = now, 0.0, 0.0
        self.stays_s = STAY_S * (0.5 + teamplay) * self.rng.lognormvariate(0.0, 0.35)
        self.deaths.clear()
        self.backs.clear()
        self.falls.clear()
        self._down = set()
        self.moved_on(now)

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
        """Whether the place is nothing for the party: the leader looks for another one."""
        return self.fallen(now) >= PARTY_DEATHS

    def fallen(self, now: float) -> int:
        """The party's deaths of late, its own too."""
        return self._recent(self.deaths, now) + self._recent(self.falls, now)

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
        if status.get("play") not in {REASONS[why][0] for why in NOTHING_LEFT}:
            self.empty_since = 0.0
            return False
        self.empty_since = self.empty_since or now
        return now - self.empty_since > EMPTY_S

    def thin(self, status: dict, now: float) -> bool:
        """The leader fights here, but waits for monsters too much of the time; told once in THIN_S."""
        gap, self._looked_at = now - self._looked_at, now
        if not 0.0 < gap <= LOOK_GAP_S:
            return False
        self._looked_s += gap
        if status.get("play") in {REASONS[why][0] for why in NOTHING_LEFT}:
            self._waited_s += gap
        if self._looked_s < THIN_S:
            return False
        share, self._looked_s, self._waited_s = self._waited_s / self._looked_s, 0.0, 0.0
        return share >= THIN_SHARE

    # -- nobody to fight, as one sees and hears it who does not lead the fight ---------------------------------------

    def heard(self, text: str, empty: bool, now: float) -> None:
        """A line of the party: ``empty``, that nobody is near; or that they wait, or go on."""
        if empty:
            self._word_at = now
        elif stops(text):
            self._waits_until = now + STOP_S
        elif GO.search(text.lower()):
            self._waits_until = 0.0
        elif WAITS.search(text.lower()):
            self._waits_until = max(self._waits_until, now + WAIT_S)

    def sees_itself(self, status: dict, now: float) -> None:
        """Whether it stands: a fight, a rest and a walk start the clock again."""
        x, y = (status.get("position") or (0.0, 0.0))[:2]
        busy = str(status.get("play") or "").startswith(("fight", "loot")) or bool(status.get("sitting")) \
            or any(m.get("attacks_me") for m in status.get("monsters") or [])
        if busy or math.hypot(x - self._stands[0], y - self._stands[1]) > STEPS:
            self._stands, self.still_since = (x, y), now

    def quiet(self, now: float) -> bool:
        return now - self.still_since > QUIET_S

    def nobody_near(self, now: float) -> bool:
        """Another one leads the fight and has told so a while ago, or they have stood for long without a word."""
        if self._word_at and self.still_since <= self._word_at + LATE_S and now - self._word_at > EMPTY_S:
            return True
        return now >= self._waits_until and now - self.still_since > STILL_S

    def moved_on(self, now: float) -> None:
        """The party goes elsewhere: the clocks start again."""
        self.empty_since = self._word_at = self._waits_until = 0.0
        self._looked_s = self._waited_s = 0.0
        self.still_since = now

    def goes_back(self, now: float) -> None:
        self.backs.append(now)
        self.alone_since = 0.0

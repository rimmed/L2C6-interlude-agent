"""How much an agent wants a party now (:class:`PartyWish`), 0-1: by its character, its role and how it goes alone."""

from __future__ import annotations

import random
from collections import deque

from ..roles import SUPPORTS

#: from this level on there is something to do together
LEVEL_FROM = 15
#: from this much on it looks for a party; from this much on it says yes when asked
LOOKS_FROM, SAYS_YES_FROM = 0.5, 0.35
#: who is hardly able to play alone wants it more
ROLE_WISH = {"healer": 0.25, "tank": 0.1, "spoiler": 0.05}
#: a support looks for a party before it hunts alone, whatever its character
SUPPORT_WISH = LOOKS_FROM + 0.05
#: a death alone counts for so long
DEATH_S = 3600.0
#: after a party of its own it plays alone at least this long
REST_S = (600.0, 2400.0)
#: a crafter whose shelf is full wants one so much less: it is there to sell. Five of six were taken along between two
#: stays in their stores on 2026-12-27, and nobody had shots to buy
WARES_WISH = 0.4
#: ... and with work to do or goods to sell it joins none before it has been at it for so long: 2026-12-28 a crafter left
#: 5 minutes after the start with 1967 soulshots in its store, and nobody else in the towns had any
WORK_S = 7200.0
#: who has no shots gets some first: in a party it goes where the leader goes, and to no market
SHOTLESS_WISH = 0.25
#: who sits in its store looks for nobody, but reads the ads and packs up for one that wants it. 2026-12-27: a bishop
#: called for a party for twenty minutes while two of its clan sat beside their stores with a few scraps in them
STORE_WISH = 0.15


class PartyWish:
    """The wish of one persona; :meth:`died` and :meth:`parted` tell it what happened."""

    def __init__(self, persona, rng: random.Random | None = None):
        self.persona = persona
        self.rng = rng or random.Random()
        self.deaths: deque[float] = deque(maxlen=5)
        self.rests_until = 0.0
        #: when a crafter was first seen with work since its last party, 0: not yet
        self._works_since = 0.0
        #: the day's mood: the same persona does not always decide the same
        self.whim = self.rng.gauss(0.0, 0.08)

    def _trait(self, name: str) -> float:
        try:
            return float(getattr(self.persona, name))
        except (AttributeError, TypeError, ValueError):
            return 0.5

    def died(self, now: float) -> None:
        self.deaths.append(now)

    def parted(self, now: float) -> None:
        """A party is over: for a while it does its own things."""
        self._works_since = 0.0
        self.rests_until = now + self.rng.uniform(*REST_S) * (1.5 - self._trait("teamplay"))
        self.whim = self.rng.gauss(0.0, 0.08)

    def value(self, status: dict, role: str, now: float) -> float:
        if int(status.get("level") or 0) < LEVEL_FROM or status.get("dead"):
            return 0.0
        mood = status.get("mood") or {}
        died = sum(1 for t in self.deaths if now - t < DEATH_S)
        wish = 0.15 + 0.35 * self._trait("teamplay") + 0.2 * self._trait("social") + ROLE_WISH.get(role, 0.0) \
            + min(0.1 * died, 0.3) + 0.25 * float(mood.get("boredom") or 0.0) + self.whim
        if status.get("class_id") in SUPPORTS:
            wish = max(wish, SUPPORT_WISH)
        wish += float((status.get("aims") or {}).get("party") or 0.0)  # what the player wants of the game
        wish -= WARES_WISH * float((status.get("market") or {}).get("wares") or 0.0)
        lacks = (status.get("supplies") or {}).get("lacks") or []
        if any(lack.get("what") == "shots" and not lack.get("have") for lack in lacks):
            wish -= SHOTLESS_WISH
        if now < self.rests_until:
            wish -= 0.4
        if float(mood.get("fatigue") or 0.0) > 0.85:
            wish -= 0.3  # soon to bed: no new party
        if status.get("class_quest"):  # in a party it stands still
            wish = min(wish, SAYS_YES_FROM - 0.05)
        if (status.get("store") or {}).get("kind"):
            wish = min(wish - STORE_WISH, (LOOKS_FROM + SAYS_YES_FROM) / 2)
        if (status.get("market") or {}).get("sought"):  # the others wait for the shots it makes
            wish = min(wish, SAYS_YES_FROM - 0.05)
        if (status.get("market") or {}).get("work"):
            self._works_since = self._works_since or now
            if now - self._works_since < WORK_S:
                wish = min(wish, SAYS_YES_FROM - 0.05)
        return max(0.0, min(1.0, wish))

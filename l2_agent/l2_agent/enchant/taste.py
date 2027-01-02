"""How far a player dares to go: from the persona, and from the mood after a piece broke."""

from __future__ import annotations

import random
import time
from collections.abc import Callable

from ..store import Record

#: under this boldness nobody reads a scroll that may break the piece; each step of boldness over it is one plus more
BOLD_FROM, BOLD_STEP = 0.5, 0.06
#: nobody goes further by itself than so many pluses over the safe one
MOST_OVER = 5
#: of the boldest (BOLD_FULL over BOLD_FROM) so many play the lottery with a weapon: the risk never pays by the numbers, people do
#: it all the same. What they dream of is worth DREAM times the strength to them
GAMBLES, BOLD_FULL, DREAM = 0.6, 0.25, 2.0
#: how much a loss hurts, against a gain of the same adena: a careful one, a gambler
HURTS = (1.7, 0.5)
#: who is this bold and this unsteady goes on in anger while the tilt is over ANGRY; the others leave it for a day
HOT, ANGRY = 0.55, 0.3
REST_S = 24 * 3600.0


class RiskTaste:
    """One player's taste for risk. ``record`` keeps when a character of it may go on."""

    def __init__(self, persona, mood=None, record: Record | None = None, clock: Callable[[], float] = time.time,
                 seed: str = ""):
        self.persona = persona
        self.mood = mood
        self.record = record
        self.clock = clock
        self.seed = seed
        kept = (record.load() if record is not None else None) or {}
        self.rest_until = float(kept.get("rest_until") or 0.0)
        #: pieces raised and broken so far
        self.raised, self.broken = int(kept.get("raised") or 0), int(kept.get("broken") or 0)

    @property
    def boldness(self) -> float:
        p = self.persona
        return 0.6 * p.risk + 0.2 * (1.0 - p.conscientiousness) + 0.2 * p.status

    @property
    def angry(self) -> bool:
        p = self.persona
        return self.mood is not None and self.mood.tilt > ANGRY and p.risk > HOT and p.stability < 1.0 - HOT

    def over(self, weapon: bool) -> int:
        """How many pluses over the safe one it goes."""
        bold = self.boldness - BOLD_FROM
        if bold <= 0.0:
            return 0
        steps = 1 + int(bold / BOLD_STEP) + (1 if weapon and self.persona.status > 0.65 else 0) + (1 if self.angry else 0)
        return min(steps, MOST_OVER)

    def gambles(self, object_id: int) -> bool:
        """Whether this player tries its luck with the very weapon: decided once for each."""
        odds = GAMBLES * min((self.boldness - BOLD_FROM) / BOLD_FULL, 1.0) + (0.3 if self.angry else 0.0)
        return random.Random(f"gamble/{self.seed}/{object_id}").random() < odds

    @property
    def hurts(self) -> float:
        return HURTS[0] + (HURTS[1] - HURTS[0]) * self.persona.risk

    def likes(self, weapon: bool) -> float:
        """How much it wants the strength, 1 for a typical player: the weapon is what others see."""
        p = self.persona
        return 0.6 + 0.7 * p.progress + 0.8 * p.status if weapon else 0.55 + 0.6 * p.progress + 0.3 * p.status

    def resting(self) -> bool:
        return self.clock() < self.rest_until

    def after(self, result: str) -> None:
        """An attempt ended ``raised``, ``broken`` or ``reset``."""
        if result == "raised":
            self.raised += 1
        elif result in ("broken", "reset"):
            self.broken += result == "broken"
            if self.mood is not None:
                self.mood.died()  # it hurts like a death
            if not self.angry:
                self.rest_until = self.clock() + REST_S * (0.5 + self.persona.conscientiousness)
        else:
            return
        if self.record is not None:
            self.record.save({"rest_until": self.rest_until, "raised": self.raised, "broken": self.broken})

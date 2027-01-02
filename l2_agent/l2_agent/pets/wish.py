"""
Whether a player wants a pet, and how much it feels like going for it now. The first is its character and the way it plays, so it
does not change from hour to hour; the second follows its mood.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from ..persona import Mood, clamp
from .choice import LEVELS, PetChoice, Pick
from .quests import BIG_ADVENTURE
from .taste import PetTaste

#: from this on it wants one: one player of five gets a wolf, one of five a hatchling (``python -m l2_agent.playsim --pets``);
#: three of four with a grown hatchling want to ride it
WANTS_FROM = 0.6
#: who plays alone all the time misses a partner so much more than who never does; what it was lately counts half after so long
LONELY, LONELY_HALF_S = 0.12, 2 * 3600.0
#: a pet is something new for who is bored, and a long quest nothing for who is tired or angry
BORED, TIRED, ANGRY = 0.15, 0.3, 0.2
#: how much going for it is liked by who wants one just so, for each tenth more, and when the quest is under way
LIKED, KEEN, BEGUN = 0.5, 0.1, 0.12


class PetWish:
    """One player's mind about pets. ``lift``: what its aims add."""

    def __init__(self, session, taste: PetTaste, mood: Mood, choice: PetChoice, lift: Callable[[], float] = lambda: 0.0,
                 clock: Callable[[], float] = time.time):
        self.session = session
        self.taste = taste
        self.mood = mood
        self.choice = choice
        self.lift = lift
        self.clock = clock
        #: how much of the time it is alone (0-1)
        self.alone = 1.0 - taste.persona.teamplay
        self._seen = clock()

    def tick(self, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        left = 0.5 ** (max(now - self._seen, 0.0) / LONELY_HALF_S)
        party = self.session.party
        self.alone, self._seen = self.alone * left + (party is None or not party.members) * (1.0 - left), now

    def strength(self, pick: Pick) -> float:
        """How much it wants this one, 0-1. Who has raised a hatchling asks only whether it would like to ride."""
        if pick.quest == BIG_ADVENTURE:
            return clamp(pick.likes + self.lift())
        return clamp(self.taste.cares(pick.sort) + 0.5 * (pick.likes - 0.5) + LONELY * (self.alone - 0.5) + self.lift())

    def wants(self) -> Pick | None:
        """What it wants to have, now or later."""
        pick = self.choice.best()
        return pick if pick is not None and self.strength(pick) >= WANTS_FROM else None

    def grown(self, pick: Pick) -> bool:
        return self.session.char.level >= LEVELS[pick.sort]

    def score(self, pick: Pick, begun: bool) -> float:
        """How much it feels like going for it now."""
        m = self.mood
        keen = KEEN * (self.strength(pick) - WANTS_FROM) * 10.0
        return clamp(LIKED + max(keen, 0.0) + BEGUN * begun + BORED * m.boredom - TIRED * m.fatigue ** 2 - ANGRY * m.tilt)


__all__ = ["WANTS_FROM", "PetWish"]

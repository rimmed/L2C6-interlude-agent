"""
Who plays the character: the stable persona (traits, motives, habits) and the mood that changes while it plays.

The traits and motives are 0-1 with 0.5 for a typical player. They do not choose an action; they move the scores the
options get in :mod:`character`. A persona is drawn once from the agent's name and kept in its file, so the agent stays
the same player over restarts and in all of its characters.
"""

from __future__ import annotations

import math
import random
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields

from .store import Record

TRAITS = ("extraversion", "agreeableness", "conscientiousness", "stability", "openness", "honesty", "risk")
#: a dialog (an invitation, a trade, a raise) is seen, read and clicked in about this many of the player's reactions;
#: twice as long with the hands full; never later than this: the server gives 15 s
DIALOG_REACTIONS, DIALOG_LEAST_S, DIALOG_MOST_S = 5.0, 1.3, 9.0
MOTIVES = ("progress", "economy", "pvp", "status", "social", "teamplay", "exploration")


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


@dataclass
class Persona:
    """The player behind its characters."""

    traits: dict[str, float]
    motives: dict[str, float]
    #: seconds between two decisions in a fight, its average
    reaction_s: float = 0.5
    #: minutes it plays until it takes a break, and how long the break is
    break_every_min: float = 60.0
    break_min: float = 3.0
    #: hours until it is tired
    stamina_h: float = 5.0

    def __getattr__(self, name: str) -> float:
        for group in ("traits", "motives"):
            values = self.__dict__.get(group) or {}
            if name in values:
                return values[name]
        raise AttributeError(name)

    def answers_in(self, rng: random.Random, busy: bool = False) -> float:
        """Seconds until this player answers a dialog that came up: 1.5-5 mostly, longer in a fight."""
        usual = self.reaction_s * DIALOG_REACTIONS * (2.0 if busy else 1.0)
        return clamp(usual * rng.lognormvariate(0.0, 0.4), DIALOG_LEAST_S, DIALOG_MOST_S)

    def notices_in(self, rng: random.Random, busy: bool = False, fights: bool = False) -> float:
        """
        Seconds until this player turns to a creature that came into sight: the client draws it, then a reaction; 1-3
        mostly, longer when ``busy`` (in a fight, or it is behind). ``fights``: it hits one of us, only a short reaction.
        """
        if fights:
            return clamp(self.reaction_s * rng.lognormvariate(-0.1, 0.35), 0.25, 1.5)
        drawn = rng.uniform(0.5, 1.0)
        return drawn + clamp(self.reaction_s * (4.0 if busy else 2.0) * rng.lognormvariate(0.0, 0.4), 0.4, 4.0)

    @classmethod
    def draw(cls, seed: str) -> "Persona":
        rng = random.Random(f"persona/{seed}")

        def value() -> float:
            return round(clamp(rng.gauss(0.5, 0.2), 0.05, 0.95), 2)

        return cls({t: value() for t in TRAITS}, {m: value() for m in MOTIVES},
                   round(clamp(rng.gauss(0.55, 0.12), 0.3, 1.0), 2),
                   round(clamp(rng.gauss(60, 20), 25, 120)), round(clamp(rng.lognormvariate(1.1, 0.5), 1, 12), 1),
                   round(clamp(rng.gauss(5, 1.5), 2, 10), 1))

    @classmethod
    def load(cls, record: Record, seed: str) -> "Persona":
        kept = record.load()
        if kept is not None:
            known = {f.name for f in fields(cls)}
            return cls(**{k: v for k, v in kept.items() if k in known})
        persona = cls.draw(seed)
        record.commit(asdict(persona))
        return persona


#: how fast a feeling halves by itself (seconds)
TILT_HALF_S = 1200.0
#: boredom of the same activity is full after about this long (less for an open player)
BORED_S = 5400.0


@dataclass
class Mood:
    """How the player feels now; every value is 0-1."""

    persona: Persona
    tilt: float = 0.0
    boredom: float = 0.0
    activity: str = ""
    started: float = field(default_factory=time.time)
    break_at: float = field(default_factory=time.time)
    _updated: float = field(default_factory=time.time)
    #: a simulation has its own time
    clock: Callable[[], float] = field(default=time.time, repr=False)

    def update(self, activity: str | None = None, now: float | None = None) -> None:
        """Let time pass; ``activity`` is what the character did meanwhile."""
        now = self.clock() if now is None else now
        passed, self._updated = max(now - self._updated, 0.0), now
        self.tilt *= 0.5 ** (passed / (TILT_HALF_S * (1.5 - self.persona.stability)))
        if activity is None:
            return
        if activity == self.activity:
            self.boredom = clamp(self.boredom + passed / BORED_S * (0.5 + self.persona.openness))
        else:
            self.boredom *= math.exp(-passed / 900.0) * 0.7
            self.activity = activity

    def died(self) -> None:
        self.tilt = clamp(self.tilt + 0.15 + 0.35 * (1.0 - self.persona.stability))

    def grieves(self, share: float) -> None:
        """Something dear was lost: a ``share`` of what an own death does."""
        self.tilt = clamp(self.tilt + share * (0.15 + 0.35 * (1.0 - self.persona.stability)))

    @property
    def fatigue(self) -> float:
        return clamp((self.clock() - self.started) / 3600.0 / self.persona.stamina_h)

    @property
    def break_due(self) -> float:
        """0 just after a break, 1 when the next one is due, more when it is late."""
        return (self.clock() - self.break_at) / 60.0 / self.persona.break_every_min

    @property
    def noise(self) -> float:
        """How erratic the choices are: a tired or angry player decides worse."""
        return 0.05 + 0.05 * self.fatigue + 0.08 * self.tilt

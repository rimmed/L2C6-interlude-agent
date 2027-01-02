"""How much a player feels like a raid boss now: its character, its aims and its mood, never the class it plays."""

from __future__ import annotations

from ..persona import clamp
from .memory import RaidMemory

#: nobody goes before this level
LEAST_LEVEL = 20
#: what the traits and motives count for; together 1
LIKES = {"teamplay": 0.25, "status": 0.2, "risk": 0.2, "progress": 0.15, "social": 0.1, "openness": 0.1}
#: after a trip one has had enough for about so long
SATED_S = 20 * 3600.0
SATED, TIRED, BORED, ANGRY = 0.35, 0.4, 0.2, 0.3


class RaidWish:
    """``lift``: what the player's aims add."""

    def __init__(self, persona, mood, memory: RaidMemory, lift=lambda: 0.0):
        self.persona = persona
        self.mood = mood
        self.memory = memory
        self.lift = lift

    def value(self, level: int) -> float:
        """0-1, about 0.5 for a typical player with a fresh head and no trip today."""
        if level < LEAST_LEVEL:
            return 0.0
        p, m = self.persona, self.mood
        likes = sum(getattr(p, name) * weight for name, weight in LIKES.items())
        likes = 0.5 + 1.5 * (likes - 0.5)  # six of them together come out close to the middle for everybody
        passed = self.memory.clock() - self.memory.last_trip
        sated = SATED * max(1.0 - passed / SATED_S, 0.0)
        return clamp(likes + self.lift() + BORED * m.boredom - TIRED * m.fatigue ** 2 - ANGRY * m.tilt - sated)

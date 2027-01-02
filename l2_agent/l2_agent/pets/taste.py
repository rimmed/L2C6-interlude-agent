"""
What a player thinks of pets by its character alone: does it care for one at all, and for which. Never its race or class.
Every answer is 0-1, about 0.5 for a typical player.
"""

from __future__ import annotations

from ..persona import Persona, clamp

WOLF, WIND, STAR, TWILIGHT = "wolf", "wind", "star", "twilight"
HATCHLINGS = (WIND, STAR, TWILIGHT)

#: how far a trait or motive over the middle moves the wish for a pet: a pet wants care and patience and is seen by all, and it
#: takes a share of the experience and eats
CARES = {"agreeableness": 0.3, "conscientiousness": 0.2, "openness": 0.2, "status": 0.2, "teamplay": -0.1, "progress": -0.3,
         "economy": -0.15}
#: ... and the wish to ride: to get about, and to be seen on one
RIDES = (0.6, {"exploration": 0.5, "status": 0.5, "progress": 0.1, "economy": -0.2})
#: which part of the usual share of the experience a kind takes: who minds the loss minds it that much less
TAKES = {TWILIGHT: 0.2}
#: the same for each kind, over what anybody thinks of it. The wolf is a partner for who plays alone, and the cheapest; a hatchling
#: becomes a strider one day: that of Wind fights in front, that of Star heals itself, that of Twilight is good for riding only, but
#: takes hardly any experience
KINDS = {
    WOLF: (0.5, {"teamplay": -0.4, "economy": 0.3, "status": -0.2}),
    WIND: (0.5, {"risk": 0.45, "pvp": 0.25, "status": 0.15, "exploration": 0.1}),
    STAR: (0.5, {"risk": -0.45, "conscientiousness": 0.25, "status": 0.15, "exploration": 0.1}),
    TWILIGHT: (0.42, {"progress": 0.45, "exploration": 0.35, "status": 0.25, "pvp": -0.1}),
}


class PetTaste:
    """``persona``: whose taste it is."""

    def __init__(self, persona: Persona):
        self.persona = persona

    def _sum(self, weights: dict[str, float]) -> float:
        return sum(weight * (getattr(self.persona, name) - 0.5) for name, weight in weights.items())

    def cares(self, sort: str = "") -> float:
        """How much it would like to have a pet; ``sort``: one of this kind."""
        takes = 1.0 - TAKES.get(sort, 1.0)
        return clamp(0.5 + self._sum(CARES) - takes * self._sum({"progress": CARES["progress"]}))

    def rides(self) -> float:
        """How much it likes to ride."""
        return clamp(RIDES[0] + self._sum(RIDES[1]))

    def likes(self, sort: str) -> float:
        """How much it likes this kind."""
        usual, weights = KINDS[sort]
        return clamp(usual + self._sum(weights))


__all__ = ["HATCHLINGS", "STAR", "TWILIGHT", "WIND", "WOLF", "PetTaste"]

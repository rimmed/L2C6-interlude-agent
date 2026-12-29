"""
How a player likes to walk: along the roads or straight on, round the monsters' fields and the hills or over them, and
always a little differently.

:class:`WayTaste` belongs to the player and stays the same: a careful one keeps to the roads, one that likes risk cuts
corners, an open one wanders more; each runs on its own side of the road. :class:`Trip` is one journey of that player:
its seed makes this way a little different from the last one, and stays while the journey lasts, so that a way planned
again after a fight is the same way.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, replace

from .persona import Persona, clamp

#: how much the path search trusts its rough search over the blocks: 1.0 looks at ten times as many cells for the same ways
GREED = 1.15
#: how far the side of the road differs from one journey of a player to the next
LANE_VARIES = 0.35


@dataclass(frozen=True)
class WayTaste:
    """What a unit of the way costs this player more than on a road (``Taste`` in ``_astar.c``)."""

    #: off the road; among monsters as thick as they get
    field: float = 0.8
    wild: float = 2.0
    #: per grade squared: 1 is a slope of 45 degrees
    slope: float = 3.0
    #: how far the liking of a place varies from journey to journey
    drift: float = 0.85
    #: the side of the road it runs on, -1 (left) to 1
    lane: float = 0.0

    @classmethod
    def of(cls, persona: Persona, name: str) -> "WayTaste":
        """The taste of the player ``name``."""
        rng = random.Random(f"ways/{name}")
        careful = persona.conscientiousness - persona.risk  # -0.9 to 0.9, mostly within 0.5
        return cls(field=clamp(0.8 + 0.6 * careful + rng.gauss(0, 0.1), 0.3, 1.5),
                   wild=clamp(2.0 + 2.0 * careful, 0.7, 4.0),
                   slope=clamp(3.0 + 2.0 * careful + rng.gauss(0, 0.5), 1.0, 6.0),
                   drift=clamp(0.6 + 0.5 * persona.openness, 0.6, 0.95),
                   lane=rng.uniform(-1.0, 1.0))


@dataclass(frozen=True)
class Trip:
    """One journey: the player's taste and what makes this time different."""

    taste: WayTaste
    seed: int
    #: how much of the taste holds: less when the way it likes is much too long
    share: float = 1.0

    @classmethod
    def new(cls, taste: WayTaste, rng: random.Random) -> "Trip":
        return cls(taste, rng.getrandbits(48))

    def weaker(self, share: float) -> "Trip":
        return replace(self, share=share)

    @property
    def lane(self) -> float:
        """The side it runs on this time, -1 to 1: mostly the player's own."""
        return clamp(self.taste.lane + random.Random(f"lane/{self.seed}").gauss(0, LANE_VARIES), -1.0, 1.0)

    def weights(self) -> tuple[float, float, float, float, float]:
        """(field, wild, slope, drift, greed) for :func:`.pathfinder.taste`."""
        t = self.taste
        return t.field * self.share, t.wild * self.share, t.slope * self.share, t.drift * self.share, GREED

"""Hold the place of the fight: nobody runs into the room after a monster, they come to us."""

from __future__ import annotations

import math
import time

from ...knowledge import Point

#: a monster is fought within this of the place, who stands farther than this from it goes back
REACH, NEAR = 450.0, 200.0
#: a blow this fresh counts: what hits one of us is fought wherever it is
FRESH_S = 3.0


class Hold:
    """The frame of a fight at a place."""

    note = "holds the corridor"

    def __init__(self, spot: Point):
        self.spot = spot

    def lets(self, at: tuple[float, float] | None, hit_at: float, now: float) -> bool:
        """Whether a monster there, that last hit one of us at ``hit_at``, is to be fought."""
        return now - hit_at <= FRESH_S or at is not None and math.dist(at, (self.spot.x, self.spot.y)) <= REACH

    def step(self, play, now: float, stop) -> bool:
        """Back to the place when away from it."""
        s = play.session
        if s.distance(self.spot.x, self.spot.y) <= NEAR:
            return False
        if s.world.sitting:
            play.rooms.sit(False, now)
            return True
        # only what we are to fight stops the way: a blow on who is still far off ended it each time it began (20 orders a second)
        play.nav.move_to(self.spot, arrive=NEAR / 2, timeout=6.0, interrupt=lambda: stop() or bool(play.wanted(time.time())))
        return True

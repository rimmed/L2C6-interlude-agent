"""
Everybody runs on a side of the road of its own. The path search leads all who like the same road over the same cells, and
the turns of a way are points a character runs to exactly: three players would go in one file, step in step.
:class:`LaneShaper` moves the turns sideways, to the side its player keeps, as far as the ground lets it.
"""

from __future__ import annotations

import math
import random

from .geomap import FLOATS, GeoMap
from .knowledge import Point
from .waytaste import Trip

#: the outermost lane is so far from the middle (units); a player keeps to its own within so many
WIDTH, SWAY = 70.0, 20.0
#: turns nearer to the last or the next one stay: a doorway, a bridge, a bend round a wall
SHORT_LEG = 250.0


class LaneShaper:
    """Moves the turns of a way to the walker's side of it."""

    def __init__(self, geomap: GeoMap):
        self.geomap = geomap

    def shape(self, start: Point, route: list[Point], trip: Trip) -> list[Point]:
        """
        ``route`` with its turns but the last moved to the trip's lane, each as far as there is a clear walk to it and
        from it on to the next turn: all of it, half of it or not at all.
        """
        out, last = [], start
        for turn, after in zip(route, route[1:]):
            if min(last.distance(turn.x, turn.y), turn.distance(after.x, after.y)) >= SHORT_LEG:
                # the same turn sways the same way when the rest of the way is planned again
                sway = random.Random(f"{trip.seed}/{turn.x}/{turn.y}").uniform(-SWAY, SWAY)
                side = trip.taste.lane * WIDTH + sway
                turn = next((p for share in (1.0, 0.5) if (p := self._aside(last, turn, after, side * share)) is not None), turn)
            out.append(turn)
            last = turn
        return [*out, *route[-1:]]

    def _aside(self, last: Point, turn: Point, after: Point, side: float) -> Point | None:
        """The spot ``side`` units to the right of the turn, ``None``: no clear walk over it."""
        x, y = _along(last, turn)
        u, v = _along(turn, after)
        x, y = x + u, y + v
        length = math.hypot(x, y)
        if length < 0.5:  # it turns back: neither side is the right one
            return None
        px, py = int(turn.x - y / length * side), int(turn.y + x / length * side)
        z = self.geomap.height_near(px, py, turn.z)
        if z is None or abs(z - turn.z) > FLOATS:
            return None
        spot = Point(px, py, z)
        return spot if self.geomap.straight(last, spot) and self.geomap.straight(spot, after) else None


def _along(a: Point, b: Point) -> tuple[float, float]:
    d = max(a.distance(b.x, b.y), 1e-6)
    return (b.x - a.x) / d, (b.y - a.y) / d

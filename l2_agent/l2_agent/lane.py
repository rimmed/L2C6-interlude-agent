"""
Everybody runs on a side of the road of its own. The path search leads all who like the same road over the same cells, and
the turns of a way are points a character runs to exactly: three players would go in one file, step in step.
:class:`LaneShaper` moves the turns sideways, to the side its player keeps, as far as the ground lets it.
"""

from __future__ import annotations

import math
import random

import numpy as np

from . import pathfinder
from .geomap import CELL, FLOATS, GeoMap
from .knowledge import Point
from .waytaste import Trip

#: the outermost lane is so far from the middle of a road (units); a player keeps to its own within so many
WIDTH, SWAY = 70.0, 20.0
#: ... in the open field, where nothing holds the walkers together
FIELD_WIDTH, FIELD_SWAY = 260.0, 110.0
#: a leg longer than this gets a turn on the way: a person does not run along a ruler
LONG_LEG = 600.0
#: turns nearer to the last or the next one stay: a doorway, a bridge, a bend round a wall
SHORT_LEG = 200.0
#: aside by so much of the shorter leg at most: more is a zigzag
BEND = 0.4


class LaneShaper:
    """Moves the turns of a way to the walker's side of it."""

    def __init__(self, geomap: GeoMap):
        self.geomap = geomap

    def shape(self, start: Point, route: list[Point], trip: Trip, danger: list[tuple] = ()) -> list[Point]:
        """
        ``route`` with its turns but the last moved to the trip's lane, each as far as there is a clear walk to it and
        from it on to the next turn: all of it, a part of it, a little to the other side, or not at all. Long legs get turns of their own.
        ``danger``: the monsters the way keeps away from (:meth:`.geomap.GeoMap.find_path`); no turn moves closer to them.
        """
        out, last = [], start
        route = self._broken(start, route)
        rows = np.array(danger, np.float64).reshape(-1, 4)
        for turn, after in zip(route, route[1:]):
            leg = min(last.distance(turn.x, turn.y), turn.distance(after.x, after.y))
            if leg >= SHORT_LEG:
                threats = self._near(rows, last, turn, after)
                # the same turn sways the same way when the rest of the way is planned again
                sway = random.Random(f"{trip.seed}/{turn.x}/{turn.y}").uniform(-1.0, 1.0)
                width, own = (WIDTH, SWAY) if self._on_road(turn) else (FIELD_WIDTH, FIELD_SWAY)
                side = max(-BEND * leg, min(BEND * leg, trip.lane * width + sway * own))
                turn = next((p for share in (1.0, 0.6, 0.3, -0.4) if (p := self._aside(last, turn, after, side * share)) is not None
                             and (not threats.count or self._exposed(threats, last, p, after)
                                  <= self._exposed(threats, last, turn, after) + 0.5)), turn)
            out.append(turn)
            last = turn
        return [*out, *route[-1:]]

    @staticmethod
    def _near(rows: np.ndarray, *way: Point) -> pathfinder.Danger:
        """The monsters (rows of x, y, z, range) that may see somebody on the way over these spots or beside it."""
        if not len(rows):
            return pathfinder.NO_DANGER
        spots, reach = np.array([(p.x, p.y) for p in way], float), rows[:, 3] + FIELD_WIDTH + FIELD_SWAY
        near = rows[((rows[:, :2] >= spots.min(0) - reach[:, None]) & (rows[:, :2] <= spots.max(0) + reach[:, None])).all(1)]
        near[:, :2] //= CELL
        near[:, 3] /= CELL
        return pathfinder.danger(near)

    def _exposed(self, threats: pathfinder.Danger, *way: Point) -> float:
        """What the walk over these spots costs in sight of the monsters."""
        cell = self.geomap.cell
        return sum(pathfinder.exposure(threats, *cell(a.x, a.y), *cell(b.x, b.y), b.z) for a, b in zip(way, way[1:]))

    def _on_road(self, spot: Point) -> bool:
        ground = self.geomap.ground
        return ground is not None and ground.outside(spot.x, spot.y, spot.z) and ground.price(spot.x, spot.y)[0] < 0.5

    def _broken(self, start: Point, route: list[Point]) -> list[Point]:
        """``route`` with turns in the middle of its long legs, where the ground there is known."""
        out, last = [], start
        for turn in route:
            parts = int(last.distance(turn.x, turn.y) // LONG_LEG) + 1
            a, z = last, last.z
            for k in range(1, parts):
                x, y = (int(p + (q - p) * k / parts) for p, q in ((last.x, turn.x), (last.y, turn.y)))
                level = self.geomap.height_near(x, y, z)
                spot = None if level is None else Point(x, y, level)
                # rounding to other cells may close a narrow way
                if spot is None or not (self.geomap.straight(a, spot) and self.geomap.straight(spot, turn)):
                    break
                out.append(spot)
                a, z = spot, level
            out.append(turn)
            last = turn
        return out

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

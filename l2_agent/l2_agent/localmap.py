"""
The ground around a character: how far it is on foot to everything in sight and where an attack order gets through.

A straight line says little in a dungeon: the monster behind the wall is 200 away and 1400 on foot. :class:`LocalMap`
spreads once from the character over the cells of the geodata within ``radius`` (``_astar.c``) and then answers for every
monster, instead of a path search for each. It spreads again only when the character has gone ``STALE`` units.
"""

from __future__ import annotations

import math
import time

import numpy as np

from .geomap import CELL, GeoMap
from .knowledge import Point
from .pathfinder import STEPS

#: how far around the character the ways are known (units)
RADIUS = 1500.0
#: the character is this far from where the ways were counted: count again
STALE = 64.0
#: free ground on each side of a line to walk or to attack along
MARGIN = 16.0
#: a monster may stand on a cell nobody walks to (a wall, an edge): one this near to it will do (cells) ...
NEAR_CELLS = 3
#: ... on the same floor
FLOOR = 64


class LocalMap:
    """The ways from a character to the places around it."""

    def __init__(self, session, geomap: GeoMap, radius: float = RADIUS):
        self.session = session
        self.geomap = geomap
        self.cells = int(radius / CELL)
        #: where the ways were counted from (``None``: not yet) and what was found: length, height, last step
        self.origin: Point | None = None
        self._ways: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None
        self.spreads = 0

    def refresh(self, now: float) -> None:
        """Count the ways anew when the character has moved on since."""
        here = Point(*map(int, self.session.position))
        if self.origin is not None and self.origin.distance(here.x, here.y) < STALE and abs(self.origin.z - here.z) < FLOOR:
            return
        self.origin = here
        self._ways = self.geomap.spread(here, self.cells) if self.geomap.covers(here.x, here.y) else None
        self.spreads += 1

    def within(self, spot: Point) -> bool:
        """Whether a place lies on the map (as it was counted last): only of those a missing way means there is none."""
        if self.origin is None or self._ways is None:
            return False
        (cx, cy), (ox, oy) = GeoMap.cell(spot.x, spot.y), GeoMap.cell(self.origin.x, self.origin.y)
        return max(abs(cx - ox), abs(cy - oy)) <= self.cells

    def _cell_at(self, spot: Point) -> tuple[int, int] | None:
        """The cell (of the arrays) with a way to it nearest to a place."""
        if not self.within(spot):
            return None
        spot = self.geomap.grounded(spot)
        length, height, _ = self._ways
        (cx, cy), (ox, oy) = GeoMap.cell(spot.x, spot.y), GeoMap.cell(self.origin.x, self.origin.y)
        x, y = cx - ox + self.cells, cy - oy + self.cells
        x0, y0 = max(0, x - NEAR_CELLS), max(0, y - NEAR_CELLS)
        near = np.s_[x0:x + NEAR_CELLS + 1, y0:y + NEAR_CELLS + 1]
        good = (length[near] >= 0) & (np.abs(height[near].astype(np.int32) - spot.z) <= FLOOR)
        if not good.any():
            return None
        xs, ys = np.nonzero(good)
        i = int(np.argmin((xs + x0 - x) ** 2 + (ys + y0 - y) ** 2))
        return int(xs[i]) + x0, int(ys[i]) + y0

    def length_to(self, spot: Point) -> float | None:
        """The way on foot to a place (units), ``None`` when the map knows none."""
        self.refresh(time.time())
        cell = self._cell_at(spot)
        return float(self._ways[0][cell]) * CELL if cell is not None else None

    def way_length(self, object_id: int, now: float) -> float | None:
        """The way on foot to a creature in sight (units), ``None``: there is none, or it is off the map."""
        spot = self.session.tracker.position(object_id, now)
        return self.length_to(Point(*map(int, spot))) if spot is not None else None

    def route(self, spot: Point) -> list[Point] | None:
        """The turns of the way to a place (or to the cell nearest to it), ``None`` when the map knows none."""
        self.refresh(time.time())
        cell = self._cell_at(spot)
        if cell is None:
            return None
        _, height, came = self._ways
        ox, oy = GeoMap.cell(self.origin.x, self.origin.y)
        x, y = cell
        way = [(x, y)]
        while came[x, y]:
            dx, dy = STEPS[came[x, y]]
            x, y = x - dx, y - dy
            way.append((x, y))
        return self.geomap.turns(np.array([(x + ox - self.cells, y + oy - self.cells, height[x, y])
                                           for x, y in reversed(way)], np.int32))

    def clear(self, a: Point, b: Point, reach: float = 0.0) -> bool:
        """
        Whether an attack order from ``a`` gets within ``reach`` of ``b``: the server walks it over open cells only
        (``GeoMap.last_free``), and a line ``MARGIN`` to each side is free too, for the places are a little off.
        """
        far, b = a.distance(b.x, b.y), self.geomap.grounded(b)
        if far <= reach:
            return self.geomap.straight(a, b, strict=False)
        if not self.geomap.last_free(a, b, reach)[1]:
            return False
        if far - reach <= 2 * MARGIN:
            return True
        # the ends are where the two stand, beside a wall or not: the sides count between them
        ux, uy = (b.x - a.x) / far, (b.y - a.y) / far
        for side in (-MARGIN, MARGIN):
            ends = [Point(int(a.x + ux * d - uy * side), int(a.y + uy * d + ux * side), z)
                    for d, z in ((MARGIN, a.z), (far - max(reach, MARGIN), b.z))]
            if not self.geomap.straight(*ends, strict=False):
                return False
        return True

    def seen(self, a: Point, b: Point) -> bool:
        """Whether an arrow or a spell gets from ``a`` to ``b`` (nearly: over the ground, not over a low wall)."""
        return self.geomap.straight(a, self.geomap.grounded(b), strict=False)

    @staticmethod
    def way_of(a: Point, route: list[Point]) -> float:
        """The length of a route from ``a``."""
        return sum(math.hypot(q.x - p.x, q.y - p.y) for p, q in zip([a, *route], route))

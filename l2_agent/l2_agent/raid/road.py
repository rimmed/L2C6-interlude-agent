"""
The way to a raid boss: the gatekeeper's exit next to it, the monsters on the way from there, and the spots along it where
a party gathers and where a scout looks from.
"""

from __future__ import annotations

import math

from ..knowledge import Knowledge, Point
from .book import Boss

#: a party meets so far from the boss, out of its sight; from there on :class:`~.play.RaidPlay` leads it to the camp
MEETS = 2400.0
#: who only looks stands so far from it (the server shows what is within some 2000), nearer if it sees nothing; not where
#: more monsters attack than elsewhere
LOOKS, NEARER = (1700.0, 1500.0, 1300.0), 1000.0
#: ... looked for on so many sides, at the height of the boss's own ground
SIDES, STEEP = 8, 400.0


class RaidRoad:
    """``geomap``: ``None`` where there is none: straight lines then."""

    def __init__(self, boss: Boss, geomap=None, knowledge: Knowledge | None = None):
        self.boss = boss
        self.geomap = geomap
        self.knowledge = knowledge or Knowledge.shared()
        self._route: tuple[Point, list[Point] | None] | None = None

    def ground(self) -> Point:
        """Where it stands: its height in the table may be far off the ground."""
        at = self.boss.spot
        z = self.geomap.height_near(at.x, at.y, at.z) if self.geomap is not None else None
        return Point(at.x, at.y, int(at.z if z is None else z))

    def place(self, level: int) -> dict | None:
        """The spot for the party as the hunting places have it, ``None``: no feet get there from the gatekeeper."""
        boss, known = self.ground(), self.knowledge.way_to(self.ground(), level) or {}
        exit_ = Point(*map(int, known["exit"])) if known.get("exit") else None
        if exit_ is None or exit_.distance(boss.x, boss.y) <= MEETS:
            return {"place": self.boss.name, "x": boss.x, "y": boss.y, "z": boss.z} if exit_ is None else \
                {"place": self.boss.name, "x": exit_.x, "y": exit_.y, "z": exit_.z}
        spot = self.before(exit_, MEETS)
        if spot is None:
            return None
        return {"place": self.boss.name, "x": spot.x, "y": spot.y, "z": spot.z, **known}

    def route(self, start: Point) -> list[Point] | None:
        if self._route is None or self._route[0] != start:
            goal = self.ground()
            path = self.geomap.find_path(start, goal) if self.geomap is not None else [goal]
            self._route = (start, [start, *path] if path is not None else None)
        return self._route[1]

    def before(self, start: Point, far: float) -> Point | None:
        """The first point of the way from ``start`` that is no farther than ``far`` from the boss."""
        way, goal = self.route(start), self.ground()
        if way is None:
            return None
        for a, b in zip(way, way[1:]):
            steps = max(int(math.dist((a.x, a.y), (b.x, b.y)) // 50), 1)
            for i in range(steps + 1):
                x, y = a.x + (b.x - a.x) * i / steps, a.y + (b.y - a.y) * i / steps
                if goal.distance(x, y) <= far:
                    return self._on_ground(x, y, a.z + (b.z - a.z) * i / steps)
        return way[-1]

    def lookout(self, start: Point) -> Point | None:
        """Where to look from: on the way or beside the boss, where the fewest monsters attack on sight."""
        goal = self.ground()
        first = [p for far in LOOKS if (p := self.before(start, far)) is not None]
        if not first:
            return None
        far, sides = LOOKS[1], []
        for i in range(SIDES):
            turn = 2 * math.pi * i / SIDES
            p = self._on_ground(goal.x + far * math.cos(turn), goal.y + far * math.sin(turn), goal.z)
            if abs(p.z - goal.z) <= STEEP:
                sides.append(p)
        spots = [*first, *sides]
        fierce = self.knowledge.fierce_at(spots, self.boss.level) or [0] * len(spots)
        # the ones on the way come first: a side is taken only when it is quieter, and feet reach it
        for _, i in sorted((n, i) for i, n in enumerate(fierce)):
            if i < len(first) or self.geomap is not None and self.geomap.find_path(first[0], spots[i]) is not None:
                return spots[i]
        return first[0]

    def _on_ground(self, x: float, y: float, z: float) -> Point:
        at = self.geomap.height_near(x, y, z) if self.geomap is not None else None
        return Point(int(x), int(y), int(z if at is None else at))

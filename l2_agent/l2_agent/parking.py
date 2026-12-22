"""
Where the buffers stand while the main character hunts: near enough that it runs over for its dances and songs in a few
seconds, far enough from the aggressive monsters that none of them comes for the buffers.

Candidates lie on rings round the centre of the hunt (close ones in a town, where nothing attacks). A candidate must
have ground, be dry, keep clear of the aggressive monsters (the spawns of the knowledge service, with room for how far
they roam, and the ones in sight) and of the spots where a buffer was attacked before, and be reachable from the
centre. Of the safe ones the closest to the centre wins, with a little chance in it.
"""

from __future__ import annotations

import logging
import math
import random
from dataclasses import dataclass

from .knowledge import Point

log = logging.getLogger(__name__)

#: rings (distance from the centre of the hunt) where the buffers may stand; in a town close by
RINGS = (600.0, 850.0, 1150.0, 1500.0, 1900.0, 2400.0)
TOWN_RINGS = (150.0, 250.0, 380.0)
ANGLES = 16
#: an aggressive monster's spawn centre: its range plus this much, for how far it roams round the centre
ROAM = 700.0
#: one in sight: this range is assumed (the templates do not say) plus a margin
SEEN_RANGE, SEEN_MARGIN = 600.0, 250.0
#: monsters this much higher or lower do not count (another floor)
FLOOR = 500.0
#: the ground of a candidate at most this much above or below the centre
HEIGHT = 400.0
#: a spot where a buffer was attacked keeps the next ones this far off
BANNED = 700.0
#: other players this close to a candidate make it worse
CROWD = 200.0
#: candidates tried for a way to them, the closest first
PATH_TRIES = 6


@dataclass
class Spot:
    """A place to stand and how much room it leaves to the nearest danger."""

    point: Point
    clearance: float


def choose(geomap, centre: Point, spawns: list[tuple], seen: list[tuple], players: list[tuple] = (),
           banned: list[Point] = (), town: bool = False, rng: random.Random | None = None) -> Spot | None:
    """
    The place for the buffers round ``centre``, ``None`` when none is safe. ``spawns``: (x, y, z, range) of the
    aggressive monsters' spawns; ``seen``: (x, y, z) of the aggressive monsters in sight; ``players``: (x, y).
    Runs the route searches: call it on a worker thread.
    """
    rng = rng or random.Random()
    candidates = []
    turn = rng.uniform(0, 2 * math.pi)
    for ring in TOWN_RINGS if town else RINGS:
        for k in range(ANGLES):
            a = turn + 2 * math.pi * k / ANGLES
            x, y = int(centre.x + ring * math.cos(a)), int(centre.y + ring * math.sin(a))
            z = geomap.height_near(x, y, centre.z) if geomap is not None else centre.z
            if z is None or abs(z - centre.z) > HEIGHT:
                continue
            if geomap is not None and geomap.wet(*geomap.cell(x, y), z):
                continue
            if any(b.distance(x, y) < BANNED for b in banned):
                continue
            clearance = min([math.hypot(x - sx, y - sy) - (r + ROAM) for sx, sy, sz, r in spawns
                             if abs(sz - z) < FLOOR] +
                            [math.hypot(x - mx, y - my) - (SEEN_RANGE + SEEN_MARGIN) for mx, my, mz in seen
                             if abs(mz - z) < FLOOR], default=math.inf)
            if clearance < 0:
                continue
            crowd = sum(math.hypot(x - px, y - py) < CROWD for px, py in players)
            score = ring + 400.0 * crowd + rng.uniform(0, 150)
            candidates.append((score, Spot(Point(x, y, z), clearance)))
    candidates.sort(key=lambda c: c[0])
    for _, spot in candidates[:PATH_TRIES]:
        if geomap is None or geomap.find_path(centre, spot.point) is not None:
            return spot
    return None


def place(spot: Point, index: int, rng: random.Random) -> Point:
    """Where buffer ``index`` stands at the spot: the buffers side by side, a little apart."""
    if index == 0:
        return spot
    a = rng.uniform(0, 2 * math.pi)
    d = rng.uniform(70, 160)
    return Point(int(spot.x + d * math.cos(a)), int(spot.y + d * math.sin(a)), spot.z)

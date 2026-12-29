"""
The ways to a player's taste (:mod:`l2_agent.waytaste`) against the shortest ones, on the geodata alone, no server::

    python -m l2_agent.testing.ways_check [--count 120] [--players 4] [--seed 0] [--jobs 2] [--json ways.json]

From towns and villages to random spots of the mainland and back. A line for each range of distances: seconds of a search
(mean, longest), how much longer the way is, its share on roads and among monsters, metres up and down, turns, and how
much of one player's way runs within 50 units of another's.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import time
from multiprocessing import get_context

import numpy as np

from .. import pathfinder
from ..geomap import MAX_CLIMB, MAX_STEP, GeoMap, way_length
from ..groundmap import GroundMap
from ..knowledge import Point
from ..lane import LaneShaper
from ..persona import Persona
from ..waytaste import Trip, WayTaste

#: Gludio, Gludin, Dion, Giran, Oren, Aden, Heine, the Elven Village, the Orc Village, the Dwarven Village, Goddard
TOWNS = ((-14225, 123540), (-82687, 150842), (19025, 145245), (83551, 147945), (82971, 53207), (147450, 27064),
         (111455, 219400), (46951, 51550), (-45113, -113598), (115113, -178212), (147725, -56517))
#: known journeys looked at one by one: town to town
JOURNEYS = {"Gludin-Gludio": (1, 0), "Gludio-Dion": (0, 2), "Dion-Giran": (2, 3)}
FAR = (1000, 1800, 3000, 6000, 12000, 20000, 28000)
STEP, BESIDE = 64.0, 50.0

_map: GeoMap | None = None


def ground_at(geo: GeoMap, x: float, y: float) -> Point | None:
    """The spot on the painted ground there."""
    rx, ry = geo._region_of(*geo.cell(x, y))
    if f"{rx}_{ry}" not in geo.ground.regions or not geo.covers(x, y):
        return None
    geo.ground.outside(x, y, 0)
    level = geo.ground._levels[f"{rx}_{ry}"][int(y % 32768) // 256, int(x % 32768) // 256]
    here = geo.layer(*geo.cell(x, y), float(level))
    return Point(int(x), int(y), here[0]) if here is not None and geo.ground.outside(x, y, here[0]) else None


def samples(start: Point, route: list[Point]) -> np.ndarray:
    """(x, y) every ``STEP`` units of the way."""
    out = []
    for a, b in zip([start, *route], route):
        n = max(int(a.distance(b.x, b.y) / STEP), 1)
        out += [(a.x + (b.x - a.x) * k / n, a.y + (b.y - a.y) * k / n) for k in range(n)]
    return np.array(out)


def measure(geo: GeoMap, start: Point, route: list[Point]) -> dict:
    spots = samples(start, route)
    off, wild = np.array([geo.ground.price(x, y) for x, y in spots]).T
    heights, z = [], start.z
    for x, y in spots:
        z = geo.height_near(x, y, z) or z
        heights.append(z)
    return {"length": way_length(start, route), "road": 1 - off.mean(), "wild": float((wild > 0.3).mean()),
            "climb": float(np.abs(np.diff(heights)).sum()), "turns": len(route)}


def clear(geo: GeoMap, a: Point, b: Point) -> bool:
    """Whether the server lets a character go straight from ``a`` to ``b``, swimming too."""
    (ax, ay), (bx, by) = geo.cell(a.x, a.y), geo.cell(b.x, b.y)
    regs, water = geo._compiled(min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))
    return pathfinder.line(regs, water, ax, ay, a.z, bx, by, MAX_CLIMB, MAX_STEP, False, True) != pathfinder.BLOCKED


def beside(a: np.ndarray, b: np.ndarray) -> float:
    """The share of the way ``a`` within ``BESIDE`` units of ``b``."""
    return float(np.mean([((b - p) ** 2).sum(1).min() < BESIDE ** 2 for p in a]))


def journey(job: tuple) -> dict | None:
    """One pair of places: the shortest way and the players' ones."""
    global _map
    name, a, b, players = job
    if _map is None:
        _map = GeoMap()
        _map.ground = GroundMap()
    geo = _map
    start, goal = ground_at(geo, *a), ground_at(geo, *b)
    if start is None or goal is None:
        return None
    geo.find_path(start, goal)  # the regions are read
    geo._long_way = None
    began = time.perf_counter()
    plain = geo.find_path(start, goal)
    spent = [time.perf_counter() - began]
    if not plain:
        return None
    routes = []
    for k in range(players):
        geo._long_way = None  # not the rest of the last player's way
        trip = Trip(WayTaste.of(Persona.draw(f"p{k}"), f"p{k}"), 7 * k + 1)
        if not k:
            geo.find_path(start, goal, (), trip)  # the overviews of the regions are made
            geo._long_way = None
        began = time.perf_counter()
        route = geo.find_path(start, goal, (), trip)
        spent.append(time.perf_counter() - began)
        if not route:
            return {"name": name, "lost": True}
        routes.append(LaneShaper(geo).shape(start, route, trip))
    spots = [samples(start, r) for r in routes]
    legs = [(p, q) for r in routes for p, q in zip([start, *r], r)]
    each = [measure(geo, start, r) for r in routes]
    return {"name": name, "far": start.distance(goal.x, goal.y), "s": spent, "plain": measure(geo, start, plain),
            "taste": {k: float(np.mean([m[k] for m in each])) for k in each[0]},
            "clear": float(np.mean([clear(geo, p, q) for p, q in legs])),
            "beside": float(np.mean([beside(p, q) for p in spots for q in spots if p is not q])),
            "routes": [[(p.x, p.y) for p in (start, *r)] for r in (plain, *routes)]}


def pairs(count: int, seed: int) -> list[tuple]:
    rng, out = random.Random(seed), []
    for i in range(count):
        town, angle, far = rng.choice(TOWNS), rng.uniform(0, 2 * math.pi), rng.choice(FAR) * rng.uniform(0.7, 1.2)
        spot = (int(town[0] + far * math.cos(angle)), int(town[1] + far * math.sin(angle)))
        out.append((f"{i}", town, spot) if rng.random() < 0.5 else (f"{i}", spot, town))
    return out


def line(name: str, rows: list[dict]) -> str:
    def mean(kind: str, key: str) -> float:
        return float(np.mean([r[kind][key] for r in rows]))

    longer = np.mean([r["taste"]["length"] / r["plain"]["length"] for r in rows])
    times = [t for r in rows for t in r["s"][1:]]
    return (f"{name:14} n={len(rows):3}  s {np.mean([r['s'][0] for r in rows]):.2f}->{np.mean(times):.2f}, longest "
            f"{max(r['s'][0] for r in rows):.1f}->{max(times):.1f}  length x{longer:.2f}  "
            f"road {mean('plain', 'road'):.0%}->{mean('taste', 'road'):.0%}  "
            f"wild {mean('plain', 'wild'):.0%}->{mean('taste', 'wild'):.0%}  "
            f"climb {mean('plain', 'climb'):.0f}->{mean('taste', 'climb'):.0f}  "
            f"turns {mean('plain', 'turns'):.0f}->{mean('taste', 'turns'):.0f}  "
            f"beside {np.mean([r['beside'] for r in rows]):.0%}  clear legs {np.mean([r['clear'] for r in rows]):.1%}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--count", type=int, default=120)
    p.add_argument("--players", type=int, default=4)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--json", help="write every journey there, with its ways")
    a = p.parse_args()
    known = [(name, TOWNS[i], TOWNS[k]) for name, (i, k) in JOURNEYS.items()]
    jobs = [(*pair, a.players) for pair in known + pairs(a.count, a.seed)]
    with get_context("spawn").Pool(a.jobs) as pool:
        found = [r for r in pool.imap(journey, jobs) if r]
    good = [r for r in found if "lost" not in r]
    for name in JOURNEYS:
        if rows := [r for r in good if r["name"] == name]:
            print(line(name, rows))
    for low, high in ((0, 2000), (2000, 4500), (4500, 9000), (9000, 16000), (16000, 40000)):
        if rows := [r for r in good if low <= r["far"] < high and r["name"] not in JOURNEYS]:
            print(line(f"{low}-{high}", rows))
    print(f"{len(jobs)} pair(s), {len(good)} with a way; ways lost to a taste: {len(found) - len(good)}")
    if a.json:
        with open(a.json, "w") as f:
            json.dump(found, f)


if __name__ == "__main__":
    main()

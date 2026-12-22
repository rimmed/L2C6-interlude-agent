"""
Parity and speed of the C A* (``l2_agent/pathfinder.py``) against the former numba one (``pathfinder_numba.py``).

Every case runs the search the way ``GeoMap.find_path`` does (each margin, each table size) with both, and the two
must give the same statuses, the same cells of the way and the same turn points; the straight lines between the turns
and from start to goal, and the cell helpers (nearest layer, water, danger) are compared too.

    python -m l2_agent.testing.astar_parity random --pairs 10000 --workers 6 --out parity.json
    python -m l2_agent.testing.astar_parity routes routes.jsonl --out live.json   # recorded by route_log
    python -m l2_agent.testing.astar_parity random --pairs 1500 --workers 1 --out bench.json   # timings: one worker
    python -m l2_agent.testing.astar_parity cold                                   # first call in a fresh process

Random pairs start in the regions already in the shared cache (``--all-regions``: any) and go 5-60, 60-400 or
400-2000 cells away; a third of them have monsters to keep away from near the straight line.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from .. import geomap as gm
from .. import pathfinder as c_impl
from ..knowledge import Point

CLASSES = {"short": (5, 60), "medium": (60, 400), "long": (400, 2000)}


class _Numba:
    """The numba reference with the arguments the way it took them."""

    def __init__(self):
        from numba.typed import List

        from . import pathfinder_numba as nb
        self.nb, self.List = nb, List

    def view(self, geo, x0, y0, x1, y1):
        layers, heights, nswes, grid, gx0, gy0, zones, nodes = geo.box_arrays(x0, y0, x1, y1)
        lists = (self.List(), self.List(), self.List())
        for items, arrays in zip(lists, (layers, heights, nswes)):
            for a in arrays:
                items.append(a)
        return (*lists, grid, gx0, gy0), (zones, nodes)

    def danger(self, arr):
        return arr


class _C:
    def view(self, geo, x0, y0, x1, y1):
        layers, heights, nswes, grid, gx0, gy0, zones, nodes = geo.box_arrays(x0, y0, x1, y1)
        return c_impl.regions(layers, heights, nswes, grid, gx0, gy0), c_impl.water(zones, nodes)

    def danger(self, arr):
        return c_impl.danger(arr)


class Runner:
    """One implementation over the geodata, with its views of the boxes the searches use."""

    def __init__(self, geo: gm.GeoMap, impl, mod):
        self.geo, self.impl, self.mod = geo, impl, mod
        self.views: dict = {}

    def view(self, x0, y0, x1, y1):
        key = (x0 >> 11, y0 >> 11, x1 >> 11, y1 >> 11)
        if key not in self.views:
            if len(self.views) > 4:
                self.views.clear()
            self.views[key] = self.impl.view(self.geo, x0, y0, x1, y1)
        return self.views[key]

    def route(self, start: Point, goal: Point, danger) -> dict:
        """What ``find_path`` does, with every intermediate result and the times of the search and of the turns."""
        geo, mod = self.geo, self.mod
        s, g = geo.cell(start.x, start.y), geo.cell(goal.x, goal.y)
        arr = np.array([(*geo.cell(x, y), z, r / gm.CELL) for x, y, z, r in danger], np.float64).reshape(-1, 4)
        threats = self.impl.danger(arr)
        tries, picks, t_search, t_turns, way = [], None, 0.0, 0.0, None
        for margin in gm.MARGINS:
            box = (min(s[0], g[0]) - margin, min(s[1], g[1]) - margin,
                   max(s[0], g[0]) + margin + 1, max(s[1], g[1]) + margin + 1)
            regs, water = self.view(box[0], box[1], box[2] - 1, box[3] - 1)
            for bits in gm.NODE_BITS:
                t = time.perf_counter()
                way, status = mod.search(regs, water, threats, *s, int(start.z), *g, int(goal.z), box, gm.GOAL_CELLS,
                                         gm.MAX_CLIMB, gm.MAX_STEP, bits)
                t_search += time.perf_counter() - t
                tries.append((margin, bits, int(status), np.asarray(way, np.int32)))
                if status >= 0:
                    break
            if status > 0:
                t = time.perf_counter()
                picks = mod.turns(regs, water, threats, way, gm.MAX_CLIMB, gm.MAX_STEP, gm.LONGEST) \
                    if len(way) > 1 else [0]
                t_turns = time.perf_counter() - t
                picks = [int(i) for i in picks]
                break
        # the straight lines: start to goal and between the turns, strict and not
        lines = []
        regs, water = self.view(min(s[0], g[0]), min(s[1], g[1]), max(s[0], g[0]), max(s[1], g[1]))
        for strict in (True, False):
            lines.append(int(mod.line(regs, water, *s, int(start.z), *g, gm.MAX_CLIMB, gm.MAX_STEP, strict)))
        if picks and way is not None and len(way) > 1:
            pts = [0, *picks]
            for a, b in zip(pts, pts[1:]):
                p, q = way[a], way[b]
                for strict in (True, False):
                    lines.append(int(mod.line(regs_for(self, p, q)[0], regs_for(self, p, q)[1], int(p[0]), int(p[1]),
                                              int(p[2]), int(q[0]), int(q[1]), gm.MAX_CLIMB, gm.MAX_STEP, strict)))
        # the cell helpers at the start and the goal
        cells = []
        for cx, cy, z in ((*s, int(start.z)), (*g, int(goal.z))):
            r, w = self.view(cx, cy, cx, cy)
            cells.append([int(v) for v in mod.nearest(r, cx, cy, z)] + [bool(mod.is_wet(w, cx, cy, z))])
            if len(arr):
                cells.append([float(mod.peril(threats, float(cx), float(cy), float(z))),
                              float(mod.exposure(threats, s[0], s[1], cx, cy, z))])
        return {"tries": tries, "picks": picks, "lines": lines, "cells": cells, "t_search": t_search,
                "t_turns": t_turns}


def regs_for(runner: Runner, p, q):
    return runner.view(min(int(p[0]), int(q[0])), min(int(p[1]), int(q[1])), max(int(p[0]), int(q[0])),
                       max(int(p[1]), int(q[1])))


def _cell_point(geo: gm.GeoMap, rng, cx: int, cy: int) -> Point | None:
    region = geo.region(*geo._region_of(cx, cy))
    if region is None:
        return None
    layers, height, _ = region
    n = int(layers[cx & 2047, cy & 2047])
    if n == 0:
        return None
    z = int(height[cx & 2047, cy & 2047, int(rng.integers(n))])
    x, y = geo.centre(cx, cy)
    return Point(x, y, z)


def random_case(geo: gm.GeoMap, regions: list, seed: int, index: int) -> dict | None:
    rng = np.random.default_rng((seed, index))
    cls = list(CLASSES)[index % 3]
    lo, hi = CLASSES[cls]
    for _ in range(200):
        rx, ry = regions[int(rng.integers(len(regions)))]
        cx = ((rx - gm.TILE_ZERO_X) << 11) + int(rng.integers(2048))
        cy = ((ry - gm.TILE_ZERO_Y) << 11) + int(rng.integers(2048))
        start = _cell_point(geo, rng, cx, cy)
        if start is None:
            continue
        d, a = rng.uniform(lo, hi), rng.uniform(0, 2 * np.pi)
        gx, gy = cx + int(d * np.cos(a)), cy + int(d * np.sin(a))
        if geo._region_of(gx, gy) not in regions:
            continue
        goal = _cell_point(geo, rng, gx, gy)
        if goal is None:
            continue
        danger = []
        if index % 9 in (1, 4, 7) and cls != "short" or index % 9 == 2:
            for _ in range(int(rng.integers(2, 7))):
                t = rng.uniform(0.1, 0.9)
                px = start.x + (goal.x - start.x) * t + rng.normal(0, 300)
                py = start.y + (goal.y - start.y) * t + rng.normal(0, 300)
                danger.append((float(px), float(py), float(start.z + (goal.z - start.z) * t), float(rng.uniform(300, 900))))
        return {"index": index, "class": cls, "start": [start.x, start.y, start.z], "goal": [goal.x, goal.y, goal.z], "danger": danger}
    return None


def compare(a: dict, b: dict) -> list[str]:
    diffs = []
    if [t[:3] for t in a["tries"]] != [t[:3] for t in b["tries"]]:
        diffs.append(f"statuses {[t[:3] for t in a['tries']]} != {[t[:3] for t in b['tries']]}")
    else:
        for ta, tb in zip(a["tries"], b["tries"]):
            if not np.array_equal(ta[3], tb[3]):
                diffs.append(f"way at margin {ta[0]} bits {ta[1]}: {len(ta[3])} vs {len(tb[3])} cells")
    if a["picks"] != b["picks"]:
        diffs.append(f"turns {a['picks']} != {b['picks']}")
    if a["lines"] != b["lines"]:
        diffs.append(f"lines {a['lines']} != {b['lines']}")
    if a["cells"] != b["cells"]:
        diffs.append(f"cells {a['cells']} != {b['cells']}")
    return diffs


_STATE: dict = {}


def _init():
    geo = gm.GeoMap()
    _STATE["geo"] = geo
    _STATE["c"] = Runner(geo, _C(), c_impl)
    numba = _Numba()
    _STATE["nb"] = Runner(geo, numba, numba.nb)
    # warm both: numba loads its compiled code on the first call
    case = random_case(geo, _cached(geo), 0, 1)
    for r in (_STATE["c"], _STATE["nb"]):
        r.route(Point(*case["start"]), Point(*case["goal"]), [(case["start"][0], case["start"][1], case["start"][2], 400.0)])


def _cached(geo: gm.GeoMap) -> list:
    """The regions already in the shared cache."""
    return sorted(k for k in geo.index if (geo.cache_dir / f"{k[0]}_{k[1]}_layers.npy").exists())


def _run(case: dict) -> dict:
    start, goal = Point(*case["start"]), Point(*case["goal"])
    if not (_STATE["geo"].covers(start.x, start.y) and _STATE["geo"].covers(goal.x, goal.y)):
        return {**case, "skipped": True}
    order = ("c", "nb") if case["index"] % 2 else ("nb", "c")  # neither always runs on a warmer cache
    res = {k: _STATE[k].route(start, goal, case["danger"]) for k in order}
    diffs = compare(res["c"], res["nb"])
    found = res["c"]["tries"][-1][2] > 0
    return {"index": case["index"], "class": case.get("class", "live"), "diffs": diffs, "found": found,
            "cells": len(res["c"]["tries"][-1][3]), "tries": len(res["c"]["tries"]),
            "turns": len(res["c"]["picks"] or []), "danger": len(case["danger"]),
            "c": [res["c"]["t_search"], res["c"]["t_turns"]], "nb": [res["nb"]["t_search"], res["nb"]["t_turns"]],
            **({"case": case} if diffs else {})}


def _cases_random(args) -> list[dict]:
    geo = gm.GeoMap()
    if args.all_regions:
        regions = sorted(geo.index)
    else:
        regions = _cached(geo)
    cases = []
    for i in range(args.pairs):
        case = random_case(geo, regions, args.seed, i)
        if case is not None:
            cases.append(case)
    print(f"{len(cases)} case(s) in {len(regions)} region(s)", file=sys.stderr)
    return cases


def _cases_routes(path: Path) -> list[dict]:
    cases = []
    for i, line in enumerate(path.read_text().splitlines()):
        rec = json.loads(line)
        cases.append({"index": i, "class": "live", "start": rec["start"], "goal": rec["goal"],
                      "danger": [tuple(d) for d in rec.get("danger", [])]})
    return cases


def _pct(values, q):
    return float(np.percentile(values, q) * 1000) if len(values) else None


def summary(results: list[dict]) -> dict:
    done = [r for r in results if not r.get("skipped")]
    out = {"cases": len(done), "skipped": len(results) - len(done), "found": sum(r["found"] for r in done),
           "mismatches": sum(bool(r["diffs"]) for r in done), "classes": {}}
    for cls in sorted({r["class"] for r in done}):
        rs = [r for r in done if r["class"] == cls]
        row = {"cases": len(rs), "found": sum(r["found"] for r in rs), "mismatches": sum(bool(r["diffs"]) for r in rs)}
        for impl in ("c", "nb"):
            search = [r[impl][0] for r in rs]
            total = [r[impl][0] + r[impl][1] for r in rs]
            row[impl] = {"search_p50_ms": _pct(search, 50), "search_p99_ms": _pct(search, 99),
                         "search_max_ms": _pct(search, 100), "with_turns_p50_ms": _pct(total, 50),
                         "with_turns_p99_ms": _pct(total, 99)}
        out["classes"][cls] = row
    out["examples"] = [r for r in done if r["diffs"]][:20]
    return out


def cold() -> dict:
    """Seconds of the first route in a fresh process (with loading the code) and of the same route again, for each."""
    code = """
import time; t0 = time.perf_counter()
from l2_agent import geomap as gm
from l2_agent.knowledge import Point
from l2_agent.testing.astar_parity import Runner, _C, _Numba, _cached, random_case
geo = gm.GeoMap(); case = random_case(geo, _cached(geo), 0, 1)
s, g = Point(*case["start"]), Point(*case["goal"])
geo.box_arrays(*geo.cell(s.x, s.y), *geo.cell(g.x, g.y))
which = "%s"
t1 = time.perf_counter()
if which == "c":
    import l2_agent.pathfinder as c_impl
    r = Runner(geo, _C(), c_impl)
else:
    n = _Numba(); r = Runner(geo, n, n.nb)
r.route(s, g, [(s.x, s.y, s.z, 400.0)])
t2 = time.perf_counter()
r.route(s, g, [(s.x, s.y, s.z, 400.0)])
print(t2 - t1, time.perf_counter() - t2)
"""
    out = {}
    for which in ("c", "nb"):
        times = []
        for _ in range(3):
            res = subprocess.run([sys.executable, "-c", code % which], capture_output=True, text=True, check=True)
            first, again = (float(v) for v in res.stdout.split()[-2:])
            times.append({"first_s": round(first, 3), "again_s": round(again, 3)})
        out[which] = times
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("random")
    r.add_argument("--pairs", type=int, default=10000)
    r.add_argument("--seed", type=int, default=1)
    r.add_argument("--all-regions", action="store_true")
    for p in (r, sub.add_parser("routes")):
        if p is not r:
            p.add_argument("file", type=Path)
        p.add_argument("--workers", type=int, default=1)
        p.add_argument("--out", type=Path)
    sub.add_parser("cold")
    args = ap.parse_args(argv)
    if args.cmd == "cold":
        print(json.dumps(cold(), indent=1))
        return 0
    cases = _cases_random(args) if args.cmd == "random" else _cases_routes(args.file)
    started = time.time()
    if args.workers > 1:
        with mp.get_context("fork").Pool(args.workers, initializer=_init) as pool:
            results = pool.map(_run, cases, chunksize=8)
    else:
        _init()
        results = [_run(c) for c in cases]
    out = summary(results)
    out["seconds"] = round(time.time() - started, 1)
    out["workers"] = args.workers
    text = json.dumps(out, indent=1, default=str)
    if args.out:
        args.out.write_text(text)
    print(text[:4000])
    return 1 if out["mismatches"] else 0


if __name__ == "__main__":
    sys.exit(main())

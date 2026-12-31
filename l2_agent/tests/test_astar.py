"""
The C A* (``l2_agent/_astar.c`` through ``l2_agent/pathfinder.py``) on a made-up world: three regions with hills,
walls, bridges (two layers), holes and a missing region, water zones of every shape and monsters.

* the same answers as the former numba code (``l2_agent/testing/pathfinder_numba.py``), when numba is installed;
* no memory error and no undefined behaviour: the same calls once more in a child process with the library built
  with AddressSanitizer and UndefinedBehaviorSanitizer (skipped without a compiler that has them).

The parity on the real geodata (10 000 pairs and the routes of live agents): ``python -m l2_agent.testing.astar_parity``.
Run from ``l2_agent/``: ``python -m unittest tests.test_astar``.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from l2_agent import pathfinder as c_impl

ROOT = Path(__file__).resolve().parents[1]
MAX_CLIMB, MAX_DROP, LONGEST, GOAL_CELLS = 40, 48, 150, 14


def world(seed: int = 3) -> tuple:
    """(layers, heights, nswes, grid, gx0, gy0, zones, nodes): regions (1, 0), (0, 1), (1, 1); (0, 0) is missing."""
    rng = np.random.default_rng(seed)
    ii, jj = np.meshgrid(np.arange(2048), np.arange(2048), indexing="ij")
    layers, heights, nswes = [], [], []
    for r in range(3):
        base = (120 * np.sin(ii / (90 + 30 * r)) + 90 * np.cos(jj / 70) + 0.15 * ii).astype(np.int16)
        h = np.zeros((2048, 2048, 2), np.int16)
        h[:, :, 0] = base
        h[:, :, 1] = base + 220  # a second layer (a bridge, a floor) where layers says 2
        n = np.full((2048, 2048, 2), 15, np.uint8)
        lay = np.ones((2048, 2048), np.uint8)
        lay[rng.random((2048, 2048)) < 0.01] = 2
        lay[rng.random((2048, 2048)) < 0.003] = 0
        for _ in range(60):  # walls: cells shut on some sides, and a high step
            x, y, length = (int(v) for v in rng.integers(0, 2048, 3))
            xs = slice(x, min(2048, x + length % 300))
            n[xs, y, 0] = rng.integers(0, 16)
            h[xs, y, 0] += 60
        n[rng.random((2048, 2048, 2)) < 0.02] = rng.integers(0, 16)
        layers.append(lay)
        heights.append(h)
        nswes.append(n)
    grid = np.array([[-1, 1], [0, 2]], np.int64)  # grid[rx, ry]
    zones = np.array([
        (0, 2048 * 16 + 4000, 2048 * 16 + 9000, 800, 7000, -1000, 400, 0, 0, 0),            # a box
        (1, 2048 * 16 + 20000, 2048 * 16 + 26000, 2048 * 16 + 1000, 2048 * 16 + 7000, -1000, 300, 3000, 0, 1),
        (2, 3000, 12000, 2048 * 16 + 3000, 2048 * 16 + 12000, -1000, 350, 0, 1, 5),          # a polygon
    ], np.int64)
    nodes = np.array([(2048 * 16 + 23000, 2048 * 16 + 4000), (3000, 2048 * 16 + 3000), (12000, 2048 * 16 + 5000),
                      (9000, 2048 * 16 + 12000), (4000, 2048 * 16 + 9000)], np.int64)
    return layers, heights, nswes, grid, 0, 0, zones, nodes


def cases(seed: int = 5, count: int = 160) -> list:
    """(start cell and height, goal cell and height, box margin, table bits, monsters)."""
    rng = np.random.default_rng(seed)
    out = []
    for i in range(count):
        sx, sy = int(rng.integers(0, 4096)), int(rng.integers(0, 4096))
        d = [8, 40, 200][i % 3]
        gx, gy = sx + int(rng.integers(-d, d + 1)), sy + int(rng.integers(-d, d + 1))
        danger = rng.uniform(0, 1, (int(rng.integers(0, 5)), 4)) * (d, d, 0, 0) + (min(sx, gx), min(sy, gy), 0, 0)
        danger[:, 2], danger[:, 3] = rng.uniform(-100, 300, len(danger)), rng.uniform(5, 50, len(danger))
        out.append((sx, sy, int(rng.integers(-150, 350)), gx, gy, int(rng.integers(-150, 350)), [24, 64][i % 2],
                    [8, 12, 16][i % 3], danger))
    out += [
        (100, 100, 0, 3000, 3000, 0, 16, 12, np.zeros((0, 4))),    # starts in the missing region: no way
        (2100, 10, 0, 2100, 10, 0, 16, 12, np.zeros((0, 4))),      # start is the goal
        (2047, 2047, 0, 2049, 2049, 0, 8, 10, np.zeros((0, 4))),   # across the corner of three regions
        (4095, 4095, 0, 4000, 4000, 0, 64, 6, np.zeros((0, 4))),   # the table too small, at the edge of the map
        (2100, 2100, 0, 4200, 4200, 0, 64, 16, np.zeros((0, 4))),  # the goal off the map
    ]
    return out


def run(impl, views, cs) -> list:
    """Every call of the module on the cases: the answers, comparable as they are."""
    regs, water, danger_of = views
    out = []
    for sx, sy, sz, gx, gy, gz, margin, bits, danger in cs:
        d = danger_of(np.asarray(danger, np.float64))
        box = (min(sx, gx) - margin, min(sy, gy) - margin, max(sx, gx) + margin + 1, max(sy, gy) + margin + 1)
        way, status = impl.search(regs, water, d, sx, sy, sz, gx, gy, gz, box, GOAL_CELLS, MAX_CLIMB, MAX_DROP, bits)
        way = np.asarray(way, np.int32)
        picks = [int(i) for i in impl.turns(regs, water, d, way, MAX_CLIMB, MAX_DROP, LONGEST)] if len(way) > 1 else []
        lines = [int(impl.line(regs, water, sx, sy, sz, gx, gy, MAX_CLIMB, MAX_DROP, strict, swim))
                 for strict in (True, False) for swim in (False, True)]
        cells = [tuple(int(v) for v in impl.nearest(regs, x, y, z)) + (bool(impl.is_wet(water, x, y, z)),)
                 for x, y, z in ((sx, sy, sz), (gx, gy, gz), (sx + 1, sy - 1, sz + 200))]
        risk = [float(impl.peril(d, float(sx), float(sy), float(sz))), float(impl.exposure(d, sx, sy, gx, gy, gz))] \
            if len(danger) else []
        out.append((int(status), way.tolist(), picks, lines, cells, risk))
    return out


def order(regs, water, case):
    """An attack order between the centres of the cells of a case."""
    sx, sy, sz, gx, gy = case[:5]
    return c_impl.last_free(regs, water, sx * 16 + 8, sy * 16 + 8, sz, gx * 16 + 8, gy * 16 + 8, 15.0, MAX_CLIMB, MAX_DROP)


def c_views(w):
    layers, heights, nswes, grid, gx0, gy0, zones, nodes = w
    return c_impl.regions(layers, heights, nswes, grid, gx0, gy0), c_impl.water(zones, nodes), c_impl.danger


class AStar(unittest.TestCase):
    """The searches, the turns, the lines and the cell helpers."""

    @classmethod
    def setUpClass(cls):
        cls.world = world()
        cls.cases = cases()

    def test_answers(self):
        res = run(c_impl, c_views(self.world), self.cases)
        statuses = [r[0] for r in res]
        self.assertGreater(statuses.count(1), 60, "most searches find a way")
        self.assertIn(0, statuses)
        self.assertEqual(res[-2][0], -1, "a table of 64 nodes is too small")
        self.assertEqual(res[-5][0], 0, "no way from the missing region")
        self.assertEqual(res[-4][1], [[2100, 10, res[-4][1][0][2]]], "start is the goal: one cell")
        for status, way, *_ in res:
            if status == 1:  # each step to a neighbour
                steps = np.abs(np.diff(np.array(way)[:, :2], axis=0))
                self.assertTrue((steps.max(axis=1) == 1).all() if len(way) > 1 else True)

    def test_last_free_walks_over_open_cells_only(self):
        regs, water, _ = c_views(self.world)
        stopped = arrived = 0
        for case in self.cases:
            sx, sy, sz, gx, gy = case[:5]
            end = order(regs, water, case)
            if end is None:
                self.assertEqual(c_impl.nearest(regs, sx, sy, sz)[0], -1)
                continue
            x, y, z, there = end
            if there:
                self.assertEqual((x >> 4, y >> 4), (gx, gy))
                arrived += 1
                if (x >> 4, y >> 4) != (sx, sy):
                    self.assertEqual(c_impl.nearest(regs, gx, gy, z)[2], 15)
            else:
                self.assertLessEqual(max(abs((x >> 4) - sx), abs((y >> 4) - sy)), max(abs(gx - sx), abs(gy - sy)))
                stopped += 1
        self.assertGreater(stopped, 20)
        self.assertGreater(arrived, 5)

    def test_spread_goes_where_the_search_goes(self):
        regs, water, _ = c_views(self.world)
        checked = 0
        for sx, sy, sz, gx, gy, gz, *_ in self.cases:
            ways = c_impl.spread(regs, water, sx, sy, sz, 45, MAX_CLIMB, MAX_DROP)
            if ways is None:
                self.assertEqual(c_impl.nearest(regs, sx, sy, sz)[0], -1)
                continue
            length, height, came = ways
            self.assertEqual((length[45, 45], came[45, 45]), (0, 0))
            if max(abs(gx - sx), abs(gy - sy)) > 45 or length[gx - sx + 45, gy - sy + 45] < 0:
                continue
            x, y, steps = gx - sx + 45, gy - sy + 45, 0.0
            while came[x, y]:  # back to the start, each step on the ground the server allows
                dx, dy = c_impl.STEPS[came[x, y]]
                self.assertLessEqual(int(height[x, y]) - int(height[x - dx, y - dy]), MAX_CLIMB)
                steps += 1.41421 if dx and dy else 1.0
                x, y = x - dx, y - dy
            self.assertEqual((x, y), (45, 45))
            self.assertAlmostEqual(steps, float(length[gx - sx + 45, gy - sy + 45]), places=2)
            checked += 1
        self.assertGreater(checked, 40)

    def test_to_a_taste_the_same_goals_are_reached(self):
        regs, water, danger_of = c_views(self.world)
        taste, reached = taste_of(self.world), 0
        for sx, sy, sz, gx, gy, gz, margin, bits, danger in self.cases:
            d = danger_of(np.asarray(danger, np.float64))
            box = (min(sx, gx) - margin, min(sy, gy) - margin, max(sx, gx) + margin + 1, max(sy, gy) + margin + 1)
            args = (regs, water, d, sx, sy, sz, gx, gy, gz, box, 0, MAX_CLIMB, MAX_DROP, 18)
            (plain, a), (way, b) = c_impl.search(*args), c_impl.search(*args, taste)
            self.assertEqual(a, b)
            if a == 1:
                reached += 1
                self.assertEqual(plain[-1, :2].tolist(), way[-1, :2].tolist())
                self.assertTrue((np.abs(np.diff(way[:, :2], axis=0)).max(axis=1) == 1).all() if len(way) > 1 else True)
        self.assertGreater(reached, 40)

    def test_same_as_numba(self):
        try:
            from numba.typed import List

            from l2_agent.testing import pathfinder_numba as nb
        except ImportError:
            self.skipTest("numba is not installed")
        layers, heights, nswes, grid, gx0, gy0, zones, nodes = self.world
        lists = (List(layers), List(heights), List(nswes))
        nb_views = ((*lists, grid, gx0, gy0), (zones, nodes), lambda d: d)
        c_res, nb_res = run(c_impl, c_views(self.world), self.cases), run(nb, nb_views, self.cases)
        for i, (a, b) in enumerate(zip(c_res, nb_res)):
            self.assertEqual(a, b, f"case {i}: {self.cases[i][:8]}")

    def test_sanitizers(self):
        cc = os.environ.get("CC", "cc")
        libs = {}
        for name in ("libasan.so", "libubsan.so"):
            found = subprocess.run([cc, f"-print-file-name={name}"], capture_output=True, text=True).stdout.strip()
            if not os.path.isabs(found):
                self.skipTest(f"{cc} has no {name}")
            libs[name] = found
        with tempfile.TemporaryDirectory() as tmp:
            so = Path(tmp) / "astar-asan.so"
            subprocess.run([cc, "-O1", "-g", "-fno-omit-frame-pointer", "-fsanitize=address,undefined",
                            "-fno-sanitize-recover=undefined", "-ffp-contract=off", "-std=c11", "-fPIC", "-shared",
                            "-o", str(so), str(c_impl.SOURCE), "-lm"], check=True)
            env = {**os.environ, "L2_ASTAR_SO": str(so), "LD_PRELOAD": " ".join(libs.values()),
                   "ASAN_OPTIONS": "detect_leaks=0:abort_on_error=1:verify_asan_link_order=0",
                   "UBSAN_OPTIONS": "print_stacktrace=1:halt_on_error=1", "PYTHONMALLOC": "malloc"}
            proc = subprocess.run([sys.executable, "-m", "tests.test_astar", "sanitized"], cwd=ROOT, env=env,
                                  capture_output=True, text=True, timeout=900)
        report = proc.stderr[-4000:]
        self.assertEqual(proc.returncode, 0, report)
        self.assertNotIn("AddressSanitizer", proc.stderr, report)
        self.assertNotIn("runtime error", proc.stderr, report)
        self.assertIn("sanitized ok", proc.stdout)


def taste_of(world_, seed: int = 0) -> c_impl.Taste:
    """A walker's taste for the made-up world: a road along the middle of region (0, 1), nothing known of (1, 1)."""
    maps, coarse = [], []
    for k, h in enumerate(world_[1]):
        fine = np.full((1024, 1024, 2), 255, np.uint8)
        fine[..., 1] = 0
        fine[500:506, :, 0] = 0
        rough = np.zeros((256, 256, 5), "<i2")
        rough[..., 0] = 255
        rough[125:127, :, 0] = 0
        rough[..., 3] = h[4::8, 4::8, 0].T
        rough[..., 4] = rough[..., 3] + (k == 0) * np.where(np.arange(256) < 128, 0, 900)
        maps.append(None if k == 2 else fine)
        coarse.append(None if k == 2 else rough)
    return c_impl.taste(maps, coarse, 0.8, 2.0, 3.0, 0.5, 1.15, seed)


def _sanitized() -> None:
    """The child of test_sanitizers: every call with the library built with the sanitizers."""
    res = run(c_impl, c_views(world()), cases())
    regs, water, _ = c_views(world())
    for case in cases():
        order(regs, water, case)
        c_impl.spread(regs, water, *case[:3], 60, MAX_CLIMB, MAX_DROP)
    taste = taste_of(world())
    for sx, sy, sz, gx, gy, gz, margin, bits, danger in cases():
        d = c_impl.danger(np.asarray(danger, np.float64))
        box = (min(sx, gx) - margin, min(sy, gy) - margin, max(sx, gx) + margin + 1, max(sy, gy) + margin + 1)
        way, status = c_impl.search(regs, water, d, sx, sy, sz, gx, gy, gz, box, GOAL_CELLS, MAX_CLIMB, MAX_DROP, bits, taste)
        if status == 1:
            c_impl.turns(regs, water, d, way, MAX_CLIMB, MAX_DROP, LONGEST, taste)
    # odd inputs: an empty way, one cell, a way through the missing region
    for way in (np.zeros((0, 3), np.int32), np.array([[2100, 10, 0]], np.int32),
                np.array([[2047, 2047, 0], [2048, 2048, 0], [1, 1, 0]], np.int32)):
        c_impl.turns(regs, water, c_impl.NO_DANGER, way, MAX_CLIMB, MAX_DROP, LONGEST)
    print("sanitized ok", sum(r[0] == 1 for r in res))


if __name__ == "__main__":
    if sys.argv[1:] == ["sanitized"]:
        _sanitized()
    else:
        unittest.main()

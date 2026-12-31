"""The no-way cache and the search statistics of ``GeoMap`` (one map shared by the threads of a process)."""

import threading
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from l2_agent import geomap, pathfinder
from l2_agent.knowledge import Point


def bare(result):
    """A map whose search answers ``result`` at once (no geodata needed)."""
    g = geomap.GeoMap.__new__(geomap.GeoMap)
    g._no_way, g._lock, g._stats = {}, threading.RLock(), {}
    g.covers = lambda x, y: True
    g.calls = 0

    def search(*a, **_):
        g.calls += 1
        return result

    g._search = search
    return g


class NoWayCacheTest(unittest.TestCase):
    """A failed search is remembered for a while; a found way is not."""

    def test_a_quick_failure_is_not_searched_again_from_near_by(self):
        g = bare(None)
        a, b = Point(1030, 1030, 0), Point(3000, 1000, 0)
        self.assertIsNone(g.find_path(a, b))
        self.assertIsNone(g.find_path(Point(1100, 1050, 0), b))
        self.assertEqual(g.calls, 1)
        g.find_path(Point(1030 + 16 * geomap.QUICK_NO_WAY_CELLS, 1030, 0), b)
        self.assertEqual(g.calls, 2, "from another square it may well go")

    def test_a_goal_near_a_failed_one_is_not_searched(self):
        g = bare(None)
        a = Point(1030, 1030, 0)
        g.find_path(a, Point(3080, 1030, 0))
        g.find_path(a, Point(3200, 1100, 0))  # the same 256-unit square: a follower's next goal along the fence
        self.assertEqual(g.calls, 1)
        g.find_path(a, Point(3080 + 16 * geomap.QUICK_NO_WAY_CELLS, 1030, 0))
        self.assertEqual(g.calls, 2)

    def test_after_a_fight_on_a_long_way_only_the_way_back_to_it_is_searched(self):
        a, b, c = Point(0, 0, 0), Point(20000, 0, 0), Point(20000, 20000, 0)
        g = bare(None)
        g._long_way = (g.cell(c.x, c.y), [a, b, c], False)
        searched = []
        g._search = lambda start, goal, *x, **_: searched.append(goal) or [start, goal]
        beside = Point(9000, 300, 0)
        self.assertEqual(g.find_path(beside, c), [beside, b, c])
        g.find_path(Point(9000, 9000, 0), c)  # far off it
        g.find_path(beside, b)  # another goal
        self.assertEqual(searched, [b, c, b])
        g.find_path(beside, c, [(0, 0, 0, 300)])  # that way did not look at the monsters
        self.assertEqual(searched, [b, c, b, c])

    def test_a_found_way_is_not_cached(self):
        g = bare([Point(1, 1, 0)])
        for _ in range(3):
            g.find_path(Point(1000, 1000, 0), Point(3000, 1000, 0))
        self.assertEqual(g.calls, 3)

    def test_statistics_by_thread(self):
        g = bare(None)
        g.find_path(Point(1000, 1000, 0), Point(3000, 1000, 0))
        t = threading.Thread(target=g.find_path, args=(Point(9000, 9000, 0), Point(3000, 1000, 0)), name="worker")
        t.start()
        t.join()
        stats = g.stats()
        self.assertEqual(stats["MainThread"][:1] + stats["MainThread"][2:3], [1, 1])
        self.assertEqual(stats["worker"][0], 1)


class ThreatsTest(unittest.TestCase):
    """The way round the aggressive monsters where there is one, and through them where there is none."""

    def ways(self, statuses: dict[bool, int]) -> tuple[list[Point] | None, list[bool]]:
        """The answer when a search with / without threats ends with ``statuses``, and which ones were asked."""
        g = geomap.GeoMap.__new__(geomap.GeoMap)
        g._compiled = lambda *box: (None, None)
        asked = []

        def search(regs, water, threats, *a):
            asked.append(threats.count > 0)
            return np.array([[5, 5, 0]]), statuses[threats.count > 0]

        with mock.patch.object(pathfinder, "search", search):
            way = g._search(Point(0, 0, 0), Point(80, 80, 0), g.cell(0, 0), g.cell(80, 80), [(40, 40, 0, 300)])
        return way, asked

    def test_a_full_table_is_not_no_way(self):
        """2026-12-27: 94 monsters round the way into the Giants' Cave, and it was said to have none."""
        way, asked = self.ways({True: -1, False: 1})
        self.assertEqual(len(way), 1)
        self.assertEqual(asked[-1], False)

    def test_no_way_is_searched_once(self):
        way, asked = self.ways({True: 0, False: 1})
        self.assertIsNone(way)
        self.assertNotIn(False, asked)

    def test_a_margin_without_a_way_is_searched_once(self):
        g = geomap.GeoMap.__new__(geomap.GeoMap)
        g._compiled = lambda *box: (None, None)
        g._taste = lambda box, trip: trip
        boxes = []

        def search(regs, water, threats, *a):
            boxes.append(a[6][2])  # the narrow box holds no way; the wide one is too much for the search without a taste
            near = a[6][2] == 5 + geomap.MARGINS[0] + 1
            return np.array([[5, 5, 0]]), 0 if near else 1 if len(a) > 11 or not threats.count else -1

        shut, trip = set(), SimpleNamespace()
        with mock.patch.object(pathfinder, "search", search):
            args = Point(0, 0, 0), Point(80, 80, 0), g.cell(0, 0), g.cell(80, 80), [(40, 40, 0, 300)]
            self.assertTrue(g._search(*args, trip, shut))
            self.assertEqual((shut, len(boxes)), ({geomap.MARGINS[0]}, 2))
            self.assertTrue(g._search(*args, None, shut))
        self.assertEqual(boxes.count(boxes[0]), 1)



if __name__ == "__main__":
    unittest.main()

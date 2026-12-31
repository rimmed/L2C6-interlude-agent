"""Ways to a player's taste: along the road, round the monsters, on a lane of its own, on a made-up flat region."""

import os
import random
import tempfile
import threading
import unittest
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from l2_agent.config import CharacterConfig
from l2_agent.geomap import GeoMap, way_length
from l2_agent.groundmap import TABLE, GroundMap
from l2_agent.knowledge import Point
from l2_agent.lane import SWAY, WIDTH, LaneShaper
from l2_agent.navigation import Navigator
from l2_agent.persona import Persona
from l2_agent.travel import SAME_TRIP_S, Traveller
from l2_agent.waytaste import Trip, WayTaste

#: a road from west to east at y = 6400, a field of monsters south of it
ROAD_Y = 6400


def flat(tmp: Path, wall: bool = False, level: int = 0) -> GeoMap:
    """
    A map of the one flat region 20_18, with its ground; ``wall``: closed cells right beside the road's south;
    ``level``: the height of the painted ground, the geodata is at 0.
    """
    road = np.zeros((1024, 1024), bool)
    road[ROAD_Y // 32 - 2:ROAD_Y // 32 + 3] = True
    wild = np.zeros((256, 256), np.uint8)
    wild[70:100, 60:120] = 255  # x 7680-15360, y 8960-12800
    table = tmp / "ground.npz"
    np.savez_compressed(table, **{"20_18_road": np.packbits(road, axis=1), "20_18_wild": wild,
                                  "20_18_level": np.full((128, 128), level, np.int16)})
    nswe = np.full((2048, 2048, 1), 15, np.uint8)
    if wall:
        nswe[:, ROAD_Y // 16 + 2:ROAD_Y // 16 + 12] = 0
    g = GeoMap.__new__(GeoMap)
    g.index, g.water, g.cache_dir = {(20, 18): (0, 0)}, [], tmp
    g._regions, g._views, g._coarse, g._no_way, g._stats, g._wet = OrderedDict(), OrderedDict(), {}, {}, {}, {}
    g._lock = threading.RLock()
    g._mapped = lambda *a: (np.ones((2048, 2048), np.uint8), np.zeros((2048, 2048, 1), "<i2"), nswe)
    g.ground = GroundMap(table, tmp)
    return g


def trip(seed: int = 1, **taste) -> Trip:
    return Trip(WayTaste(**taste), seed)


class WayTest(unittest.TestCase):
    """``GeoMap.find_path`` with a trip."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.geomap = flat(Path(cls._tmp.name))

    def off_road(self, start: Point, route: list[Point]) -> float:
        """The share of the way off the road."""
        spots = [(a.x + (b.x - a.x) * k / 50, a.y + (b.y - a.y) * k / 50, a.distance(b.x, b.y))
                 for a, b in zip([start, *route], route) for k in range(50)]
        return sum(d * self.geomap.ground.price(x, y)[0] for x, y, d in spots) / sum(d for *_, d in spots)

    def test_it_takes_the_road_beside_it(self):
        a, b = Point(3000, 7200, 0), Point(20000, 7200, 0)
        plain, liked = self.geomap.find_path(a, b), self.geomap.find_path(a, b, (), trip())
        self.assertGreater(self.off_road(a, plain), 0.95)
        self.assertLess(self.off_road(a, liked), 0.35)
        self.assertLess(way_length(a, liked), 1.2 * way_length(a, plain))
        self.assertEqual(self.geomap.cell(liked[-1].x, liked[-1].y), self.geomap.cell(b.x, b.y))

    def test_it_goes_round_the_monsters(self):
        a, b = Point(6500, 10000, 0), Point(16500, 10000, 0)
        among = max(self.geomap.ground.price(p.x, p.y)[1] for p in self.geomap.find_path(a, b, (), trip()))
        self.assertEqual(among, 0)

    def test_the_same_trip_is_the_same_way_and_another_is_not(self):
        a, b = Point(3000, 20000, 0), Point(25000, 28000, 0)
        ways = [self.geomap.find_path(a, b, (), trip(seed)) for seed in (1, 1, 2, 3)]
        self.assertEqual(ways[0], ways[1])
        self.assertNotEqual(ways[0], ways[2])
        self.assertNotEqual(ways[2], ways[3])

    def test_in_a_village_far_above_the_ground_the_road_below_does_not_count(self):
        """2026-12-29: the Elven and the Dark Elf Village; their walks were none to a taste, all on one line."""
        with tempfile.TemporaryDirectory() as tmp:
            high = flat(Path(tmp), level=-1000)
            self.assertFalse(high.ground.outside(3000, 7200, 0))
            a, b = Point(3000, 7200, 0), Point(9000, 7200, 0)
            ways = [high.find_path(a, b, (), trip(seed)) for seed in (1, 2)]
        for way in ways:
            self.assertGreater(self.off_road(a, way), 0.8)
        self.assertNotEqual(*ways)

    def test_a_way_much_too_long_is_not_walked(self):
        a, b = Point(3000, 9500, 0), Point(6000, 9500, 0)
        liked = self.geomap.find_path(a, b, (), trip(field=30.0))
        self.assertLess(way_length(a, liked), 1.36 * a.distance(b.x, b.y))


class LaneTest(unittest.TestCase):
    """The turns move to the walker's side."""

    START, ROUTE = Point(3000, ROAD_Y, 0), [Point(5000, ROAD_Y, 0), Point(7000, ROAD_Y, 0), Point(9000, ROAD_Y, 0)]

    def shaped(self, lane: float, wall: bool = False) -> list[Point]:
        with tempfile.TemporaryDirectory() as tmp:
            return LaneShaper(flat(Path(tmp), wall)).shape(self.START, self.ROUTE, trip(lane=lane))

    def test_right_and_left(self):
        right, left = self.shaped(3.0), self.shaped(-3.0)  # eastwards the south is on the right
        for a, b in zip(right[:-1], left[:-1]):
            self.assertGreater(a.y - ROAD_Y, WIDTH - SWAY - 2)
            self.assertLess(b.y - ROAD_Y, -WIDTH + SWAY + 2)
        self.assertEqual((right[-1], left[-1]), (self.ROUTE[-1],) * 2, "the end stays")

    def test_not_into_a_wall(self):
        self.assertTrue(all(p.y < ROAD_Y + 32 for p in self.shaped(1.0, wall=True)))

    def test_no_closer_to_the_monsters_the_way_goes_round(self):
        start, route = Point(3000, 20000, 0), [Point(3500, 20000, 0), Point(4000, 20000, 0)]
        beside = [(3500, 20400, 0, 380)]  # its sight ends just beside the way, on the right
        with tempfile.TemporaryDirectory() as tmp:
            shaper = LaneShaper(flat(Path(tmp)))
            free, wary = (shaper.shape(start, route, trip(lane=1.0), d) for d in ((), beside))
            left = shaper.shape(start, route, trip(lane=-1.0), beside)
        self.assertGreater(free[0].y, 20100)
        self.assertLess(wary[0].y, 20040)
        self.assertLess(left[0].y, 19900)

    def test_a_short_leg_stays(self):
        with tempfile.TemporaryDirectory() as tmp:
            route = [Point(3150, ROAD_Y, 0), Point(3650, ROAD_Y, 0)]
            self.assertEqual(LaneShaper(flat(Path(tmp))).shape(self.START, route, trip(lane=1.0)), route)


    def test_in_the_field_two_players_keep_apart(self):
        """2026-12-29: three dark elves ran in one file, step in step, over open ground."""
        start, route = Point(3000, 20000, 0), [Point(5000, 20000, 0)]
        with tempfile.TemporaryDirectory() as tmp:
            shaper = LaneShaper(flat(Path(tmp)))
            one, two = (shaper.shape(start, route, trip(seed, lane=lane)) for seed, lane in ((1, 0.7), (2, -0.4)))
        self.assertEqual((len(one), one[-1], two[-1]), (4, route[0], route[0]))
        self.assertGreater(abs(one[0].y - two[0].y), 60)


class TasteTest(unittest.TestCase):
    """The player's own liking."""

    def test_the_careful_keep_to_the_road(self):
        middle = {t: 0.5 for t in ("extraversion", "agreeableness", "stability", "openness", "honesty")}
        careful = WayTaste.of(Persona({**middle, "conscientiousness": 0.9, "risk": 0.1}, {}), "a")
        rash = WayTaste.of(Persona({**middle, "conscientiousness": 0.1, "risk": 0.9}, {}), "a")
        self.assertGreater(careful.field, rash.field)
        self.assertGreater(careful.wild, rash.wild)
        self.assertGreater(careful.slope, rash.slope)

    def test_it_stays_the_player_s(self):
        one = Persona.draw("a")
        self.assertEqual(WayTaste.of(one, "a"), WayTaste.of(one, "a"))
        self.assertNotEqual(WayTaste.of(one, "a").lane, WayTaste.of(one, "b").lane)


class SwitchTest(unittest.TestCase):
    """The ways to a taste are the usual ones (user, 2026-12-31)."""

    def test_on_unless_turned_off(self):
        for value, on in ((None, True), ("1", True), ("0", False)):
            with mock.patch.dict(os.environ, {} if value is None else {"L2_ROADS": value}):
                if value is None:
                    os.environ.pop("L2_ROADS", None)
                self.assertEqual(CharacterConfig().roads, on)


class JourneyTest(unittest.TestCase):
    """Which walks are to a taste, and which belong to one journey."""

    def traveller(self) -> Traveller:
        s = SimpleNamespace(position=(0, 0, 0), world=SimpleNamespace(dead=False, teleports=0))
        s.distance = lambda x, y: Point(*s.position).distance(x, y)
        nav = SimpleNamespace(trips=[], trip=None, interrupted=False, geomap=None)
        nav.move_to = lambda *a: nav.trips.append(nav.trip) or True
        t = Traveller(s, nav, None, None)
        t.rng = random.Random(1)
        return t

    def test_only_long_walks_and_only_with_a_taste(self):
        t = self.traveller()
        walk = Traveller.walk.__wrapped__
        walk(t, Point(5000, 0, 0))
        t.taste = WayTaste()
        walk(t, Point(700, 0, 0))
        walk(t, Point(5000, 0, 0))
        self.assertEqual([x is None for x in t.nav.trips], [True, True, False])
        self.assertIsNone(t.nav.trip, "nothing else is walked to a taste")

    def test_a_walk_taken_up_again_is_the_same_journey(self):
        t = self.traveller()
        t.taste = WayTaste()
        first = t._journey(Point(5000, 0, 0))
        self.assertIs(t._journey(Point(5100, 0, 0)), first)
        t._trip = (*t._trip[:2], t._trip[2] - SAME_TRIP_S - 1)
        self.assertNotEqual(t._journey(Point(5000, 0, 0)), first)
        self.assertNotEqual(t._journey(Point(0, 9000, 0)), first)

    def test_the_navigator_asks_for_a_trip_only_when_it_has_one(self):
        nav = Navigator.__new__(Navigator)
        asked = []
        nav.geomap = SimpleNamespace(find_path=lambda *a: asked.append(len(a)) or None)
        nav.session = SimpleNamespace(char=SimpleNamespace(level=10))
        nav.wary, nav.trip = 5, None
        nav._lanes = None
        nav.way(Point(0, 0, 0), Point(500, 0, 0))
        nav.trip = trip()
        self.assertIsNone(nav.way(Point(0, 0, 0), Point(500, 0, 0)))
        self.assertEqual(asked, [3, 4])


class TableTest(unittest.TestCase):
    """The table in the repository."""

    def test_the_road_to_gludio(self):
        with tempfile.TemporaryDirectory() as tmp:
            ground = GroundMap(TABLE, Path(tmp))
            self.assertGreater(len(ground.regions), 90)
            roads, wild = np.moveaxis(ground.maps([(19, 21)])[0], 2, 0)
            self.assertTrue(0.005 < (roads == 0).mean() < 0.05)
            self.assertLess(wild[roads == 0].mean(), wild.mean() / 2, "hardly a monster on the road")
            self.assertEqual(ground.maps([(10, 10)]), [None])


if __name__ == "__main__":
    unittest.main()

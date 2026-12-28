"""
``l2_agent.localmap`` and ``l2_agent.approach``: the ways around a character and how it comes within reach of a target.

``PLACES`` are the stops of the party game of 2026-12-23 in the Catacomb of the Branded (``geo.replay``): checked on the
real geodata, skipped where it is not built.

Run from ``l2_agent/``: ``python -m unittest tests.test_approach``.
"""

import time
import unittest
from types import SimpleNamespace

from l2_agent.approach import CAST_RANGE, CLOSE, Approach, Step
from l2_agent.geomap import GeoMap
from l2_agent.knowledge import DATA_DIR, Point
from l2_agent.localmap import LocalMap
from l2_client import packets

Z = -4976
ME, MOB = 1, 10
#: where the character stood, where its target was, whether the straight way is clear for an attack order
PLACES = [
    ((46988, 172634), (47023, 172387), False),
    ((48633, 171529), (48369, 171552), False),
    ((47720, 171256), (47477, 171104), False),
    ((47692, 171268), (47493, 171118), False),
    ((47800, 172024), (47699, 171868), False),
    ((48608, 171624), (48690, 171785), False),
    ((46616, 176648), (46822, 176707), False),
    ((46619, 176636), (46870, 176862), False),
    ((46533, 176594), (46280, 177016), False),
    ((46509, 176307), (46290, 176318), False),
    ((46973, 171068), (48079, 171785), True),
    ((47020, 171686), (47669, 171720), True),
    ((46869, 176834), (46949, 176819), True),
    ((47297, 176671), (47467, 176726), True),
    ((46648, 177192), (46817, 176950), True),
    ((46701, 178191), (46895, 178218), True),
]


@unittest.skipUnless((DATA_DIR / "l2jc6_geodata.parquet").exists(), "no geodata table")
class PlacesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.geomap = GeoMap()

    def test_every_place_has_a_way_and_a_clear_end(self):
        for a, b, clear in PLACES:
            with self.subTest(at=a, target=b):
                here, spot = Point(*a, Z), Point(*b, Z)
                ways = LocalMap(SimpleNamespace(position=(here.x, here.y, here.z)), self.geomap)
                self.assertEqual(ways.clear(here, spot, 40.0), clear)
                length, route = ways.length_to(spot), ways.route(spot)
                self.assertGreaterEqual(length, here.distance(spot.x, spot.y) - 60)
                self.assertLess(length, 2 * here.distance(spot.x, spot.y) + 300)
                self.assertLess(route[-1].distance(spot.x, spot.y), 60)
                # walking the turns the line clears at the latest at the last one
                self.assertTrue(any(ways.clear(p, spot, 40.0) or p.distance(spot.x, spot.y) <= 60 for p in route))

    def test_the_rim_of_a_crater_is_a_step_without_return(self):
        """2026-12-27: an herb lay one cell below the rim of the Ivory Tower's crater; back it was 25,000 on foot."""
        rim, herb = Point(88696, 23560, -3632), Point(88690, 23538, -3664)
        self.assertFalse(self.geomap.comes_back(herb, rim))
        self.assertTrue(self.geomap.comes_back(rim, herb), "down is open")
        self.assertTrue(self.geomap.comes_back(Point(88758, 23926, -3592), rim))
        self.assertTrue(self.geomap.comes_back(herb, Point(88760, 23520, -3680)), "in the hole already")
        for a, b, _ in PLACES:
            self.assertTrue(self.geomap.comes_back(Point(*b, Z), Point(*a, Z)), (a, b))

    def test_a_monster_above_the_ground_is_in_a_clear_line(self):
        """
        2026-12-27 19:17: a Formor stood 80 above the ground where it had come up. "No clear line", at no distance at
        all: a summoner beat it with its weapon for half a minute, for spells it went on looking for a way.
        """
        mob = Point(92174, 22822, -3368)
        self.assertEqual(self.geomap.grounded(mob).z, -3448)
        for at in ((92432, 22690, -3344), (92271, 22782, -3416), (92212, 22816, -3424), (92174, 22822, -3448)):
            with self.subTest(at=at):
                ways = LocalMap(SimpleNamespace(position=at), self.geomap)
                self.assertTrue(ways.clear(Point(*at), mob, CAST_RANGE))
                self.assertTrue(ways.clear(Point(*at), mob, 40.0))
                self.assertTrue(ways.seen(Point(*at), mob))
                self.assertIsNotNone(ways.length_to(mob))
        self.assertEqual(self.geomap.grounded(Point(92174, 22822, -3000)).z, -3000, "too far: another floor")

    def test_the_length_agrees_with_the_path_search(self):
        for a, b, _ in PLACES:
            here, spot = Point(*a, Z), Point(*b, Z)
            ways = LocalMap(SimpleNamespace(position=(here.x, here.y, here.z)), self.geomap)
            found = LocalMap.way_of(here, self.geomap.find_path(here, spot))
            self.assertAlmostEqual(ways.length_to(spot), found, delta=40 + 0.1 * found)

    def test_one_spread_serves_until_the_character_has_moved_on(self):
        s = SimpleNamespace(position=(*PLACES[0][0], Z))
        ways = LocalMap(s, self.geomap)
        for _, b, _ in PLACES[:6]:
            ways.length_to(Point(*b, Z))
        self.assertEqual(ways.spreads, 1)
        s.position = (*PLACES[1][0], Z)
        ways.refresh(time.time())
        self.assertEqual(ways.spreads, 2)
        self.assertIsNone(ways.length_to(Point(PLACES[1][0][0] + 5000, PLACES[1][0][1], Z)), "off the map")


class FakeMap:
    """An open floor with a pillar: from ``free`` places the line is clear."""

    def __init__(self, route, free=()):
        self.way, self.free = route, set(free)

    def refresh(self, now):
        pass

    def within(self, spot):
        return True

    def route(self, spot):
        return self.way

    def length_to(self, spot):
        return LocalMap.way_of(Point(0, 0, 0), self.way) if self.way else None

    def clear(self, a, b, reach):
        return (a.x, a.y) in self.free

    def seen(self, a, b):
        return True


def make(route=None, free=(), mob_at=(500, 0), class_id=4, weapon="SWORD"):
    s = SimpleNamespace(position=(0, 0, 0), sent=[], motion=None, notes=[],
                        char=SimpleNamespace(object_id=ME, class_id=class_id),
                        encoder=SimpleNamespace(_equipment=(weapon, "HEAVY", False)))
    s.world = SimpleNamespace(target_id=MOB, sitting=False, cast_until=0.0, last_hit_at=0.0, target_alive=lambda: True)
    s.tracker = SimpleNamespace(position=lambda oid, now: (*mob_at, 0), tracks={})
    s.journal = SimpleNamespace(write=s.notes.append)
    s.send = s.sent.append
    s.distance = lambda x, y: ((s.position[0] - x) ** 2 + (s.position[1] - y) ** 2) ** 0.5
    walks = []

    def move_to(target, arrive, timeout, interrupt, route):
        for p in route:
            s.position = (p.x, p.y, p.z)
            walks.append((p.x, p.y))
            if interrupt() or s.distance(target.x, target.y) <= arrive:
                return

    approach = Approach(s, SimpleNamespace(geomap=None, move_to=move_to))
    approach.map = FakeMap(route, free)
    return s, approach, walks


ROUND = [Point(200, 200, 0), Point(400, 200, 0), Point(500, 0, 0)]


class ApproachTest(unittest.TestCase):
    def test_a_clear_line_is_an_attack_order(self):
        s, approach, walks = make(ROUND, free={(0, 0)})
        self.assertIs(approach.step(MOB, time.time()), Step.HIT)
        self.assertEqual((walks, s.sent), ([], []))

    def test_round_the_corner_until_the_line_is_clear(self):
        s, approach, walks = make(ROUND, free={(400, 200)})
        self.assertIs(approach.step(MOB, time.time()), Step.WALKED)
        self.assertEqual(walks, [(200, 200), (400, 200)])
        self.assertEqual(s.sent, [packets.build_attack_request(MOB, 400, 200, 0)])
        self.assertEqual(s.notes[0]["why"], "no clear line")

    def test_a_way_past_the_longest_is_measured_but_not_walked(self):
        s, approach, _ = make(ROUND)
        spot = Point(3500, 0, 0)
        approach.map.within = lambda p: False
        approach.map.refresh = lambda now: None
        approach.spot = lambda target: spot
        approach.nav.geomap = SimpleNamespace(find_path=lambda here, to: [Point(1750, 1200, 0), spot])
        self.assertIsNone(approach.route(Point(0, 0, 0), spot))
        self.assertIsNone(approach.way_length(MOB, time.time()))
        self.assertAlmostEqual(approach.way_length(MOB, time.time(), float("inf")), 4244, delta=2)

    def test_no_way_or_one_that_ends_elsewhere(self):
        for route in (None, [Point(300, int(CLOSE) + 100, 0)]):
            _, approach, walks = make(route)
            now = time.time()
            self.assertIs(approach.step(MOB, now), Step.NO_WAY)
            self.assertGreater(approach.failed[MOB], now)
            self.assertEqual(walks, [])

    def test_a_target_that_comes_is_waited_for(self):
        s, approach, walks = make(ROUND)
        s.tracker.tracks[MOB] = SimpleNamespace(follows=ME, moving=lambda now: True)
        self.assertIs(approach.step(MOB, time.time()), Step.HIT)
        self.assertEqual(walks, [])

    def test_standing_before_the_target_it_walks_all_the_way(self):
        s, approach, walks = make(ROUND, free={(0, 0), (200, 200), (400, 200), (500, 0)})
        now = time.time()
        self.assertIs(approach.step(MOB, now), Step.HIT)
        self.assertIs(approach.step(MOB, now + 1.0), Step.HIT, "not too early")
        self.assertIs(approach.step(MOB, now + 2.0), Step.WALKED)
        self.assertEqual(walks[-1], (500, 0))
        self.assertEqual(s.notes[0]["why"], "stalled")
        s.position = (0, 0, 0)
        self.assertIs(approach.step(MOB, now + 2.5), Step.HIT, "not again at once")

    def test_a_blow_a_cast_or_a_walk_is_no_stall(self):
        now = time.time()
        for change in ({"last_hit_at": now + 1.5}, {"cast_until": now + 3.0}, {}):
            s, approach, _ = make(ROUND, free={(0, 0)})
            approach.step(MOB, now)
            vars(s.world).update(change)
            if not change:
                s.motion = SimpleNamespace(arrived=lambda at: False)
            self.assertIs(approach.step(MOB, now + 2.0), Step.HIT)

    def test_bows_and_spells_from_their_range(self):
        self.assertEqual(make()[1].reach, 40.0)
        self.assertEqual(make(weapon="BOW")[1].reach, 500.0)
        mystic = make(class_id=12)[1]
        self.assertEqual((mystic.reach, mystic.melee), (500.0, False))
        s, approach, _ = make(ROUND, free={(0, 0)}, class_id=12)
        now = time.time()
        approach.step(MOB, now)
        self.assertIs(approach.step(MOB, now + 5.0), Step.HIT, "a sorcerer stands where it is")

    def test_something_that_matters_more_ends_the_walk(self):
        s, approach, walks = make(ROUND)
        approach.interrupt = lambda: True
        self.assertIs(approach.step(MOB, time.time()), Step.WALKED)
        self.assertEqual(walks, [(200, 200)])
        self.assertEqual(s.sent, [])

    def test_steps_that_lead_nowhere_end_in_no_way(self):
        """A walk ended before its first step was tried again a hundred times a second, up to 24 s before one target."""
        s, approach, _ = make(ROUND)
        approach.nav.move_to = lambda *a, **kw: None
        now = time.time()
        steps = [approach.step(MOB, time.time()) for _ in range(3)]
        self.assertEqual(steps, [Step.WALKED, Step.WALKED, Step.NO_WAY])
        self.assertGreater(approach.failed[MOB], now)
        self.assertIs(approach.step(MOB, time.time()), Step.WALKED, "counted anew")

    def test_a_walk_that_gets_on_is_never_one(self):
        s, approach, _ = make([Point(3000, 0, 0)], mob_at=(3000, 0))
        way = iter(range(100, 2000, 100))

        def move_to(*_, **__):
            s.position = (next(way), 0, 0)
        approach.nav.move_to = move_to
        self.assertEqual({approach.step(MOB + n % 2, time.time()) for n in range(10)}, {Step.WALKED})

    def test_nearer_still_when_it_is_near_without_a_line(self):
        for mob_at, class_id, arrive in (((100, 0), 12, 50.0), ((50, 0), 4, 25.0), ((500, 0), 4, 60.0), ((500, 0), 12, CLOSE)):
            s, approach, _ = make([Point(*mob_at, 0)], mob_at=mob_at, class_id=class_id)
            approach.map.seen = lambda a, b: False
            asked = []
            approach.nav.move_to = lambda *a, **kw: asked.append(kw["arrive"])
            approach.step(MOB, time.time())
            self.assertEqual(asked, [arrive])


if __name__ == "__main__":
    unittest.main()

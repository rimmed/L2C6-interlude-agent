"""The traveller picks the spawn of an NPC it can get to, not the one nearest as the crow flies."""

import math
import random
import unittest
from types import SimpleNamespace
from unittest import mock

from l2_agent.agent import GEODATA
from l2_agent.geomap import GeoMap
from l2_agent.hunting import Hunter
from l2_agent.knowledge import Point
from l2_agent.market.places import MARKETS
from l2_agent.navigation import Navigator
from l2_agent.travel import Hop, Traveller
from l2_client import packets

HERE = Point(12504, 16367, -4584)  # the Dark Elf Village
BEHIND_MOUNTAINS = Point(42924, -41424, -2188)  # 65 000 away: too far to walk, the gatekeepers ask 36 000
OVER_A_GATEKEEPER = Point(-12345, 121695, -2984)  # 108 000 away, one teleport for 10 000
TOWN = Point(-12672, 122776, -3116)


class FakeKnowledge:
    """Two spawns of the NPC."""

    def spawn_points(self, npc_id, area=None):
        return [BEHIND_MOUNTAINS, OVER_A_GATEKEEPER]


def traveller(adena: int, level: int = 41) -> Traveller:
    s = SimpleNamespace(knowledge=FakeKnowledge(), position=(HERE.x, HERE.y, HERE.z), adena=adena,
                        char=SimpleNamespace(level=level))
    s.distance = lambda x, y: HERE.distance(x, y)
    t = Traveller.__new__(Traveller)
    t.session, t.scope = s, None
    t._network = lambda: [(30134, Point(9670, 15537, -4568), [Hop(30134, "The Town of Gludio", 10000, TOWN)])]
    return t


class EasiestSpawnTest(unittest.TestCase):
    """Traveller._easiest_spawn."""

    def test_the_spawn_one_teleport_away(self):
        self.assertEqual(traveller(15000)._easiest_spawn(1, BEHIND_MOUNTAINS), OVER_A_GATEKEEPER)

    def test_free_below_level_41(self):
        self.assertEqual(traveller(0, level=40)._easiest_spawn(1, BEHIND_MOUNTAINS), OVER_A_GATEKEEPER)

    def test_none_without_the_fee(self):
        self.assertIsNone(traveller(5000)._easiest_spawn(1, BEHIND_MOUNTAINS))


class WhereTest(unittest.TestCase):
    """Traveller.here: the ads name it, and the shops and the monsters are looked for in it."""

    def at(self, spot: Point, class_id: int = 1) -> Traveller:
        t = Traveller.__new__(Traveller)
        t.session = SimpleNamespace(position=(spot.x, spot.y, spot.z), char=SimpleNamespace(class_id=class_id, level=21))
        return t

    def test_every_market_town(self):
        for class_id in (1, 19, 35, 45, 54):  # a human, an elf, a dark elf, an orc, a dwarf
            for town, spot in MARKETS.items():
                self.assertEqual(self.at(spot, class_id).here.name, town)

    def test_no_grounds_around_giran_so_those_of_dion(self):
        t, asked = self.at(MARKETS["Giran"]), []

        def grounds(area, level, **_):
            asked.append(area.name)
            return [] if area.name == "Giran" else [{"name": "Tumran Bugbear", "level": 21, "count": 5,
                                                     "cx": 30000, "cy": 150000, "cz": -3000}]

        t.session.knowledge = SimpleNamespace(hunting_grounds=grounds)
        hunter = Hunter(t.session, t, None, None)
        hunter._way = lambda ground: 0.0
        self.assertEqual(hunter._choose_ground(21, keep=False)["name"], "Tumran Bugbear")
        self.assertEqual(asked, ["Giran", "Dion"])

    def test_level_15_in_giran_and_dion_goes_to_gludio(self):
        """2026-12-26: at 15-17 there is nothing around Dion and Giran, and they stood in town all evening."""
        for town in ("Giran", "Dion"):
            for level in (15, 16, 17):
                t = self.at(MARKETS[town])
                t.session.char.level = level
                t.session.knowledge = SimpleNamespace(hunting_grounds=lambda area, *_, **__: [] if area.name in ("Giran", "Dion") else [
                    {"name": area.name, "level": 15, "count": 5, "cx": -14000, "cy": 123000, "cz": -3000}])
                hunter = Hunter(t.session, t, None, None)
                hunter._way = lambda ground: 0.0
                self.assertEqual(hunter._choose_ground(level, keep=False)["name"], "Gludio")


@unittest.skipUnless(GEODATA.exists(), "no geodata here")
class CounterTest(unittest.TestCase):
    """Behind the counter of Giran's armour shop the ground lets nobody out: 12 of 100 read a Scroll of Escape there."""

    PETA, SQUARE = Point(79711, 150788, -3520), Point(80520, 147976, -3504)

    def test_talks_over_the_counter(self):
        geomap, walks = GeoMap(), []
        route = geomap.find_path(self.SQUARE, self.PETA)
        self.assertIsNone(geomap.find_path(route[-1], self.SQUARE), "the trap")
        t = Traveller.__new__(Traveller)
        t.session = SimpleNamespace(position=(self.SQUARE.x, self.SQUARE.y, self.SQUARE.z))
        t.nav, t.rng = SimpleNamespace(geomap=geomap), random.Random(1)
        t.walk = lambda goal, arrive, timeout: walks.append((goal, arrive))
        t._walk_up_to(SimpleNamespace(x=self.PETA.x, y=self.PETA.y, z=self.PETA.z))
        (goal, arrive), = walks
        self.assertLessEqual(goal.distance(self.PETA.x, self.PETA.y) + arrive, 250)
        self.assertIsNotNone(GeoMap().find_path(goal, self.SQUARE))


class EscapeTest(unittest.TestCase):
    """Traveller.escape: how long it stands there."""

    def escape(self, happens, sitting=False):
        now = [1000.0]
        world = SimpleNamespace(dead=False, teleports=0, cast_until=0.0, sitting=sitting, events=SimpleNamespace(deaths=0))
        self.sent = []
        s = SimpleNamespace(world=world, cast_broken_at=0.0, items_of=lambda _i: [{"object_id": 1}], send=self.sent.append,
                            journal=mock.MagicMock())

        def wait_until(done, seconds):
            until = now[0] + seconds
            while not done() and now[0] < until:
                now[0] += 0.1
                happens(s, now[0] - 1000.0, now[0])

        s.wait_until, s.idle = wait_until, lambda seconds: None
        t = Traveller.__new__(Traveller)
        t.session, t.observer, t.nav = s, None, Navigator(s)
        with mock.patch("l2_agent.travel.time.time", lambda: now[0]):
            return Traveller.escape.__wrapped__(t), now[0] - 1000.0

    @staticmethod
    def cast(s, at, now):
        if 0.3 < at < 0.5:
            s.world.cast_until = now + 20.0

    def test_arrives(self):
        def happens(s, at, now):
            self.cast(s, at, now)
            if at > 20 and not s.world.teleports:
                s.cast_broken_at, s.world.teleports = now, 1

        ok, took = self.escape(happens)
        self.assertTrue(ok)
        self.assertLess(took, 21)

    def test_stands_up_first(self):
        """2026-12-27: the server refuses the scroll of one that sits; it sat on for sixteen minutes."""
        def happens(s, at, now):
            s.world.sitting = s.world.sitting and len(self.sent) < 1
            if len(self.sent) > 1:
                s.world.teleports = 1

        self.assertTrue(self.escape(happens, sitting=True)[0])
        self.assertEqual(self.sent, [packets.build_request_action_use(0), packets.build_use_item(1)])

    def test_broken_by_a_blow(self):
        def happens(s, at, now):
            self.cast(s, at, now)
            if 5 < at < 5.15:
                s.cast_broken_at = now

        ok, took = self.escape(happens)
        self.assertFalse(ok)
        self.assertLess(took, 7)

    def test_never_begins(self):
        ok, took = self.escape(lambda *_: None)
        self.assertFalse(ok)
        self.assertLess(took, 5)


class BlindWalkTest(unittest.TestCase):
    """2026-12-27: over a minute of detours on the way to a spot inside a wall."""

    def test_given_up_soon(self):
        now = [1000.0]
        world = SimpleNamespace(sitting=False, dead=False, teleports=0)
        s = SimpleNamespace(world=world, position=(0, 0, 0), stance_at=0.0, motion=None, send=lambda _p: None, tracker=None,
                            pump=lambda step: now.__setitem__(0, now[0] + step), distance=lambda x, y: math.hypot(x, y),
                            wait_until=lambda *_: None)
        nav = Navigator(s)
        nav.geomap = SimpleNamespace(find_path=lambda *_: None)
        nav._route = lambda _target: None
        asked = []
        with mock.patch("l2_agent.navigation.time.time", lambda: now[0]):
            self.assertFalse(nav.move_to(Point(500, 0, 0), interrupt=lambda: asked.append(1)))
        self.assertLess(now[0] - 1000.0, 20.0)
        self.assertGreater(len(asked), 50, "who walks is asked all the time")


class GoHomeTest(unittest.TestCase):
    """Traveller.go_home: a scroll, else the way on foot, else /unstuck."""

    def go(self, scrolls=0, way=True, escapes=True):
        done = []
        s = SimpleNamespace(position=(0, 0, 0), items_of=lambda _i: [{}] * scrolls, world=SimpleNamespace(dead=False),
                            knowledge=SimpleNamespace(nearest_spawn=lambda *_a: TOWN))
        t = Traveller.__new__(Traveller)
        t.session = s
        t.nearest_type = lambda _kind: 30080
        t.escape = lambda: done.append("scroll") or escapes
        t.plan = lambda _goal: [] if way else None
        t.reach = lambda goal, arrive: done.append("walk") or goal == TOWN
        t._unstuck = lambda: done.append("unstuck") or True
        with mock.patch.object(Traveller, "here", None), \
                mock.patch.object(Traveller, "town", SimpleNamespace(contains=lambda *_a: False)):
            self.assertTrue(t.go_home())
        return done

    def test_ways(self):
        self.assertEqual(self.go(scrolls=1), ["scroll"])
        self.assertEqual(self.go(scrolls=1, escapes=False), ["scroll", "walk"])
        self.assertEqual(self.go(), ["walk"])
        self.assertEqual(self.go(way=False), ["unstuck"], "ptlr401: 67 000 from Gludin")


class StanceTest(unittest.TestCase):
    """The server walks nobody until 2.5 s after the character began to stand up: 142 times "Stuck" right after the login."""

    def navigator(self, sitting: bool, stance_ago: float):
        now, sent = [1000.0], []
        world = SimpleNamespace(sitting=sitting, dead=False, teleports=0)
        s = SimpleNamespace(world=world, position=(0, 0, 0), stance_at=now[0] - stance_ago)

        def send(packet):
            sent.append((now[0], packet))
            if packet == "stand" and now[0] - s.stance_at >= 2.5:
                world.sitting, s.stance_at = False, now[0]

        def wait_until(done, seconds):
            until = now[0] + seconds
            while not done() and now[0] < until:
                now[0] += 0.1

        s.send, s.wait_until = send, wait_until
        nav = Navigator(s)
        with mock.patch("l2_agent.navigation.time.time", lambda: now[0]), \
                mock.patch("l2_agent.navigation.packets.build_request_action_use", lambda *a: "stand"), \
                mock.patch("l2_agent.navigation.packets.build_move_to_location", lambda *a: "move"):
            nav._send_leg(Point(500, 0, 0))
        return sent, s

    def test_just_sat_down(self):
        sent, s = self.navigator(sitting=True, stance_ago=0.5)
        self.assertEqual([p for _, p in sent], ["stand", "move"])
        self.assertFalse(s.world.sitting)
        self.assertGreaterEqual(sent[1][0] - s.stance_at, 2.5)

    def test_standing_goes_at_once(self):
        sent, _ = self.navigator(sitting=False, stance_ago=60.0)
        self.assertEqual(sent, [(1000.0, "move")])


if __name__ == "__main__":
    unittest.main()

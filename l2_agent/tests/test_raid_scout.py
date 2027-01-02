"""
The way to a raid boss and the look of a scout at it.

Run from ``l2_agent/``: ``python -m unittest tests.test_raid_scout``.
"""

import unittest
from types import SimpleNamespace
from unittest import mock

from l2_agent.knowledge import Point
from l2_agent.mind.directives import CommandError, Directive, parse_command
from l2_agent.raid.book import boss
from l2_agent.raid.memory import ALIVE, GONE, RaidMemory
from l2_agent.raid.road import LOOKS, MEETS, NEARER, RaidRoad
from l2_agent.raid.scout import RaidScout
from l2_agent.testing.books import books_for_module

KUTUS = 25001


def setUpModule():
    books_for_module()


class Flat:
    """Ground without a wall; ``None`` for a way when ``shut``."""

    shut = False

    def height_near(self, x, y, z):
        return -3000

    def find_path(self, start, goal):
        return None if self.shut else [goal]


class RoadTest(unittest.TestCase):
    def setUp(self):
        self.kutus, self.ground = boss(KUTUS), Flat()
        at = self.kutus.spot
        self.exit = Point(at.x + 12000, at.y, -3000)
        self.fierce = lambda points, level: [0] * len(points)
        self.road = RaidRoad(self.kutus, self.ground, SimpleNamespace(
            way_to=lambda p, level: {"exit": [self.exit.x, self.exit.y, self.exit.z], "way": 2, "way_pack": 1}, fierce_at=lambda p, lv: self.fierce(p, lv)))

    def far(self, p):
        return self.kutus.spot.distance(p.x, p.y)

    def test_the_party_meets_before_the_boss(self):
        place = self.road.place(25)
        self.assertAlmostEqual(self.far(Point(place["x"], place["y"], 0)), MEETS, delta=60)
        self.assertEqual((place["place"], place["z"], place["way"]), ("Greyclaw Kutus", -3000, 2))
        self.ground.shut = True
        self.road._route = None
        self.assertIsNone(self.road.place(25), "no feet get there")

    def test_a_boss_beside_the_gatekeeper(self):
        self.exit = Point(self.kutus.spot.x + 500, self.kutus.spot.y, -3000)
        self.assertEqual(self.road.place(25)["x"], self.exit.x)

    def test_the_lookout_is_the_quietest_spot(self):
        self.assertAlmostEqual(self.far(self.road.lookout(self.exit)), LOOKS[0], delta=60)
        quiet = Point(self.kutus.spot.x - 1000, self.kutus.spot.y, 0)
        self.fierce = lambda points, level: [3 if p.x > quiet.x else 0 for p in points]
        spot = self.road.lookout(self.exit)
        self.assertLess(spot.x, quiet.x)
        self.assertAlmostEqual(self.far(spot), LOOKS[1], delta=60)


class ScoutTest(unittest.TestCase):
    def setUp(self):
        self.kutus, self.now, self.walks = boss(KUTUS), [1000.0], []
        at = self.kutus.spot
        char = SimpleNamespace(level=25, object_id=1, radar=SimpleNamespace(entries={}))
        self.s = SimpleNamespace(char=char, world=SimpleNamespace(_ignored_entries={}, dead=False, char=char), npcs={}, party=None, players={}, player_info={},
                                 player_targets={}, position=(at.x + 9000, at.y, at.z), idle=self.idle)
        self.s.distance = lambda x, y: Point(*self.s.position).distance(x, y)
        traveller = SimpleNamespace(nav=SimpleNamespace(geomap=Flat()), reach=self.go, walk=self.go)
        self.memory = RaidMemory(clock=lambda: self.now[0])
        self.scout = RaidScout(self.s, traveller, self.kutus, self.memory)
        self.enterContext(mock.patch("time.time", lambda: self.now[0]))
        #: the boss is seen from so near
        self.sight = 2000.0

    def idle(self, seconds):
        self.now[0] += seconds

    def go(self, goal, arrive=0.0, interrupt=None):
        self.walks.append(round(self.kutus.spot.distance(goal.x, goal.y)))
        self.s.position = (goal.x, goal.y, goal.z)
        if self.walks[-1] <= self.sight:
            self.s.world._ignored_entries[7] = {"npc_id": KUTUS}
            self.s.npcs[7] = SimpleNamespace(dead=False)
        return True

    def test_it_stands(self):
        self.assertEqual(self.scout.go(), (True, ALIVE))
        self.assertEqual(self.memory.sights[KUTUS].state, ALIVE)
        self.assertEqual(len(self.walks), 1)

    def test_it_goes_nearer_before_it_says_gone(self):
        self.sight = 1100.0
        self.assertEqual(self.scout.go(), (True, ALIVE))
        self.assertAlmostEqual(self.walks[1], NEARER, delta=60)
        self.s.world._ignored_entries.clear()
        self.sight = 0.0
        self.assertEqual(self.scout.go(), (True, GONE))
        self.assertEqual(self.memory.sights[KUTUS].state, GONE)

    def test_others_are_there(self):
        at = self.kutus.spot
        self.s.players, self.s.player_info = {5: (at.x + 800, at.y)}, {5: {"name": "Zed"}}
        self.assertEqual(self.scout.go(), (True, "alive: Zed"))
        self.s.player_targets[5] = (7, self.now[0])
        self.assertEqual(self.scout.go(), (True, "fought"))
        self.s.party = SimpleNamespace(members={5: {}})
        self.assertEqual(self.scout.go(), (True, ALIVE), "he is one of us")

    def test_it_does_not_get_there(self):
        self.scout.traveller.reach = lambda goal, arrive=0.0: False
        ok, note = self.scout.go()
        self.assertEqual((ok, note), (False, "did not get there"))
        self.assertEqual(self.memory.sights, {})


class CommandTest(unittest.TestCase):
    def test_the_commands(self):
        for kind, args in (("scout", {"raid": KUTUS}), ("raid_news", {"raid": KUTUS, "state": "gone"}), ("travel", {"place": "Greyclaw Kutus", "raid": KUTUS})):
            self.assertEqual(parse(kind, args).args["raid"], KUTUS)
        with self.assertRaises(CommandError):
            parse("scout", {"raid": 1})


def parse(kind, args) -> Directive:
    return parse_command({"kind": kind, "args": args, "why": "test"})


if __name__ == "__main__":
    unittest.main()

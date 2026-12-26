"""The traveller picks the spawn of an NPC it can get to, not the one nearest as the crow flies."""

import unittest
from types import SimpleNamespace

from l2_agent.hunting import Hunter
from l2_agent.knowledge import Point
from l2_agent.market.places import MARKETS
from l2_agent.travel import Hop, Traveller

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


if __name__ == "__main__":
    unittest.main()

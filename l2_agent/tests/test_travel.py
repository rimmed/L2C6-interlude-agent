"""The traveller picks the spawn of an NPC it can get to, not the one nearest as the crow flies."""

import unittest
from types import SimpleNamespace

from l2_agent.knowledge import Point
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


if __name__ == "__main__":
    unittest.main()

"""A mystic of the later classes: spells instead of the staff, the blessed spiritshots of its bag."""
import unittest
from types import SimpleNamespace

from l2_agent.equipment import KEEP, shot_of
from l2_agent.regions import is_mage
from l2_client.constants import BASE_MYSTICS, NUKERS

STAFF, SPELLSINGER, GLADIATOR = 200, 27, 2


def session(class_id, *bag):
    items = [{"item_id": STAFF, "equipped": True}, *({"item_id": i, "count": 100, "equipped": False} for i in bag)]
    knowledge = SimpleNamespace(item=lambda i: {"type": "Weapon", "crystal_type": "C"} if i == STAFF else {"type": "EtcItem"})
    return SimpleNamespace(char=SimpleNamespace(class_id=class_id, items=items), knowledge=knowledge)


class NukerTest(unittest.TestCase):
    def test_blessed_shots_while_there_are_some(self):
        self.assertEqual(shot_of(session(SPELLSINGER, 2511, 3949)), 3949)
        self.assertEqual(shot_of(session(SPELLSINGER, 2511)), 2511)
        self.assertEqual(shot_of(session(SPELLSINGER, 3948)), 2511)  # those of another grade do not fit
        few = session(SPELLSINGER, 2511, 3949)
        few.char.items[2]["count"] = 2
        self.assertEqual(shot_of(few), 2511, "two blessed ones do not keep it from the plain it has")

    def test_a_fighter_keeps_its_soulshots(self):
        self.assertEqual(shot_of(session(GLADIATOR, 3949, 1464)), 1464)

    def test_blessed_shots_are_not_sold(self):
        self.assertIn(3949, KEEP)

    def test_nukers_are_mystics_and_no_healers(self):
        self.assertTrue(all(is_mage(c) for c in NUKERS))
        self.assertFalse(NUKERS & (BASE_MYSTICS | {15, 16, 17, 29, 30, 42, 43, 97, 98, 105, 112}))


if __name__ == "__main__":
    unittest.main()

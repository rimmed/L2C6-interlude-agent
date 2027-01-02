"""
The book of the Dimensional Rift against the server it was read from.

Run from ``l2_agent/``: ``python -m unittest tests.test_rift``.
"""

import json
import unittest

from geo import dungeons, rift
from l2_agent.kbservice.bestiary import RIFT
from l2_agent.knowledge import Knowledge
from l2_agent.rift.book import RiftBook
from l2_agent.testing.books import books_for_module


def setUpModule():
    books_for_module()


class RiftTableTest(unittest.TestCase):
    @unittest.skipUnless(dungeons.DATA.is_dir(), "no server in this checkout")
    def test_it_is_the_servers(self):
        self.assertEqual(json.loads(RIFT.read_text()), json.loads(json.dumps(rift.rift())),
                         "the datapack changed: python -m geo.rift")


class RiftBookTest(unittest.TestCase):
    def setUp(self):
        self.book = RiftBook()

    def test_the_tier_of_a_level(self):
        found = {level: (self.book.tier(level) or self.book.tiers[0]).name for level in (30, 36, 38, 46, 78)}
        self.assertEqual(found, {30: "Recruit", 36: "Recruit", 38: "Soldier", 46: "Soldier", 78: "Hero"})
        self.assertIsNone(self.book.tier(29))
        self.assertIsNone(self.book.tier(37), "the boss of the Recruits would curse it")

    def test_every_tier(self):
        self.assertEqual([t.fragments for t in self.book.tiers], [18, 21, 24, 27, 30, 33])
        for tier in self.book.tiers:
            rooms = self.book.rooms(tier.number)
            self.assertEqual([r.number for r in rooms], list(range(1, 10)))
            self.assertEqual([r.number for r in rooms if r.boss], [9])
            self.assertEqual([w.kind.npc_id for w in rooms[8].waves], [tier.boss])
            self.assertTrue(rooms[8].waves[0].kind.evasion)

    def test_a_chest_is_no_monster(self):
        rooms = self.book.rooms(1)
        self.assertEqual([(r.number, sum(n for _, n in r.chests)) for r in rooms if r.chests], [(5, 6), (7, 4)])
        self.assertFalse({w.kind.npc_id for r in rooms for w in r.waves} & set(rift.CHESTS))

    def test_where_a_character_is(self):
        room = self.book.rooms(2)[4]
        self.assertEqual(self.book.room_at(2, room.at.x, room.at.y, room.at.z), room)
        self.assertIsNone(self.book.room_at(1, room.at.x, room.at.y, room.at.z))
        self.assertTrue(room.holds(room.guardian_at.x, room.guardian_at.y, room.guardian_at.z))
        self.assertFalse(self.book.waits(room.at.x, room.at.y, room.at.z))
        self.assertTrue(all(self.book.waits(p.x, p.y, p.z) for p in (self.book.waiting, *(t.post_at for t in self.book.tiers))))

    def test_loot(self):
        loot = self.book.loot(2)
        kinds = {w.kind.npc_id for r in self.book.rooms(2) for w in r.waves}
        self.assertLessEqual(kinds, loot.keys())
        self.assertGreater(sum(bool(loot[i].spoil) for i in kinds), 15)
        self.assertEqual(loot[self.book.tiers[1].boss].spoil, ())
        self.assertTrue(all(0 < d.chance <= 1 for of in loot.values() for d in (*of.drops, *of.spoil)))

    def test_without_the_service(self):
        class Down:
            available, version = False, None

            def call(self, method, **args):
                from l2_agent.kbservice.client import KbUnavailable
                raise KbUnavailable(method)

        book = RiftBook(Knowledge(client=Down()))
        self.assertEqual((book.tiers, book.trip, book.tier(40), book.rooms(1), book.loot(1)), ((), None, None, (), {}))
        self.assertFalse(book.waits(0, 0, 0))


if __name__ == "__main__":
    unittest.main()

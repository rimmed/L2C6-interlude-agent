"""
Nobody begins a fight with a raid boss or its guards, and who is hit by them runs off.

Run from ``l2_agent/``: ``python -m unittest tests.test_raid``.
"""

import math
import re
import time
import unittest
import xml.etree.ElementTree as ET
from types import SimpleNamespace

from l2_agent.combat import RAID_CLEAR, TOO_STRONG, Fighter
from l2_agent.raids import RAID_SPAWNS
from l2_agent.testing.books import books_for_module
from l2_client.tools.data import gameref, npc_data

from tests.test_party_play import HEALER, FakeSession, attack, make

#: the server's raid bosses
SPAWN_SQL = gameref.DATAPACK_STATS.parents[2] / "db_installer/sql/game/raidboss_spawnlist.sql"
#: Iron Giant Totem, its Totem Guard Archer and Totem Guard; a Formor of the same field
TOTEM, ARCHER, GUARD, FORMOR = 25260, 25261, 25262, 20568


def mob(s, oid, npc_id, x, y=0, on_me=0.0):
    s.mob(oid, x, y)
    s.char.radar.entries[oid].update(object_id=oid, npc_id=npc_id, attacking_me_until=on_me)


def setUpModule():
    books_for_module()


class RaidDataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        npc_data.load_npc_names()

    def test_a_boss_and_its_guards(self):
        for npc_id in (TOTEM, ARCHER, GUARD):
            self.assertTrue(npc_data.is_raid(npc_id), npc_id)
        self.assertFalse(npc_data.is_raid(FORMOR))
        self.assertFalse(npc_data.is_raid(0))

    @unittest.skipUnless(gameref.DATAPACK_STATS.is_dir(), "no datapack in this checkout")
    def test_the_guards_are_the_datapacks(self):
        guards = set()
        for f in (gameref.DATAPACK_STATS / "npcs").rglob("*.xml"):
            for npc in ET.parse(f).getroot().findall("npc"):
                if npc.get("type") in ("RaidBoss", "GrandBoss"):
                    guards |= {int(m.get("id")) for m in npc.iterfind("parameters/minions/npc")}
        self.assertEqual(npc_data.RAID_GUARDS, guards)


    @unittest.skipUnless(SPAWN_SQL.is_file(), "no server in this checkout")
    def test_the_spawns_are_the_servers(self):
        rows = re.findall(r"^\(\d+,(-?\d+),(-?\d+),(-?\d+),", SPAWN_SQL.read_text(encoding="utf-8"), re.MULTILINE)
        self.assertEqual(RAID_SPAWNS, tuple(tuple(map(int, row)) for row in rows))
        self.assertGreater(len(RAID_SPAWNS), 150)


class RaidPullTest(unittest.TestCase):
    """The leader of a party in the field."""

    def setUp(self):
        npc_data.load_npc_names()
        self.s, self.play = make(way="lead", role="dps")
        self.play.waiting.why = lambda now: None

    def pulled(self):
        self.play._choose_pull(time.time())
        return self.play.pull

    def test_a_raid_boss_is_no_pull(self):
        mob(self.s, 10, TOTEM, 300)
        mob(self.s, 11, GUARD, 350)
        self.assertEqual(self.pulled(), 0)

    def test_nor_what_stands_by_it(self):
        mob(self.s, 10, TOTEM, 1000)
        mob(self.s, 12, FORMOR, 1000 - RAID_CLEAR + 100)
        self.assertEqual(self.pulled(), 0)
        mob(self.s, 13, FORMOR, -300)
        self.assertEqual(self.pulled(), 13, "the one far from it is")

    def test_nor_what_is_far_above_the_party(self):
        level = self.s.char.level = 40
        mob(self.s, 10, FORMOR, 100)
        self.s.char.radar.entries[10]["level"] = level + TOO_STRONG + 1
        self.assertEqual(self.pulled(), 0)
        self.assertFalse(self.play.focus(10))
        self.s.char.radar.entries[10]["attacking_me_until"] = time.time() + 5
        self.assertTrue(self.play.focus(10), "it attacks: then it is fought")
        self.s.char.radar.entries.pop(10)
        self.play.pull, self.s.world.target_id = 0, 0
        self.play._focus = (0, 0.0)
        mob(self.s, 11, FORMOR, 300)
        self.s.char.radar.entries[11]["level"] = level + TOO_STRONG
        self.assertEqual(self.pulled(), 11, "a strong one still is")

    def test_not_on_an_order_nor_after_the_leader(self):
        mob(self.s, 10, TOTEM, 300)
        self.assertFalse(self.play.focus(10))
        s, play = make(way="follow", role="dps")
        mob(s, 10, TOTEM, 300)
        s.player_targets[HEALER] = (10, time.time())
        now = time.time()
        self.assertEqual(play.wanted(now), set())
        play.listen(attack(10, HEALER), now)
        self.assertEqual(play.wanted(now + 1), set())

    def test_who_is_hit_runs(self):
        ran = []
        self.play.fighter.leave_raid = lambda now, stop=None: ran.append(now) or True
        self.play.pull = 10
        self.play.tick(time.time())
        self.assertEqual((len(ran), self.play.pull, self.play.fighter.ticks), (1, 0, 0))
        self.assertEqual(self.play.note, "runs from a raid boss")


class LeaveRaidTest(unittest.TestCase):
    def setUp(self):
        npc_data.load_npc_names()
        self.s, self.goals = FakeSession(), []
        self.reach = lambda goal: True
        self.fighter = Fighter.__new__(Fighter)
        self.fighter.session, self.fighter.nav = self.s, SimpleNamespace(move_to=self.move_to)

    def move_to(self, goal, **_):
        self.goals.append(goal)
        if self.reach(goal):
            self.s.position = (goal.x, goal.y, goal.z)
        return self.reach(goal)

    def test_off_from_them(self):
        now = time.time()
        mob(self.s, 10, ARCHER, 600, on_me=now + 5)
        self.s.world.target_id = 10
        self.assertTrue(self.fighter.leave_raid(now))
        self.assertEqual((len(self.goals), self.s.world.target_id), (1, 0))
        self.assertLess(self.goals[0].x, -1000)
        self.assertLess(abs(self.goals[0].y), 10)

    def test_to_a_side_when_there_is_no_way(self):
        now = time.time()
        mob(self.s, 10, ARCHER, 600, on_me=now + 5)
        self.reach = lambda goal: abs(goal.y) > 500
        self.assertTrue(self.fighter.leave_raid(now))
        self.assertEqual(len(self.goals), 2)
        self.assertGreater(math.dist(self.s.position[:2], (0, 0)), 1000)

    def test_not_from_a_common_monster_nor_one_that_lets_be(self):
        now = time.time()
        mob(self.s, 10, FORMOR, 100, on_me=now + 5)
        mob(self.s, 11, TOTEM, 500)
        self.assertFalse(self.fighter.leave_raid(now))
        self.assertEqual(self.goals, [])


if __name__ == "__main__":
    unittest.main()

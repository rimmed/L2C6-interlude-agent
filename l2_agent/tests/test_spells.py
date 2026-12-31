"""
Spells the monsters resist (``l2_agent.spells``), the ground of a mystic whose spells are old and the servitor called
before the way.

Run from ``l2_agent/``: ``python -m unittest tests.test_spells``.
"""

import struct
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from l2_agent import servitors
from l2_agent.combat import Fighter
from l2_agent.hunting import Hunter, HuntResult
from l2_agent.knowledge import Area
from l2_agent.mind import servitor
from l2_agent.mind.servitor import ServitorKeeper
from l2_agent.rooms.table import dungeons
from l2_agent.spells import FORGET_S, RESISTED, VAIN_FROM, Resists, reach
from l2_agent.testing.books import books_for_module
from l2_client.packets import GameServerPacket as G
from tests.test_servitors import C, KAI, summoner

ME, MOB, MAIDEN = 1, 11, 20134
AURA_BURN, BLAZE, ENERGY_BOLT, HURRICANE = 1172, 1220, 1274, 1239
WARLOCK, SORCERER, BISHOP, GLADIATOR = 14, 12, 16, 2
OLD = [{"id": AURA_BURN, "level": 8}, {"id": BLAZE, "level": 8}, {"id": ENERGY_BOLT, "level": 4}]


def cast(skill, target=MOB, caster=ME):
    return bytes([G.MAGIC_SKILL_USE]) + struct.pack("<iiiiii", caster, target, skill, 1, 1000, 1000)


def resisted(skill):
    text = "Cave Maiden".encode("utf-16-le") + b"\0\0"
    return bytes([G.SYSTEM_MESSAGE]) + struct.pack("<iii", RESISTED, 2, 0) + text + struct.pack("<iii", 4, skill, 1)


def setUpModule():
    books_for_module()


class ResistsTest(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        char = SimpleNamespace(object_id=ME, radar=SimpleNamespace(entries={MOB: {"npc_id": MAIDEN}, 12: {"npc_id": 7}}))
        self.s = SimpleNamespace(char=char, world=SimpleNamespace(char=char), listeners=[])
        self.r = Resists(self.s, lambda: self.now)

    def shoot(self, skill, times, fails, target=MOB):
        for i in range(times):
            self.r.note(cast(skill, target), self.now)
            if i < fails:
                self.r.note(resisted(skill), self.now)

    def test_time_after_time(self):
        self.shoot(BLAZE, VAIN_FROM - 1, VAIN_FROM - 1)
        self.assertFalse(self.r.vain(BLAZE, MAIDEN), "twice is bad luck")
        self.shoot(BLAZE, 1, 1)
        self.assertTrue(self.r.vain(BLAZE, MAIDEN))
        self.assertFalse(self.r.vain(BLAZE, 7), "another monster")
        self.assertFalse(self.r.vain(ENERGY_BOLT, MAIDEN), "another spell")
        self.now += FORGET_S + 1
        self.assertFalse(self.r.vain(BLAZE, MAIDEN), "tried again later: it may have learned a better one")

    def test_mostly_it_lands(self):
        self.shoot(BLAZE, 10, 4)
        self.assertFalse(self.r.vain(BLAZE, MAIDEN))

    def test_casts_of_others_and_things_unknown(self):
        self.r.note(cast(BLAZE, caster=5), self.now)
        for _ in range(5):
            self.r.note(resisted(BLAZE), self.now)
        self.assertFalse(self.r.vain(BLAZE, MAIDEN))
        self.assertFalse(self.r.vain(BLAZE, 0))

    def test_one_for_a_session(self):
        self.assertIs(Resists.of(self.s), Resists.of(self.s))


class ReachTest(unittest.TestCase):
    def of(self, class_id, skills):
        return reach(SimpleNamespace(class_id=class_id, skills=skills))

    def test_by_the_best_attack_spell(self):
        self.assertEqual(self.of(WARLOCK, OLD), 45)
        self.assertGreater(self.of(SORCERER, [*OLD, {"id": HURRICANE, "level": 20}]), 65)

    def test_not_for_who_does_not_live_by_spells(self):
        self.assertIsNone(self.of(GLADIATOR, OLD))
        self.assertIsNone(self.of(BISHOP, OLD), "a support has its own rule")
        self.assertIsNone(self.of(WARLOCK, []))

    def test_what_attacks_it_on_the_way(self):
        f = Fighter.__new__(Fighter)
        char = SimpleNamespace(class_id=WARLOCK, level=61, skills=OLD, pet=None)
        f.session = SimpleNamespace(char=char)
        f.attackers = lambda: [{"level": 59, "npc_id": MAIDEN}]
        self.assertTrue(f.outclassed(), "no spell of it lands: it runs")
        char.pet = {"dead": False}
        self.assertFalse(f.outclassed(), "the servitor fights")
        char.pet, f.attackers = None, lambda: [{"level": 48, "npc_id": MAIDEN}]
        self.assertFalse(f.outclassed())


class GroundTest(unittest.TestCase):
    def ask(self, pet=None, skills=OLD, members=()):
        asked = []

        def grounds(_area, level, below, above, passive_only):
            asked.append((level - below, level + above))
            return [{"cx": 0, "cy": 0, "cz": 0, "level": level - below, "count": 3, "npc_id": 1, "name": "x"}]

        char = SimpleNamespace(class_id=WARLOCK, level=61, skills=skills, pet=pet)
        s = SimpleNamespace(char=char, position=(0, 0, 0), adena=0, knowledge=SimpleNamespace(hunting_grounds=grounds),
                            party=SimpleNamespace(members=members))
        here = Area("here", -1, 1, -1, 1)
        Hunter(s, SimpleNamespace(here=here, plan=lambda *a, **k: []), SimpleNamespace(), None)._choose_ground(61.0, False)
        return asked[0]

    def test_weaker_monsters_for_old_spells(self):
        self.assertEqual(self.ask(), (41, 45))

    def test_stronger_ones_with_a_servitor_or_a_party(self):
        self.assertEqual(self.ask(pet={"dead": False, "object_id": 5}), (54, 59), "from 61 on nobody alone hunts its own level")
        self.assertEqual(self.ask(members=(2,)), (57, 63))


class WayTest(unittest.TestCase):
    """2026-12-27: two of level 76 never went hunting: most spawns of the level are in the catacombs or behind rocks."""

    NEAR, FAR = (0, 0, 0), (50_000, 0, 0)

    def choose(self, spots, blocked=(), level=76, at=(1, 1, 0)):
        rows = [{"cx": x, "cy": y, "cz": z, "level": level, "count": n, "npc_id": 1, "name": f"{x}"} for x, y, z, n in spots]
        char = SimpleNamespace(class_id=GLADIATOR, level=level, skills=[], pet=None)
        s = SimpleNamespace(char=char, position=at, adena=0, party=SimpleNamespace(members=()),
                            knowledge=SimpleNamespace(hunting_grounds=lambda *a, **k: rows))
        self.looked = []

        def find_path(start, goal):
            self.looked.append((goal.x, goal.y))
            return None if (goal.x, goal.y) in blocked else [goal]

        traveller = SimpleNamespace(here=Area("here", -1, 1, -1, 1), plan=lambda *a, **k: [],
                                    nav=SimpleNamespace(geomap=SimpleNamespace(find_path=find_path)))
        return Hunter(s, traveller, SimpleNamespace(), None)._choose_ground(level, False)

    def test_a_place_without_a_way_is_left_for_another(self):
        for _ in range(10):
            ground = self.choose([(*self.NEAR, 100), (*self.FAR, 1)], blocked={self.NEAR[:2]})
            self.assertEqual(ground["cx"], self.FAR[0])

    def test_no_way_anywhere_is_still_a_try(self):
        self.assertIsNotNone(self.choose([(*self.NEAR, 3)], blocked={self.NEAR[:2]}))

    def test_low_levels_do_not_look_for_the_way(self):
        self.assertEqual(self.choose([(*self.NEAR, 3)], blocked={self.NEAR[:2]}, level=20)["cx"], 0)
        self.assertEqual(self.looked, [])

    def test_catacombs_are_for_who_is_in_them(self):
        dungeon = next(iter(dungeons().values()))
        room = dungeon.spawns[0].middle
        spot = (room.x, room.y, room.z, 5)
        self.assertIsNone(self.choose([spot]))
        self.assertIsNotNone(self.choose([spot], at=(room.x, room.y, room.z)))


class EasierTest(unittest.TestCase):
    """2026-12-27: a bishop of level 59 killed two orcs of level 55 in 31 minutes."""

    def test_lower_monsters_after_a_hunt_that_brought_nothing(self):
        asked, results = [], []

        def grounds(_area, level, below, above, passive_only):
            asked.append((level - below, level + above))
            return [{"cx": 0, "cy": 0, "cz": 0, "level": level - below, "count": 3, "npc_id": 1, "name": "x"}]

        char = SimpleNamespace(class_id=GLADIATOR, level=59, skills=[], pet=None)
        s = SimpleNamespace(char=char, position=(0, 0, 0), adena=0, knowledge=SimpleNamespace(hunting_grounds=grounds),
                            party=SimpleNamespace(members=()), players_near=lambda *a: 0, distance=lambda *a: 0)
        h = Hunter(s, SimpleNamespace(here=Area("here", -1, 1, -1, 1), plan=lambda *a, **k: [], reach=lambda *a, **k: True),
                   SimpleNamespace(deaths=0), SimpleNamespace(crowd_radius=1, crowd_share=1.0))
        h.hunt = lambda *a, **k: results.pop(0)
        with mock.patch.object(ServitorKeeper, "of", lambda _s: SimpleNamespace(bring=lambda *a: None, pet=lambda: None)):
            for kills, reason, eased in ((1, "timeout", 4), (0, "timeout", 8), (9, "timeout", 7), (0, "done", 7)):
                results.append(HuntResult(kills=kills, deaths=0, reason=reason))
                h.hunt_ground(58.0, True, lambda: False, 600.0)
                self.assertEqual(h._eased, eased)
        self.assertEqual([low for low, _ in asked][:3], [55, 51, 47])


class BringTest(unittest.TestCase):
    """The servitor is called before the way, not in the first fight."""

    def setUp(self):
        self.now = time.time()
        patch = mock.patch.object(servitor.time, "time", lambda: self.now)
        patch.start()
        self.addCleanup(patch.stop)

    def bring(self, s):
        def pump(seconds):
            self.now += seconds
            if s.sent:
                self.called = self.called or self.now
            if self.called and self.now - self.called > 14.0:
                s.char.pet = {"object_id": 500, "npc_id": 14209, "dead": False, "level": 50}

        self.called, s.pump = 0.0, pump
        s.sent.clear()
        stood = []

        def stand():
            stood.append(1)
            s.world.sitting = False

        keeper = ServitorKeeper.of(s)
        began = self.now
        with mock.patch.object(servitor, "START_S", 20.0):
            out = keeper.bring(stand)
        return out, self.now - began, stood

    def test_waits_until_it_is_there(self):
        s, _ = summoner()
        s.world.sitting = True
        out, took, stood = self.bring(s)
        self.assertTrue(out)
        self.assertTrue(stood)
        self.assertLess(took, 30)
        self.assertEqual(self.bring(s)[1], 0.0, "it is out already")

    def test_does_not_wait_for_nothing(self):
        s, _ = summoner(bag={})
        out, took, _ = self.bring(s)
        self.assertFalse(out)
        self.assertLess(took, 10)
        s, _ = summoner(class_id=GLADIATOR)
        self.assertEqual(self.bring(s)[:2], (False, 0.0))


class CrystalsTest(unittest.TestCase):
    def test_for_the_best_servitor(self):
        char = SimpleNamespace(class_id=WARLOCK, skills=[{"id": KAI, "level": 7}, {"id": 1331, "level": 4}])
        self.assertEqual(servitors.crystals(SimpleNamespace(char=char), 2.0), {C: 34})
        char.class_id = SORCERER
        self.assertEqual(servitors.crystals(SimpleNamespace(char=char), 2.0), {})


if __name__ == "__main__":
    unittest.main()

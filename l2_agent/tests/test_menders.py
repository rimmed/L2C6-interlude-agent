"""
The monsters that heal their own: who they are, and that a pack with such in it is fought from them on.

Run from ``l2_agent/``: ``python -m unittest tests.test_menders``.
"""

import json
import unittest
from dataclasses import replace

from l2_agent.rooms.comfort import Member
from l2_agent.tactics import menders
from l2_agent.tactics.choice import Target, TargetChoice, play_through
from l2_agent.tactics.plan import FightPlan
from l2_agent.tactics.view import Ally, Foe, View, _kind, front_of, guess, taken_for
from l2_agent.testing.books import books_for_module
from l2_client.tools.data import gameref, npc_data

CHIEFTAIN, SHAMAN, KEEPER = 20941, 20940, 20943
ME, HEALER, ARCHER = 1, 2, 3
#: the numbers of the log 20008
CHIEF = guess(50, CHIEFTAIN, 1122)
PRIEST = guess(48, SHAMAN, 1045)
BEAST = guess(45, KEEPER, 935)


def pack(chief=1.0, shamans=(1.0, 1.0, 1.0), far=20.0, on=ME, **kw):
    """The Chieftain (10) and its Shamans (11-13) as they stood round Gardric at 13:31:32."""
    out = [Foe(10, CHIEF, CHIEF.hp * chief, on, frozenset({ME}), {ME: 19.0, HEALER: 300.0, ARCHER: 300.0})]
    return out + [Foe(11 + i, PRIEST, PRIEST.hp * left, on, frozenset(), {ME: far, HEALER: 300.0, ARCHER: 300.0}, **kw)
                  for i, left in enumerate(shamans) if left]


def view(foes, hp=0.81, now=100.0, me=ME, others=()):
    tank = Ally(Member(ME, 49, "tank", 2714 * hp, 2714, patk=258, speed=417, pdef=650), 10, taunts=1.0)
    healer = Ally(Member(HEALER, 49, "healer", 1749, 1749), mp=0.04)
    allies = {a.object_id: a for a in (tank, healer, *others)}
    foes = {f.object_id: f for f in foes}
    front = front_of(allies)
    return View(now, me, allies, taken_for(foes, front), front)


def choose(v, held=10, since=0.0):
    c = TargetChoice()
    c.last, c._since = Target(held, "hit") if held else Target(), since
    return c.choose(v, FightPlan.default(v.allies)).object_id


def setUpModule():
    books_for_module()


class TableTest(unittest.TestCase):
    def test_who_heals_whom(self):
        shaman = menders.mender(SHAMAN)
        self.assertIsNone(menders.mender(CHIEFTAIN))
        self.assertIsNone(menders.mender(KEEPER))
        self.assertAlmostEqual(3 * shaman.gives(CHIEFTAIN), 90, delta=10)
        self.assertGreater(shaman.gives(CHIEFTAIN), 2 * shaman.gives(SHAMAN), "its leader before its like")
        self.assertEqual(shaman.gives(KEEPER), 0.0)

    def test_the_hp_of_a_monster_of_the_field(self):
        """By its level alone the Chieftain had 8900 HP, and every way to fight looked as long as the other."""
        npc_data.load_npc_names()
        self.assertAlmostEqual(_kind({"npc_id": CHIEFTAIN, "level": 50}, None).hp, 1122, delta=5)
        self.assertAlmostEqual(_kind({"npc_id": SHAMAN, "level": 48}, None).hp, 1045, delta=5)

    @unittest.skipUnless(gameref.DATAPACK_STATS.is_dir(), "no datapack in this checkout")
    def test_the_table_is_the_datapacks(self):
        self.assertEqual(json.loads(menders.FILE.read_text()), menders.extract(gameref.DATAPACK_STATS))


class HealersFirstTest(unittest.TestCase):
    """2026-12-28, log 20008: the Chieftain hit first took 3700 damage and stood."""

    def test_the_shamans_before_their_chieftain(self):
        self.assertIn(choose(view(pack())), (11, 12, 13))
        self.assertIn(choose(view(pack()), held=0), (11, 12, 13))

    def test_until_the_last_one(self):
        self.assertEqual(choose(view(pack(shamans=(0, 0.5, 1.0))), held=0), 12)
        self.assertEqual(choose(view(pack(shamans=(0, 0, 1.0))), held=13), 13)
        self.assertEqual(choose(view(pack(shamans=())), held=0), 10)

    def test_the_fight_is_shorter_by_it(self):
        v = view(pack())
        plan = FightPlan.default(v.allies)
        cost = {m: play_through(v, plan, {ME: m})[0] for m in (10, 11)}
        self.assertLess(cost[11], cost[10])

    def test_one_almost_dead_is_finished(self):
        self.assertEqual(choose(view(pack(chief=0.1))), 10)

    def test_no_change_just_after_another(self):
        self.assertEqual(choose(view(pack()), since=99.0), 10)

    def test_a_shaman_far_off_is_not_run_after(self):
        self.assertEqual(choose(view(pack(far=800.0))), 10)

    def test_a_shaman_asleep_or_without_a_way_is_left(self):
        self.assertEqual(choose(view(pack(asleep=True))), 10)
        self.assertEqual(choose(view(pack(barred=True))), 10)

    def test_a_pack_without_healers_is_fought_as_before(self):
        foes = [replace(f, kind=replace(f.kind, npc_id=KEEPER)) for f in pack()]
        self.assertEqual(choose(view(foes)), 10)

    def test_a_fighter_goes_along_with_the_tank(self):
        archer = Ally(Member(ARCHER, 49, "dps", 2200, 2200), 0)
        v = view(pack(), me=ARCHER, others=(archer,))
        v = replace(v, allies={**v.allies, ME: replace(v.allies[ME], target=12)})
        self.assertEqual(choose(v, held=0), 12)


if __name__ == "__main__":
    unittest.main()

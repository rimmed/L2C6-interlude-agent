"""
Whom to hit: the situations of a party's fight, worked out on pictures without a game.

Run from ``l2_agent/``: ``python -m unittest tests.test_tactics``.
"""

import struct
import time
import unittest
from dataclasses import replace
from types import SimpleNamespace

from l2_agent.persona import Persona
from l2_agent.rooms.comfort import Member
from l2_agent.tactics.choice import Target, TargetChoice, rescuer
from l2_agent.tactics.plan import FightPlan, heard
from l2_agent.tactics.view import Ally, Foe, View, front_of, guess, taken_for
from l2_client import packets
from l2_client.packets import GameServerPacket as G

from tests.test_party_play import FakeSession, HEALER, ME, attack, make

TANK, DANCER, CLERIC, ARCHER = 1, 2, 3, 4
KIND = guess(45)


def ally(oid, role="dps", hp=1.0, target=0, **kw):
    most = 2200.0
    member = Member(oid, 50, role, hp * most, most, pdef=600.0 if role == "tank" else 550.0 if role == "dps" else 250.0)
    return Ally(member, target, taunts=kw.pop("taunts", 1.0 if role == "tank" else None), **kw)


def foe(oid, on=0, by=(), left=1.0, far=50.0, **kw):
    return Foe(oid, KIND, KIND.hp * left, on, frozenset(by), {a: far for a in (TANK, DANCER, CLERIC, ARCHER)}, **kw)


def view(me, allies, foes, now=100.0):
    allies, foes = {a.object_id: a for a in allies}, {f.object_id: f for f in foes}
    front = front_of(allies)
    return View(now, me, allies, taken_for(foes, front), front)


def choose(v, plan=None, held=0, since=0.0):
    c = TargetChoice()
    c.last, c._since = Target(held, "hit") if held else Target(), since
    return c.choose(v, plan or FightPlan.default(v.allies))


class SituationsTest(unittest.TestCase):
    def test_nobody_in_danger_the_target_of_the_one_in_front(self):
        v = view(DANCER, [ally(TANK, "tank", target=10), ally(DANCER)], [foe(10, TANK, [TANK]), foe(11, TANK)])
        self.assertEqual((choose(v).object_id, choose(v).why), (10, "with the one in front"))

    def test_one_on_me_with_the_hp_for_it_is_left_to_the_tank(self):
        v = view(DANCER, [ally(TANK, "tank", target=10), ally(DANCER)], [foe(10, TANK, [TANK], left=0.7), foe(11, DANCER)])
        self.assertEqual(choose(v).object_id, 10)
        self.assertEqual(rescuer(v, 11), TANK)

    def test_one_on_me_that_would_kill_me(self):
        v = view(DANCER, [ally(TANK, "tank", target=10, taunts=None), ally(DANCER, hp=0.2)],
                 [foe(10, TANK, [TANK]), foe(11, DANCER, left=0.4)])
        self.assertEqual((choose(v).object_id, choose(v).why), (11, "own life"))

    def test_one_on_the_healer_is_the_tanks(self):
        allies = [ally(TANK, "tank", target=10), ally(DANCER), ally(CLERIC, "healer")]
        foes = [foe(10, TANK, [TANK], left=0.6), foe(11, CLERIC)]
        self.assertEqual(choose(view(DANCER, allies, foes)).object_id, 10, "the others go on")

    def test_on_the_healer_and_the_tank_has_no_mp_the_nearest_takes_it(self):
        allies = [ally(TANK, "tank", target=10, taunts=None), ally(DANCER, target=10), ally(ARCHER, target=10),
                  ally(CLERIC, "healer", hp=0.6)]
        near = Foe(11, KIND, KIND.hp, CLERIC, frozenset(), {TANK: 900.0, DANCER: 100.0, ARCHER: 500.0, CLERIC: 40.0})
        foes = [foe(10, TANK, [TANK, DANCER, ARCHER]), near]
        self.assertEqual(rescuer(view(DANCER, allies, foes), 11), DANCER)
        self.assertEqual((choose(view(DANCER, allies, foes), held=10).object_id,
                          choose(view(DANCER, allies, foes), held=10).why), (11, "rescue"))
        self.assertEqual(choose(view(ARCHER, allies, foes), held=10).object_id, 10, "one is enough")
        self.assertEqual(rescuer(view(ARCHER, allies, foes), 11), DANCER, "both come to the same one")

    def test_three_monsters_one_after_the_other(self):
        allies = [ally(TANK, "tank", target=12), ally(DANCER)]
        foes = [foe(10, TANK), foe(11, TANK), foe(12, TANK, [TANK], left=0.9)]
        self.assertEqual(choose(view(DANCER, allies, foes)).object_id, 12)
        # the tank itself: the one that falls first
        foes[1] = foe(11, TANK, [DANCER], left=0.2)
        self.assertEqual(choose(view(TANK, [ally(TANK, "tank"), ally(DANCER, target=11)], foes)).object_id, 11)

    def test_what_is_almost_dead_is_finished(self):
        allies = [ally(TANK, "tank", target=10), ally(DANCER, target=11)]
        v = view(DANCER, allies, [foe(10, TANK, [TANK]), foe(11, TANK, [DANCER], left=0.03)])
        self.assertEqual(choose(v, held=11).object_id, 11)

    def test_no_change_for_a_trifle(self):
        allies = [ally(TANK, "tank", target=0), ally(DANCER), ally(ARCHER)]
        v = view(DANCER, allies, [foe(10, TANK, [DANCER, ARCHER], left=0.52), foe(11, TANK, [DANCER, ARCHER], left=0.5)])
        self.assertEqual(choose(v, held=10).object_id, 10)
        self.assertEqual(choose(v, held=11).object_id, 11)

    def test_a_party_without_a_tank_follows_its_strongest(self):
        allies = [ally(DANCER, target=0), replace(ally(ARCHER, target=11), member=Member(ARCHER, 52, "dps", 2300, 2300)),
                  ally(CLERIC, "healer")]
        v = view(DANCER, allies, [foe(10, ARCHER, [ARCHER]), foe(11, ARCHER, [ARCHER])])
        self.assertEqual(v.front, ARCHER)
        self.assertEqual(choose(v).object_id, 11)

    def test_the_first_blow_is_the_one_in_fronts(self):
        allies = [ally(TANK, "tank", target=10), ally(DANCER)]
        v = view(DANCER, allies, [foe(10, far=300.0)])
        self.assertEqual((choose(v).object_id, choose(v).intent), (0, "wait"))
        self.assertEqual(choose(view(TANK, allies, [foe(10, far=300.0)])).object_id, 10, "its own to begin")

    def test_no_way_to_it(self):
        allies = [ally(TANK, "tank", target=10), ally(DANCER)]
        v = view(DANCER, allies, [foe(10, TANK, [TANK], barred=True), foe(11, TANK)])
        self.assertEqual(choose(v).object_id, 11, "another one of this fight")

    def test_a_sleeper_is_left_asleep(self):
        allies = [ally(TANK, "tank"), ally(DANCER)]
        v = view(DANCER, allies, [foe(10, TANK, [TANK], left=0.1, asleep=True), foe(11, TANK, [TANK])])
        self.assertEqual(choose(v).object_id, 11)
        v = view(DANCER, allies, [foe(10, TANK, [TANK], left=0.1, asleep=True)])
        self.assertEqual(choose(v).object_id, 10, "nothing else is left")

    def test_alone(self):
        v = view(DANCER, [ally(DANCER)], [foe(10, DANCER, left=0.9), foe(11, DANCER, left=0.3)])
        self.assertEqual(choose(v).object_id, 11)

    def test_quick_enough_for_two_thousand(self):
        allies = [ally(TANK, "tank", target=10), ally(DANCER), ally(ARCHER), ally(CLERIC, "healer")]
        v = view(DANCER, allies, [foe(10 + i, TANK, [TANK]) for i in range(8)])
        began = time.perf_counter()
        for _ in range(20):
            choose(v)
        self.assertLess((time.perf_counter() - began) / 20, 0.05)


class PlanTest(unittest.TestCase):
    def test_a_wish_keeps_within_the_limits(self):
        plan = FightPlan().apply({"caution": 99, "assist": -1, "crowd": 1, "order": "nonsense", "defend_myself": False,
                                  "guard": {CLERIC: 50}})
        self.assertEqual((plan.caution, plan.assist, plan.crowd, plan.order, plan.guard), (2.0, 0.0, 2, "quickest", {CLERIC: 3.0}))

    def test_nobody_can_switch_off_the_own_defence(self):
        v = view(DANCER, [ally(TANK, "tank", target=10, taunts=None), ally(DANCER, hp=0.2)],
                 [foe(10, TANK, [TANK]), foe(11, DANCER, left=0.4)])
        plan = FightPlan.default(v.allies).apply({"caution": 0.0, "assist": 5, "guard": {TANK: 3}})
        self.assertEqual(choose(v, plan).object_id, 11)

    def test_the_persona_makes_the_defaults(self):
        careful, bold = Persona.draw("a"), Persona.draw("a")
        careful.traits["risk"], bold.traits["risk"] = 0.1, 0.9
        self.assertGreater(FightPlan.default({}, careful).caution, FightPlan.default({}, bold).caution)

    def test_the_words_of_a_player(self):
        names = {"Urkesh": 7, "Vexara": 8}
        self.assertEqual(heard("бий мою ціль", 7, names, []), {"follow": 7})
        self.assertEqual(heard("бережи хілера", 7, names, [9]), {"guard": {9: 2.5}})
        self.assertEqual(heard("прикрий мене", 7, names, []), {"guard": {7: 2.0}})
        self.assertEqual(heard("бережи вексару", 7, {"Вексара": 8}, []), {"guard": {8: 2.0}})
        for text in ("бий мою ціль?", "не бий мою ціль", "привіт", "бий мобів"):
            self.assertEqual(heard(text, 7, names, [9]), {}, text)

    def test_the_word_changes_the_target(self):
        allies = [ally(TANK, "tank", target=10), ally(DANCER), ally(ARCHER, target=11)]
        v = view(DANCER, allies, [foe(10, TANK, [TANK]), foe(11, TANK, [ARCHER])])
        self.assertEqual(choose(v).object_id, 10)
        self.assertEqual(choose(v, FightPlan(assist=1.0, follow=ARCHER)).object_id, 11)


class HandsTest(unittest.TestCase):
    """What the party play makes of the choice."""

    def test_the_hate_goes_to_another_and_the_blows_stay(self):
        s, play = make()
        s.mob(10, 40, 0)
        s.mob(11, 300, 0)
        now = time.time()
        play.listen(attack(10, ME), now)
        play.listen(attack(ME, 10), now)
        play.tick(now)
        self.assertEqual(play.fight.choice.last.object_id, 10)
        play.listen(attack(11, HEALER), now + 1)
        s.sent.clear()
        play.tick(now + 1)
        self.assertIn(packets.build_use_skill(28), s.sent)
        self.assertIn(packets.build_action(11, 0, 0, -5000), s.sent)
        play.listen(attack(11, ME), now + 2)  # it turned
        play.tick(now + 2.5)
        self.assertEqual(s.world.target_id, play.fight.choice.last.object_id)

    def two_tanks(self, mine: float, others: float):
        """Gardric (me, a paladin) and Theliand (a temple knight) of the trial B5a, their shares of HP."""
        s, play = make()
        s.char.class_id, s.char.cur_hp, s.char.max_hp = 5, 2413 * mine, 2413
        s.party.members[5] = {"name": "Theliand", "class_id": 20, "level": 48, "pos": (60, 0, -5000), "cur_hp": 2188 * others,
                              "max_hp": 2188, "cur_mp": 54, "max_mp": 675}
        s.players[5] = (60, 0)
        s.mob(10, 40, 0)
        return s, play, packets.build_use_skill(28)

    def test_the_monster_of_another_tank_is_left_to_it(self):
        """2026-12-27 10:16:33: the Lith Commander hit Theliand (1755 of 2188), Gardric (2027 of 2413) took it off."""
        s, play, hate = self.two_tanks(2027 / 2413, 1755 / 2188)
        now = time.time()
        for k in range(4):
            play.listen(attack(10, 5), now + 2 * k)
            play.tick(now + 2 * k)
        self.assertNotIn(hate, s.sent)
        play.listen(attack(10, HEALER), now + 8)  # it went for a weaker one
        play.tick(now + 8)
        self.assertIn(hate, s.sent)

    def test_a_tank_about_to_fall_is_relieved_by_a_better_one(self):
        for mine, others, takes in ((0.84, 0.25, True), (0.2, 0.25, False)):
            s, play, hate = self.two_tanks(mine, others)
            now = time.time()
            play.listen(attack(10, 5), now)
            play.tick(now)
            self.assertEqual(hate in s.sent, takes, (mine, others))

    def test_one_hate_at_a_time(self):
        """The other tank has just cast its hate on the monster at the healer: a moment to see it turn."""
        s, play, hate = self.two_tanks(0.84, 0.8)
        now = time.time()
        play.listen(attack(10, HEALER), now)
        play.listen(bytes([G.MAGIC_SKILL_USE]) + struct.pack("<6i", 5, 10, 28, 20, 1000, 3000), now + 0.1)
        play.tick(now + 0.2)
        self.assertNotIn(hate, s.sent)
        play.listen(attack(10, HEALER), now + 2.5)  # it did not turn
        play.tick(now + 2.5)
        self.assertIn(hate, s.sent)

    def test_a_pull_is_the_target_at_once(self):
        s, play = make(way="lead")
        s.mob(10, 40, 0)
        now = time.time()
        self.assertEqual(play.wanted(now), set())
        play.pull, play._pull_at = 10, now
        self.assertEqual(play.wanted(now + 0.05), {10})

    def test_the_reason_goes_to_the_journal(self):
        s, play = make(role="dps")
        s.mob(10, 40, 0)
        now = time.time()
        play.listen(attack(10, HEALER), now)
        play.tick(now)
        note = next(n for n in s.notes if n["kind"] == "target")
        self.assertEqual((note["target"], note["why"], note["foes"]), (10, "rescue", 1))

    def test_a_crowd_is_put_to_sleep(self):
        s, play = make(role="dps")
        s.char.skills, s.char.class_id = [{"id": 1069, "level": 1}], 12
        now = time.time()
        for oid in (10, 11, 12):
            s.mob(oid, 100 + oid, 0)
            play.listen(attack(oid, HEALER), now)
        play.tick(now)
        self.assertIn(packets.build_use_skill(1069), s.sent)

    def test_the_one_in_front_waits_for_the_dances_but_not_forever(self):
        s, play = make(way="lead")
        s.party.members[5] = {"name": "Dancer", "class_id": 34, "level": 50, "pos": (50, 0, -5000), "cur_hp": 9, "max_hp": 9,
                              "cur_mp": 400, "max_mp": 500}
        s.mob(10, 400, 0)
        now = time.time()
        play.tick(now)
        self.assertEqual(play.pull, 0, "the first round of dances first")
        s.char.buffs = [{"skill_id": 274, "duration": 118}]
        play.tick(now + 4)
        self.assertEqual(play.pull, 10)
        play.pull, s.char.buffs, s.world.target_id = 0, [], 0
        play.tick(now + 20)
        self.assertEqual(play.pull, 0)
        play.tick(now + 31)
        self.assertEqual(play.pull, 10, "it does not dance: on without")


if __name__ == "__main__":
    unittest.main()

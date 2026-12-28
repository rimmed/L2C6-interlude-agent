"""
A Blade Dancer in the party's fight, the scroll of resurrection and the prophet as the healer, against the fake
session of the party tests.

Run from ``l2_agent/``: ``python -m unittest tests.test_party_dancer``.
"""

import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent import buffsets, combat, roles
from l2_agent.equipment import Equipment
from l2_agent.mind.party_play import MANA_POTION, PartyPlay
from l2_agent.mind.tuning import DEFAULTS
from l2_client import packets
from tests.test_party_play import FakeFighter, FakeGeo, FakeSession, attack

TANK, PROPHET = 3, 2
RAISE_SCROLL = 737
DUALS, SWORD = 2582, 135
FIRE, INSPIRATION, LIGHT = 274, 272, 277


def make(mp=600, tank_at=(100, 0)):
    s = FakeSession()
    s.char.skills = [{"id": d} for d in (FIRE, INSPIRATION, LIGHT)]
    s.char.cur_mp, s.char.max_mp, s.char.buffs = mp, 600, []
    s.char.class_id, s.char.level = 34, 44
    s.char.items = [{"item_id": DUALS, "equipped": True}]
    s.knowledge = SimpleNamespace(item={DUALS: {"type": "Weapon", "weapon_type": "DUAL"},
                                        SWORD: {"type": "Weapon", "weapon_type": "SWORD"}}.get)
    s.encoder._known_skills = {FIRE, INSPIRATION, LIGHT, 223}
    s.party.members[PROPHET].update(name="Prophet", class_id=17)
    s.party.members[TANK] = {"name": "Tank", "class_id": 5, "pos": (*tank_at, -5000), "cur_hp": 900, "max_hp": 1000}
    s.players[TANK] = tank_at
    s.bag = {MANA_POTION: 5, RAISE_SCROLL: 2}
    s.items_of = lambda i: [{"object_id": i, "item_id": i}] if s.bag.get(i) else []
    fighter = FakeFighter(s)
    play = PartyPlay(s, fighter, SimpleNamespace(geomap=FakeGeo(), move_to=lambda *a, **k: True), "follow",
                     leader="Tank", role="dps", healer="Prophet", tuning=dict(DEFAULTS))
    s.mob(10, 120, 0)
    s.npcs[10].npc_id = 1
    return s, play


def danced(s):
    ids = {packets.build_use_skill(d): d for d in (FIRE, INSPIRATION, LIGHT)}
    return [ids[p] for p in s.sent if p in ids]


def cast(s, play, now, skill):
    """The server starts the dance: the cast goes on 2.6 s, then the effect is on."""
    s.world.cast_until = now + 2.6
    s.char.buffs.append({"skill_id": skill, "duration": 120})


class DanceTest(unittest.TestCase):
    def fight(self, s, play, now):
        play.listen(attack(10, TANK), now)
        play.tick(now)

    def test_dances_one_after_the_other_for_a_fight_only(self):
        s, play = make()
        now = time.time()
        play.tick(now)
        self.assertEqual(danced(s), [FIRE], "before the fight: a monster is there and the tank is ready")
        s, play = make()
        s.mobs_gone = s.npcs.pop(10)
        play.tick(now)
        self.assertEqual(danced(s), [], "nothing to fight, no dance")
        s.npcs[10] = s.mobs_gone
        self.fight(s, play, now)
        self.assertEqual(danced(s), [FIRE])
        cast(s, play, now + 0.2, FIRE)
        self.fight(s, play, now + 1.0)
        self.assertEqual(danced(s), [FIRE], "one cast at a time")
        self.fight(s, play, now + 3.0)
        self.assertEqual(danced(s), [FIRE, INSPIRATION])

    def test_again_before_it_ends(self):
        s, play = make()
        now = time.time()
        self.fight(s, play, now)
        cast(s, play, now + 0.2, FIRE)
        s.char.cur_mp = 200  # enough for Fire alone
        self.fight(s, play, now + 60)
        self.assertEqual(danced(s), [FIRE])
        self.fight(s, play, now + 112)
        self.assertEqual(danced(s), [FIRE, FIRE])

    def test_a_singer_sings_with_a_sword_and_a_dancer_does_not_dance_with_one(self):
        now = time.time()
        s, play = make()
        s.char.items[0]["item_id"] = SWORD
        self.fight(s, play, now)
        self.assertEqual(danced(s), [])
        hunter, earth = 269, 264
        s, play = make()
        s.char.items[0]["item_id"], s.char.skills = SWORD, [{"id": hunter}, {"id": earth}]
        self.fight(s, play, now)
        self.assertIn(packets.build_use_skill(hunter), s.sent)

    def test_the_dances_suit_who_is_near(self):
        now = time.time()
        s, play = make()
        s.char.skills.append({"id": 273})
        s.party.members[TANK]["class_id"] = 12  # a sorcerer instead of the tank
        play.listen(attack(10, TANK), now)
        play.preparation.dance(now, True)
        self.assertEqual(danced(s), [])
        self.assertIn(packets.build_use_skill(273), s.sent)

    def test_not_without_a_fighter_near(self):
        s, play = make(tank_at=(900, 0))
        now = time.time()
        self.fight(s, play, now)
        self.assertEqual(danced(s), [])

    def test_a_mana_potion_when_the_mp_is_low(self):
        s, play = make(mp=40)
        now = time.time()
        self.fight(s, play, now)
        self.assertEqual(danced(s), [])
        self.assertEqual(s.sent.count(packets.build_use_item(MANA_POTION)), 1)

    def test_the_model_does_not_dance_by_itself(self):
        s, play = make()
        play._mp_budget()
        self.assertEqual(s.encoder.excluded_skills & {FIRE, INSPIRATION, LIGHT, 223}, {FIRE, INSPIRATION, LIGHT})


class FocusTest(unittest.TestCase):
    def test_monsters_on_the_tank_are_no_alarm_and_its_target_comes_first(self):
        s, play = make()
        s.mob(11, 150, 0)
        now = time.time()
        s.player_targets = {TANK: (11, now)}
        self.assertEqual(play.wanted(now), set(), "the tank only looks at it: not hit yet")
        play.listen(attack(10, TANK), now)
        play.listen(attack(11, TANK), now)
        self.assertEqual(play.threats(now), [])
        self.assertEqual(play.wanted(now), {11})
        play.listen(attack(10, PROPHET), now)
        self.assertEqual(play.threats(now), [], "one on the prophet is the tank's to take")
        s.party.members[TANK].update(cur_mp=0, max_mp=500)
        play.listen(attack(10, PROPHET), now + 0.6)
        self.assertEqual(play.threats(now + 0.6), [10], "it has no MP left for that: ours")


class RaiseTest(unittest.TestCase):
    def test_a_fallen_healer_is_raised_after_the_fight(self):
        s, play = make()
        s.party.members[PROPHET]["cur_hp"] = 0
        now = time.time()
        play.tick(now)
        self.assertIn(packets.build_action(PROPHET, 0, 0, -5000), s.sent)
        self.assertIn(packets.build_use_item(RAISE_SCROLL), s.sent)
        play.tick(now + 5)
        self.assertEqual(s.sent.count(packets.build_use_item(RAISE_SCROLL)), 1)

    def test_a_living_prophet_raises_the_tank_itself(self):
        s, play = make()
        s.party.members[TANK]["cur_hp"] = 0
        play.tick(time.time())
        self.assertNotIn(packets.build_use_item(RAISE_SCROLL), s.sent)

    def test_any_class_with_a_scroll_raises_and_not_two_at_once(self):
        s, play = make()
        s.char.class_id, s.char.skills, s.encoder._known_skills = 12, [{"id": 1177}], {1177}  # a sorcerer
        s.bag = {3936: 1}  # the blessed one only
        s.party.members[TANK]["cur_hp"] = 0
        del s.party.members[PROPHET]
        now = time.time()
        s.party.members[9] = {"name": "Archer", "class_id": 9, "level": 46, "pos": (50, 0, -5000), "cur_hp": 1, "max_hp": 9}
        s.player_targets[9] = (TANK, now)  # it is at it already
        play.tick(now)
        self.assertNotIn(packets.build_use_item(3936), s.sent)
        play.tick(now + 30)  # nothing came of it
        self.assertIn(packets.build_use_item(3936), s.sent)

    def test_the_dead_wait_for_who_can_raise(self):
        s, _ = make()
        cfg = combat.CombatConfig()
        wait = combat.Fighter._raise_wait
        me = combat.Fighter.__new__(combat.Fighter)
        me.session, me.cfg = s, cfg
        self.assertEqual(wait(me), cfg.wait_for_raise)
        s.party.members[PROPHET]["cur_hp"] = 0
        self.assertEqual(wait(me), cfg.wait_for_raise, "the tank may raise it first")
        del s.party.members[PROPHET]
        self.assertEqual(wait(me), cfg.wait_for_scroll, "the tank may have a scroll")
        s.char.skills.append({"id": roles.RESURRECTION})
        self.assertEqual(wait(me), cfg.wait_for_raise, "the character is the healer itself")
        s.party.members[TANK]["cur_hp"] = 0
        self.assertEqual(wait(me), cfg.respawn_after)

    def test_the_lead_does_not_pull_with_a_dead_healer(self):
        s, play = make()
        play.way = "lead"
        self.assertIsNone(play.waiting.healer(time.time()))
        s.party.members[PROPHET]["cur_hp"] = 0
        self.assertEqual(play.waiting.healer(time.time()), "healer_dead")

    def test_the_lead_waits_for_its_healer_to_join(self):
        s, play = make()
        play.way = "lead"
        prophet = s.party.members.pop(PROPHET)
        s.player_info[PROPHET] = prophet  # in sight, not in the party
        self.assertEqual(play.waiting.healer(time.time()), "healer_missing")

    def test_potions_are_kept_with_a_healer_near(self):
        s, play = make()
        play.tick(time.time())
        self.assertEqual(play.fighter.cfg.potion_hp, DEFAULTS["potion_hp_healer"])
        s.party.members[PROPHET]["cur_hp"] = 0
        play.tick(time.time())
        self.assertEqual(play.fighter.cfg.potion_hp, 0.7)

    def test_a_prophet_is_a_healer(self):
        self.assertEqual(roles.role_of(17), "healer")


class KeepHittingTest(unittest.TestCase):
    def _fight(self, mob_at=(40, 0)):
        s, play = make()
        s.mob(10, *mob_at)
        s.world.target_id, s.world.target_alive = 10, lambda: True
        s.world.cast_until, s.world.last_hit_at = 0.0, 0.0
        return s, play

    def test_strikes_a_target_in_reach_that_takes_no_hit(self):
        s, play = self._fight()
        blow, now = packets.build_attack_request(10, *s.position), time.time()
        play._keep_hitting(now, {10})
        play._keep_hitting(now + 1, {10})
        self.assertEqual(s.sent.count(blow), 1)
        s.world.last_hit_at = now + 1.5
        play._keep_hitting(now + 2, {10})
        self.assertEqual(s.sent.count(blow), 1, "it is hit")

    def test_leaves_the_others_alone(self):
        for mob_at, wanted in (((40, 0), set()), ((400, 0), {10})):  # not of this fight; out of reach
            s, play = self._fight(mob_at)
            play._keep_hitting(time.time(), wanted)
            self.assertEqual(s.sent, [])



class RolesTest(unittest.TestCase):
    def test_the_table_is_the_datapack(self):
        path = Path(__file__).parents[2] / "l2jc6_skill_trees.parquet"
        if not path.exists():
            self.skipTest("no datapack tables")
        import pandas as pd

        tree = pd.read_parquet(path)
        tree = tree[tree["tree"] == "classSkillTree"]
        for skill, classes in roles.LEARNT.items():
            rows = tree[tree["skill_id"] == skill]
            for class_id, level in rows.groupby("class_id")["get_level"].min().items():
                if class_id in classes:
                    self.assertLessEqual(classes[class_id], level)
                else:
                    self.assertEqual((skill, class_id), (roles.SPOIL, 53), "a dwarven fighter is no spoiler yet")
            self.assertTrue(set(rows["class_id"]) & set(classes))

    def test_by_level(self):
        self.assertFalse(roles.heals({"class_id": 15, "level": 19}))
        self.assertTrue(roles.heals({"class_id": 98, "level": 76}))
        self.assertFalse(roles.heals({"class_id": 12, "level": 46}), "a sorcerer keeps Heal, it is no healer")
        self.assertEqual([roles.role_of(c) for c in (17, 5, 34, 21, 55, 12)],
                         ["healer", "tank", "dps", "dps", "spoiler", "dps"])
        self.assertTrue({d for d, _, _ in buffsets.BATTLE} <= buffsets.DANCES | buffsets.SONGS)


class GearTest(unittest.TestCase):
    """The starter's things in the bag do not replace the dual swords or a full plate armor."""

    ROWS = {1: dict(type="Weapon", weapon_type="DUAL", bodypart="lrhand", stats={"pAtk": 150.0}),
            2: dict(type="Weapon", weapon_type="SWORD", bodypart="rhand", stats={"pAtk": 6.0}),
            3: dict(type="Armor", armor_type="HEAVY", bodypart="onepiece", stats={"pDef": 250.0}),
            4: dict(type="Armor", armor_type="LIGHT", bodypart="legs", stats={"pDef": 20.0})}

    def test_a_dancer_keeps_its_duals_and_its_armor(self):
        rows = {i: {"for_npc": None, "is_magic_weapon": None, "armor_type": None, **r} for i, r in self.ROWS.items()}
        items = [{"item_id": i, "object_id": i, "equipped": i in (1, 3)} for i in rows]
        session = SimpleNamespace(char=SimpleNamespace(class_id=34, skills=[{"id": FIRE}], items=items),
                                  knowledge=SimpleNamespace(item=rows.get))
        eq = Equipment(session, None, None, None)
        put_on = []
        eq.wear = lambda item, slot="": put_on.append(item["item_id"])
        eq.wear_best()
        self.assertEqual(put_on, [])

    def test_a_rogue_keeps_its_dagger(self):
        """2026-12-24: a rogue of level 32 put a Mithril Dagger away for a Squire's Sword."""
        dagger = dict(type="Weapon", weapon_type="DAGGER", bodypart="rhand", stats={"pAtk": 94.0})
        for bag, worn, wanted in (((2, 5), 5, []), ((2, 5), 2, [5]), ((2,), None, [2])):
            rows = {i: {"for_npc": None, "is_magic_weapon": None, "armor_type": None, **r} for i, r in {**self.ROWS, 5: dagger}.items()}
            items = [{"item_id": i, "object_id": i, "equipped": i == worn} for i in bag]
            session = SimpleNamespace(char=SimpleNamespace(class_id=7, skills=[{"id": 209}], items=items),
                                      knowledge=SimpleNamespace(item=rows.get))
            eq = Equipment(session, None, None, None)
            put_on = []
            eq.wear = lambda item, slot="": put_on.append(item["item_id"])
            eq.wear_best()
            self.assertEqual(put_on, wanted)


class AskHealTest(unittest.TestCase):
    def test_asks_once_in_a_while(self):
        s, play = make()
        said = []
        play.say = said.append
        s.char.cur_hp = 200
        now = time.time()
        play._ask_for_heal(now)
        play._ask_for_heal(now + 10)
        self.assertEqual(len(said), 1)


if __name__ == "__main__":
    unittest.main()

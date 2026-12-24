"""
A Blade Dancer in the party's fight, the scroll of resurrection and the prophet as the healer, against the fake
session of the party tests.

Run from ``l2_agent/``: ``python -m unittest tests.test_party_dancer``.
"""

import struct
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
    s.char.class_id = 34
    s.char.items = [{"item_id": DUALS, "equipped": True}]
    s.knowledge = SimpleNamespace(item={DUALS: {"type": "Weapon", "weapon_type": "DUAL"},
                                        SWORD: {"type": "Weapon", "weapon_type": "SWORD"}}.get)
    s.encoder._known_skills = {FIRE, INSPIRATION, LIGHT, 223}
    s.party.members[PROPHET].update(name="Prophet", class_id=17)
    s.party.members[TANK] = {"name": "Tank", "class_id": 5, "pos": (*tank_at, -5000), "cur_hp": 900, "max_hp": 1000}
    s.players[TANK] = tank_at
    s.bag = {MANA_POTION: 5, RAISE_SCROLL: 2}
    s.items_of = lambda i: [{"object_id": i, "item_id": i}] if s.bag.get(i) else []
    fighter = FakeFighter()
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

    def test_dances_one_after_the_other_in_a_fight_only(self):
        s, play = make()
        now = time.time()
        play.tick(now)
        self.assertEqual(danced(s), [], "no fight, no dance")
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
        play._dance(now, True)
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
        self.assertEqual(play.threats(now), [10], "a monster on the prophet is")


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
        me = SimpleNamespace(session=s, cfg=cfg)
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
        self.assertTrue(play._healer_ready())
        s.party.members[PROPHET]["cur_hp"] = 0
        self.assertFalse(play._healer_ready())

    def test_the_lead_waits_for_its_healer_to_join(self):
        s, play = make()
        play.way = "lead"
        prophet = s.party.members.pop(PROPHET)
        s.player_info[PROPHET] = prophet  # in sight, not in the party
        self.assertFalse(play._healer_ready())

    def test_potions_are_kept_with_a_healer_near(self):
        s, play = make()
        play.tick(time.time())
        self.assertEqual(play.fighter.cfg.potion_hp, DEFAULTS["potion_hp_healer"])
        s.party.members[PROPHET]["cur_hp"] = 0
        play.tick(time.time())
        self.assertEqual(play.fighter.cfg.potion_hp, 0.7)

    def test_a_prophet_is_a_healer(self):
        self.assertEqual(roles.role_of(17), "healer")


class WalkRoundTest(unittest.TestCase):
    """The server walks an attacker straight into a pillar: after a while without a hit it goes to the tank."""

    def _stuck(self, tank_at=(200, 0)):
        s, play = make(tank_at=tank_at)
        walks = []
        play.nav.move_to = lambda *a, **k: walks.append(a[0]) or True
        s.world.target_id, s.world.target_alive = 10, lambda: True
        s.world.cast_until, s.world.last_hit_at = 0.0, 0.0
        s.player_targets[TANK] = (10, time.time())
        return s, play, walks

    def test_walks_to_the_tank_after_standing(self):
        s, play, walks = self._stuck()
        now = time.time()
        self.assertFalse(play._walk_round(now, lambda: False))
        self.assertFalse(play._walk_round(now + 2, lambda: False))
        self.assertTrue(play._walk_round(now + 3.5, lambda: False))
        self.assertEqual((walks[0].x, walks[0].y), (200, 0))
        self.assertFalse(play._walk_round(now + 4, lambda: False), "not again at once")

    def test_not_when_it_hits_moves_or_stands_by_the_tank(self):
        now = time.time()
        s, play, walks = self._stuck()
        play._walk_round(now, lambda: False)
        s.world.last_hit_at = now + 2
        play._walk_round(now + 3.5, lambda: False)
        s, play, walks2 = self._stuck()
        play._walk_round(now, lambda: False)
        s.position = (60, 0, -5000)
        play._walk_round(now + 3.5, lambda: False)
        s, play, walks3 = self._stuck(tank_at=(40, 0))
        play._walk_round(now, lambda: False)
        play._walk_round(now + 3.5, lambda: False)
        s, play, walks4 = self._stuck()
        s.player_targets[TANK] = (11, now)  # it fights another one
        play._walk_round(now, lambda: False)
        play._walk_round(now + 3.5, lambda: False)
        s, play, walks5 = self._stuck()
        s.world.target_id = 0  # stood idle before the fight, then danced
        play._walk_round(now, lambda: False)
        s.world.target_id = 10
        play._walk_round(now + 60, lambda: False)
        s.world.cast_until = now + 64
        play._walk_round(now + 63.5, lambda: False)
        play._walk_round(now + 65, lambda: False)
        self.assertEqual(walks + walks2 + walks3 + walks4 + walks5, [])


class WalkUpTest(unittest.TestCase):
    """An attack order ends at the first corner; whoever stands before a target out of reach walks to it."""

    def _halted(self, way="lead", mob_at=(500, 0), seconds=2.0, **char):
        s, play = make()
        play.way = way
        vars(s.char).update(char)
        s.mob(10, *mob_at)
        s.world.target_id, s.world.target_alive = 10, lambda: True
        s.world.cast_until, s.world.last_hit_at = 0.0, 0.0
        walks, now = [], time.time()
        play.nav.move_to = lambda *a, **k: walks.append((a[0].x, a[0].y)) or True
        play._walk_up(now, {10}, lambda: False)
        self.assertEqual(walks, [])
        play._walk_up(now + seconds, {10}, lambda: False)
        return s, play, walks, now

    def test_the_leader_and_a_follower_walk_to_it(self):
        for way in ("lead", "follow"):
            s, play, walks, now = self._halted(way)
            self.assertEqual(walks, [(500, 0)])
            self.assertEqual(s.sent[-1], packets.build_attack_request(10, *s.position))
            self.assertFalse(play._walk_up(now + 2.5, {10}, lambda: False), "not again at once")

    def test_not_too_early_nor_in_reach_nor_from_afar(self):
        self.assertEqual(self._halted(seconds=1.0)[2], [])
        self.assertEqual(self._halted(mob_at=(50, 0))[2], [])
        self.assertEqual(self._halted(class_id=12)[2], [], "a sorcerer stands where it is")

    def test_not_while_it_walks_or_a_monster_of_others(self):
        s, play, walks, now = self._halted(seconds=0.1)
        s.motion = SimpleNamespace(arrived=lambda at: False)
        play._walk_up(now + 5, {10}, lambda: False)
        s.motion = None
        play._walk_up(now + 9, set(), lambda: False)
        self.assertEqual(walks, [])


class PlaceTest(unittest.TestCase):
    """The radar follows the monsters of the fight by the blows."""

    @staticmethod
    def _blow(attacker, target, at, to, further=()):
        return bytes([packets.GameServerPacket.ATTACK]) + struct.pack("<iiiB", attacker, target, 30, 0) \
            + struct.pack("<iii", *at) + struct.pack("<H", len(further)) \
            + b"".join(struct.pack("<iiB", o, 30, 0) for o in further) + struct.pack("<iii", *to)

    def test_a_blow_tells_where_the_monster_is(self):
        s, play = make()
        s.mob(10, 900, 0)
        s.mob(11, 900, 0, hidden=True)
        play.listen(self._blow(10, TANK, (30, 5, -4990), (0, 0, -5000)), time.time())
        entry = s.char.radar.entries[10]
        self.assertEqual((entry["x"], entry["y"], entry["z"]), (30, 5, -4990))
        play.listen(self._blow(TANK, 10, (0, 0, -5000), (40, 6, -4990), further=(11,)), time.time())
        self.assertEqual((entry["x"], entry["y"]), (40, 6))
        play.listen(self._blow(11, TANK, (50, 7, -4990), (0, 0, -5000)), time.time())
        self.assertEqual(s.char.radar.entries[11]["x"], 50, "one kept off the radar too")

    def test_others_fights_are_left_alone(self):
        s, play = make()
        s.mob(10, 900, 0)
        play.listen(self._blow(10, 777, (30, 5, -4990), (0, 0, -5000)), time.time())
        self.assertEqual(s.char.radar.entries[10]["x"], 900)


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

    def test_says_that_it_waits_for_the_mp(self):
        s, play = make()
        said, now = [], time.time()
        play.say = said.append
        s.party.members[PROPHET].update(cur_mp=100, max_mp=1000)
        play._say_waits_for_mp(now)
        play._say_waits_for_mp(now + 30)
        self.assertEqual(len(said), 1)
        s.party.members[PROPHET].update(cur_mp=900)
        play._say_waits_for_mp(now + 200)
        self.assertEqual(len(said), 1)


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
        eq = Equipment.__new__(Equipment)
        eq._held = 0
        eq.session = SimpleNamespace(char=SimpleNamespace(class_id=34, skills=[{"id": FIRE}], items=items),
                                     knowledge=SimpleNamespace(item=rows.get))
        put_on = []
        eq.wear = lambda item, slot="": put_on.append(item["item_id"])
        eq.wear_best()
        self.assertEqual(put_on, [])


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

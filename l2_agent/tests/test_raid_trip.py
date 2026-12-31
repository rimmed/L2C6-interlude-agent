"""
The trip to a raid boss: the book, the forecast, the worth of the drop, the permit, the parts in the fight and its steps.

Run from ``l2_agent/``: ``python -m unittest tests.test_raid_trip``.
"""

import re
import struct
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from l2_agent.approach import Approach
from l2_agent.combat import by_raid, raid_spots
from l2_agent.knowledge import Point
from l2_agent.mind.directives import parse_command
from l2_agent.mind.healer import BATTLE_HEAL, HEAL, HealerPlay
from l2_agent.mind.party_play import AGGRESSION, PartyPlay
from l2_agent.mind.tuning import DEFAULTS
from l2_agent.raid.book import boss, bosses, kind
from l2_agent.raid.permit import CURSE, LASTS_S, RaidPermit, forbidden
from l2_agent.raid.play import CAMP, LEFT_S, READY_S, SEE_S, TRIES
from l2_agent.raid.prize import RaidPrize, left_of_drop
from l2_agent.raid.forecast import RaidForecast
from l2_agent.tactics.facts.party import PartyProfile
from l2_agent.testing.books import books_for_module
from l2_agent.testing.raid_table import WEAPON, forecast
from l2_agent.testing.tactic_table import seats
from l2_client import packets
from l2_client.packets import GameServerPacket as G
from l2_client.tools.data import npc_data, skill_data

from tests.test_party_play import ME, FakeFighter, FakeSession, FakeGeo, attack
from tests.test_raid import SPAWN_SQL

#: Greyclaw Kutus (level 23), its two kinds of guards
KUTUS, GUARD, PAWN = 25001, 25002, 25003
KNIGHT, CLERIC, WARRIOR, ROGUE = 4, 15, 1, 7
BOSS, G1, G2 = 100, 101, 102
CLERIC_ID, WARRIOR_ID, ROGUE_ID, KNIGHT_ID = 2, 3, 4, 5


def cast(caster: int, target: int, skill: int) -> bytes:
    """A MagicSkillUse packet as parse_magic_skill_use reads it."""
    return bytes([G.MAGIC_SKILL_USE]) + struct.pack("<iiiiii", caster, target, skill, 1, 1000, 0) + struct.pack("<iii", 0, 0, 0) \
        + struct.pack("<iiii", 0, 0, 0, 0)


def setUpModule():
    books_for_module()


class BookTest(unittest.TestCase):
    def test_a_boss(self):
        b = boss(KUTUS)
        self.assertEqual((b.name, b.level, b.spot), ("Greyclaw Kutus", 23, Point(-54416, 146480, -2887)))
        self.assertEqual({g.npc_id: n for g, n in b.guards}, {GUARD: 3, PAWN: 1})
        self.assertEqual(b.respawn, (43200, 216000))
        self.assertAlmostEqual(sum(d.chance for d in b.drops if d.item_id in (69, 125, 126, 128)), 0.165, 2)
        self.assertIsNone(boss(GUARD))
        self.assertEqual(kind(GUARD).level, 22)

    @unittest.skipUnless(SPAWN_SQL.is_file(), "no server in this checkout")
    def test_the_hp_is_the_servers(self):
        rows = re.findall(r"^\((\d+),(?:-?\d+,){6}(\d+),\d+\)", SPAWN_SQL.read_text(encoding="utf-8"), re.MULTILINE)
        self.assertGreater(len(rows), 150)
        wrong = [i for i, hp in rows if int(i) < 29000 and abs(boss(int(i)).kind.hp - int(hp)) > 2]
        self.assertEqual(wrong, [])

    def test_every_guard_is_forbidden_too(self):
        npc_data.load_npc_names()
        for b in map(boss, bosses()):
            for i in b.ids:
                self.assertTrue(npc_data.is_raid(i), i)


class ForecastTest(unittest.TestCase):
    def test_the_measured_trip(self):
        """2026-12-31: 848 s and 22,100 damage to the tank, two of the shooters with daggers."""
        line = "Human Knight + Cleric + Elven Oracle + Warrior + Warrior + Rogue + Rogue + Assassin + Elven Scout"
        f = RaidForecast.of(PartyProfile.of(seats(line, 28, WEAPON)), boss(KUTUS))
        self.assertTrue(f.fits)
        self.assertTrue(650 <= f.fight_s <= 900, f)
        self.assertTrue(20000 <= f.damage <= 27000, f)

    def test_one_party_takes_most_bosses_of_the_twenties(self):
        """The user, 2026-12-31: one party is enough for most of them."""
        young = [boss(i) for i in bosses(20, 29)]
        fit = [b.name for b in young if forecast(b).fits]
        self.assertIn("Greyclaw Kutus", fit)
        self.assertGreater(len(fit), len(young) / 2)

    def test_more_people_and_potions_help(self):
        b = boss(KUTUS)
        self.assertLess(forecast(b, parties=2).strain, forecast(b).strain)
        self.assertLess(forecast(b).strain, forecast(b, potion=0.0).strain)
        self.assertLess(forecast(b, parties=2).fight_s, forecast(b).fight_s)


    def test_the_second_time_only_what_is_left(self):
        party, b = PartyProfile.of(seats("Human Knight + Cleric + Elven Oracle + Warrior + Rogue", 28, WEAPON)), boss(KUTUS)
        whole, rest = RaidForecast.of(party, b), RaidForecast.of(party, b, left=0.25)
        self.assertLess(rest.fight_s, whole.fight_s / 2)
        self.assertLess(rest.strain, whole.strain)


class PrizeTest(unittest.TestCase):
    ROWS = {69: {"name": "Bastard Sword", "type": "Weapon"}, 956: {"name": "Scroll", "type": "EtcItem"}}

    def prize(self, better=0.0):
        return RaidPrize(SimpleNamespace(item=self.ROWS.get), SimpleNamespace(value=lambda i: 1000.0 if i in self.ROWS else 0.0),
                         SimpleNamespace(better=lambda row: better))

    def test_the_chance_falls_with_the_level(self):
        self.assertEqual([round(left_of_drop(a), 2) for a in (-3, 5, 8, 10, 20)], [1.0, 1.0, 0.46, 0.1, 0.1])

    def test_a_sword_to_wear_is_worth_more(self):
        b = boss(KUTUS)
        sold, worn = self.prize().worth(b, 28, 9), self.prize(better=0.5).worth(b, 28, 9)
        self.assertGreater(worn, sold)
        self.assertGreater(sold, self.prize().worth(b, 31, 9))
        self.assertTrue(next(p for p in self.prize(better=0.5).items(b, 28) if p.item_id == 69).wears)


class PermitTest(unittest.TestCase):
    def setUp(self):
        npc_data.load_npc_names()
        self.s = FakeSession()
        self.s.char.level = 28

    def test_that_boss_alone_and_only_for_a_while(self):
        s, permit = self.s, RaidPermit.of(self.s)
        s.mob(BOSS, 300, 0)
        s.char.radar.entries[BOSS]["npc_id"] = KUTUS
        self.assertTrue(forbidden(s, KUTUS))
        self.assertEqual(len(raid_spots(s)), 1)
        self.assertTrue(permit.give(boss(KUTUS)))
        self.assertFalse(forbidden(s, KUTUS) or forbidden(s, GUARD))
        self.assertTrue(forbidden(s, 25004))
        self.assertEqual(raid_spots(s), [])
        self.assertFalse(by_raid(s, s.char.radar.entries[BOSS], []))
        self.assertEqual(s.encoder.raid_allowed, boss(KUTUS).ids)
        permit.give(boss(KUTUS), time.time() - LASTS_S - 1)
        self.assertTrue(forbidden(s, KUTUS))
        self.assertEqual(s.encoder.raid_allowed, frozenset())

    def test_the_neighbours_count(self):
        """Zombie Lord Crowl stands among six Veelan Bugbear Warriors, back after 30 s: too much for one party."""
        party = PartyProfile.of(seats("Human Knight + Cleric + Elven Oracle + Warrior + Warrior + Rogue + Rogue + Assassin + Elven Scout",
                                      29, WEAPON))
        alone, among = (RaidForecast.of(party, boss(25149), strangers=n) for n in (0, 6))
        self.assertTrue(alone.fits)
        self.assertFalse(among.fits)
        self.assertGreater(among.fight_s, alone.fight_s)

    def test_not_under_the_curse(self):
        self.s.char.level = 23 + CURSE + 1
        self.assertFalse(RaidPermit.of(self.s).give(boss(KUTUS)))
        self.assertTrue(forbidden(self.s, KUTUS))


class Trip(unittest.TestCase):
    """A party of five before Kutus, seen by one of them."""

    MEMBERS = {CLERIC_ID: ("Cleric", CLERIC), WARRIOR_ID: ("Warrior", WARRIOR), ROGUE_ID: ("Rogue", ROGUE), KNIGHT_ID: ("Knight", KNIGHT)}

    def make(self, class_id, name, role, way="follow", at=CAMP):
        npc_data.load_npc_names()
        s = self.s = FakeSession()
        spot = boss(KUTUS).spot
        s.char.class_id, s.char.level, s.char.name = class_id, 28, "Me"
        s.position = (spot.x - int(at), spot.y, spot.z)
        s.party.members = {o: {"name": n, "class_id": c, "level": 28, "pos": s.position, "cur_hp": 1000, "max_hp": 1000,
                               "cur_mp": 400, "max_mp": 400} for o, (n, c) in self.MEMBERS.items() if n != name}
        s.players = {o: s.position[:2] for o in s.party.members}
        s.chat, self.said, self.walks = [], [], []
        s.world.last_hit_at, s.world.teleports = 0.0, 0
        fighter = FakeFighter(s)
        fighter.cfg.potion_hp = 0.7
        nav = SimpleNamespace(geomap=FakeGeo(), move_to=lambda goal, **k: self.walks.append(goal) or True)
        cls = HealerPlay if role == "healer" else PartyPlay
        self.play = cls(s, fighter, nav, way=way, leader="Knight", role=role, tuning=dict(DEFAULTS), raid=KUTUS)
        self.play.say = lambda text, holds=None: self.said.append(text)
        self.raid = self.play.raid
        self.raid.forecast = lambda: SimpleNamespace(fits=True, fight_s=240.0, strain=0.8)
        return s

    def stands(self, oid, npc_id, dx=0):
        spot = boss(KUTUS).spot
        self.s.mob(oid, spot.x + dx, spot.y, spot.z)
        self.s.npcs[oid].npc_id = npc_id
        self.s.char.radar.entries[oid].update(object_id=oid, npc_id=npc_id, level=23)

    def raid_there(self):
        self.stands(BOSS, KUTUS)
        self.stands(G1, GUARD, 100)
        self.stands(G2, GUARD, 200)

    def says(self, name, text, now):
        self.s.chat.append({"time": now, "own": False, "channel": "party", "name": name, "text": text})

    def begun(self, now, holder):
        """The tank struck the boss and has it."""
        self.play.listen(attack(holder, BOSS), now)
        self.play.listen(attack(BOSS, holder), now)


class TankTest(Trip):
    def tank(self, **more):
        s = self.make(KNIGHT, "Knight", "tank", way="lead", **more)
        s.char.skills = [{"id": AGGRESSION, "level": 1}]
        return s

    def test_to_the_camp_with_the_others(self):
        s, now = self.tank(at=4000), time.time()
        self.assertTrue(self.raid.tick(now))
        self.assertEqual(self.walks, [boss(KUTUS).spot])
        self.assertIn("Greyclaw Kutus", self.said[0])
        far = (s.position[0] - 2000, s.position[1])
        s.players[WARRIOR_ID] = far
        self.assertFalse(self.raid.tick(now))
        self.assertEqual(len(self.walks), 1, "waits for who is behind")

    def test_who_walks_beside_it_is_not_behind(self):
        """Trial of 2026-12-31: all went to a place 2491 ahead, the leader waited for them 13 minutes."""
        s, now = self.tank(at=4000), time.time()
        s.players[WARRIOR_ID] = (s.position[0] + 2491, s.position[1])
        s.tracker.walker = lambda oid, at: (s.position[0] + 60, s.position[1], s.position[2]) if oid == WARRIOR_ID else None
        self.assertTrue(self.raid.tick(now))
        self.assertEqual(len(self.walks), 1)

    def test_it_stops_at_the_camp(self):
        """Trial of 2026-12-31: the walk went on at the server, the party camped at 250."""
        s = self.tank(at=CAMP + 300)
        self.raid.tick(time.time())
        self.assertEqual(self.raid.phase, "go", "not there yet")
        s.position = (boss(KUTUS).spot.x - int(CAMP) - 50, *s.position[1:])
        s.motion = SimpleNamespace(arrived=lambda now: False)
        self.raid.tick(time.time())
        self.assertEqual(self.raid.phase, "ready")
        self.assertIn(packets.build_move_to_location(*s.position, *s.position), s.sent)

    def test_no_other_monster_after_the_trip(self):
        self.tank()
        self.play.waiting.why = lambda now: None
        self.raid._over("killed", time.time())
        self.s.mob(50, self.s.position[0] + 100, self.s.position[1], self.s.position[2])
        self.play.tick(time.time())
        self.assertEqual(self.play.pull, 0)

    def test_no_boss_no_fight(self):
        self.tank()
        now = time.time()
        self.raid.tick(now)
        self.raid.tick(now + SEE_S + 1)
        self.assertEqual((self.raid.on, self.raid.why), (False, "absent"))
        self.assertIn("відбій", self.said[-1])

    def test_not_a_boss_too_strong_nor_one_far_below(self):
        self.tank()
        self.raid_there()
        self.raid.forecast = lambda: SimpleNamespace(fits=False, fight_s=float("inf"), strain=float("inf"))
        self.raid.tick(time.time())
        self.assertEqual(self.raid.why, "weak")
        s = self.tank(at=4000)
        s.party.members[ROGUE_ID]["level"] = 23 + CURSE + 1
        self.raid.tick(time.time())
        self.assertEqual(self.raid.why, "curse")

    def test_it_pulls_when_all_are_ready(self):
        s, now = self.tank(), time.time()
        self.raid_there()
        s.party.members[CLERIC_ID]["cur_mp"] = 100
        self.raid.tick(now)
        self.raid.tick(now + READY_S + 1)
        self.assertEqual((self.raid.phase, s.world.target_id), ("ready", 0), "the healer has no MP yet")
        s.party.members[CLERIC_ID]["cur_mp"] = 400
        self.raid.tick(now + 10)
        self.raid.tick(now + 10 + READY_S + 1)
        self.assertEqual((self.raid.phase, s.world.target_id), ("fight", BOSS))
        self.assertFalse(forbidden(s, KUTUS))

    def test_it_waits_for_the_buffs(self):
        s, now = self.tank(), time.time()
        self.raid_there()
        self.raid.tick(now)
        self.play.listen(cast(CLERIC_ID, WARRIOR_ID, 1068), now + READY_S)
        self.raid.tick(now + READY_S + 1)
        self.assertEqual(self.raid.phase, "ready")
        self.raid.tick(now + 2 * READY_S + 1)
        self.assertEqual(self.raid.phase, "fight")

    def test_the_whole_tick_holds_the_boss(self):
        s, now = self.tank(), time.time()
        self.raid_there()
        s.position = (boss(KUTUS).spot.x - 50, *s.position[1:])
        self.begun(now, ME)
        self.play.tick(now)
        self.play.tick(now + 1)
        self.assertEqual(self.raid.phase, "fight")
        self.assertEqual(self.play.wanted(now + 1), {BOSS})
        self.assertIn(packets.build_use_skill(AGGRESSION), s.sent)
        self.assertGreater(self.play.fighter.ticks, 0)

    def test_the_drop(self):
        s, now = self.tank(), time.time()
        self.raid_there()
        self.begun(now, ME)
        self.raid.tick(now)
        s.npcs[BOSS].dead = True
        s.world.pending_loot = [{"object_id": 900, "dropper_id": BOSS, "x": 0, "y": 0, "mine": False}]
        self.raid.tick(now + 1)
        self.assertEqual((self.raid.phase, s.world.pending_loot[0]["mine"]), ("loot", True))
        self.assertTrue(forbidden(s, KUTUS))
        s.world.pending_loot = []
        self.raid.tick(now + 10)
        self.assertEqual((self.raid.on, self.raid.why), (False, "killed"))
        end = s.notes[-1]
        self.assertEqual((end["kind"], end["phase"], end["deaths"]), ("raid", "over", 0))


class FighterTest(Trip):
    def setUp(self):
        self.make(WARRIOR, "Warrior", "dps")
        self.raid_there()

    def test_holds_its_blows_until_the_tank_has_it(self):
        now = time.time()
        self.play.listen(attack(KNIGHT_ID, BOSS), now)
        self.assertTrue(self.raid.tick(now))
        self.assertTrue(self.raid.tick(now + 4), "the boss is on nobody yet")
        self.play.listen(attack(BOSS, KNIGHT_ID), now + 5)
        self.assertFalse(self.raid.tick(now + 5))
        self.assertEqual(self.play._focus[0], G1, "the guard nearest to the boss")
        self.assertEqual(self.play.wanted(now + 5), {G1})

    def test_the_guard_the_others_hit_then_the_boss(self):
        now = time.time()
        self.begun(now, KNIGHT_ID)
        self.raid.tick(now)
        self.play.listen(attack(ROGUE_ID, G2), now + 4)
        self.raid.tick(now + 4)
        self.assertEqual(self.play._focus[0], G2)
        self.play.listen(attack(G1, CLERIC_ID), now + 5)
        self.raid.tick(now + 5)
        self.assertEqual(self.play._focus[0], G1, "that one is on the healer")
        self.s.npcs[G1].dead = self.s.npcs[G2].dead = True
        self.raid.tick(now + 6)
        self.assertEqual(self.play._focus[0], BOSS)

    def test_rooted_it_strikes_what_is_beside_it(self):
        now = time.time()
        self.begun(now, KNIGHT_ID)
        self.play.fighter.approach.rooted = lambda: True
        spot = boss(KUTUS).spot
        self.s.position = (spot.x + 210, spot.y, spot.z)
        self.raid.tick(now)
        self.play.listen(attack(ROGUE_ID, G1), now + 4)
        self.raid.tick(now + 4)
        self.assertEqual(self.play._focus[0], G2)
        self.s.position = (spot.x - 500, spot.y, spot.z)
        self.raid.tick(now + 5)
        self.assertEqual(self.play._focus[0], BOSS, "nothing beside it")

    def test_the_strangers_first(self):
        """Trial of 2026-12-31: six monsters of the neighbourhood hit the tank for two minutes, nobody hit them."""
        now = time.time()
        self.begun(now, KNIGHT_ID)
        self.raid.tick(now)
        self.stands(60, 20402, 300)
        self.raid.tick(now + 4)
        self.assertEqual(self.play._focus[0], G1, "that one leaves us alone")
        self.play.listen(attack(60, KNIGHT_ID), now + 5)
        self.raid.tick(now + 5)
        self.assertEqual(self.play._focus[0], 60)

    def test_an_archer_keeps_its_mp_for_the_shots(self):
        skill_data.load_skill_data("")
        now, approach = time.time(), self.play.fighter.approach
        approach.melee, approach.spells = False, False
        self.s.char.buffs = [{"skill_id": 256}, {"skill_id": 1068}]
        self.begun(now, KNIGHT_ID)
        self.raid.tick(now)
        self.raid.tick(now + 4)
        self.assertEqual(self.s.sent.count(packets.build_use_skill(256)), 1, "Accuracy goes off, once")
        self.assertNotIn(packets.build_use_skill(1068), self.s.sent)

    def test_back_before_the_mp_is_gone(self):
        now = time.time()
        self.begun(now, KNIGHT_ID)
        entry = self.s.char.radar.entries[BOSS]
        entry.update(cur_hp=1000, max_hp=1000)
        self.raid.tick(now)
        healer = self.s.party.members[CLERIC_ID]
        for t, mp, hp, phase in ((30, 250, 990, "fight"), (60, 160, 980, "fight"), (80, 100, 970, "retreat")):
            healer["cur_mp"], entry["cur_hp"] = mp, hp
            self.play.listen(attack(BOSS, KNIGHT_ID), now + t)
            self.raid.tick(now + t)
            self.assertEqual(self.raid.phase, phase, t)

    def test_on_with_little_mp_when_the_boss_is_nearly_down(self):
        now = time.time()
        self.begun(now, KNIGHT_ID)
        self.s.char.radar.entries[BOSS].update(cur_hp=1000, max_hp=1000)
        self.raid.tick(now)
        self.s.party.members[CLERIC_ID]["cur_mp"] = 100
        self.s.char.radar.entries[BOSS]["cur_hp"] = 200
        self.play.listen(attack(BOSS, KNIGHT_ID), now + 300)
        self.raid.tick(now + 300)
        self.assertEqual(self.raid.phase, "fight")

    def test_back_without_the_tank(self):
        now = time.time()
        self.begun(now, KNIGHT_ID)
        self.raid.tick(now)
        self.s.party.members[KNIGHT_ID]["cur_hp"] = 0
        self.raid.tick(now + 4)
        self.assertEqual(self.raid.phase, "retreat")
        self.assertIn("відходимо!", self.said)
        self.assertTrue(forbidden(self.s, KUTUS))
        self.assertGreater(self.walks[-1].distance(boss(KUTUS).spot.x, boss(KUTUS).spot.y), 2000)

    def test_back_on_the_word_of_a_member_only(self):
        now = time.time()
        self.begun(now, KNIGHT_ID)
        self.raid.tick(now)
        self.says("Stranger", "відходимо!", now + 4)
        self.raid.tick(now + 4)
        self.assertEqual(self.raid.phase, "fight")
        self.says("Rogue", "Відходимо!", now + 5)
        self.raid.tick(now + 5)
        self.assertEqual((self.raid.phase, self.said), ("retreat", []), "not said again")

    def test_off_on_the_word_of_the_leader(self):
        now = time.time() + 1
        self.says("Rogue", "відбій", now)
        self.raid.tick(now)
        self.assertTrue(self.raid.on)
        self.says("Knight", "відбій, Greyclaw Kutus нема", now + 1)
        self.raid.tick(now + 1)
        self.assertFalse(self.raid.on)

    def test_a_new_play_goes_on_with_the_trip(self):
        other = PartyPlay(self.s, self.play.fighter, self.play.nav, way="follow", leader="Knight", role="dps",
                          tuning=dict(DEFAULTS), raid=KUTUS)
        self.assertIs(other.raid, self.raid)
        self.assertIs(self.raid.play, other)

    def test_nobody_begins_with_a_boss_without_a_trip(self):
        self.play.raid = None
        now = time.time()
        self.begun(now, KNIGHT_ID)
        self.assertEqual(self.play.wanted(now + 1), set())


class HealerTest(Trip):
    def test_the_tank_first(self):
        s, now = self.make(CLERIC, "Cleric", "healer"), time.time()
        s.char.skills = [{"id": HEAL}, {"id": BATTLE_HEAL}]
        self.raid_there()
        self.begun(now, KNIGHT_ID)
        s.party.members[KNIGHT_ID]["cur_hp"], s.party.members[ROGUE_ID]["cur_hp"] = 700, 500
        self.play.tick(now)
        self.assertEqual(self.raid.phase, "fight")
        self.assertEqual(s.world.target_id, KNIGHT_ID)
        s.party.members[ROGUE_ID]["cur_hp"] = 200
        self.play._busy_until = 0.0
        self.play.tick(now + 3)
        self.assertEqual(s.world.target_id, ROGUE_ID, "that one is dying")


    def test_sits_for_its_mp_when_the_buffs_are_given(self):
        s, now = self.make(CLERIC, "Cleric", "healer"), time.time()
        s.char.cur_mp = 0.6 * s.char.max_mp
        self.raid_there()
        self.play.tick(now)
        self.assertEqual(self.raid.phase, "ready")
        self.assertIn(packets.build_request_action_use(0), s.sent)


    def test_two_healers_share_the_work(self):
        s = self.make(CLERIC, "Cleric", "healer")
        s.char.object_id, other = CLERIC_ID, 9
        s.char.skills = [{"id": 1068}, {"id": 1040}]
        s.party.members[other] = {**s.party.members[KNIGHT_ID], "name": "Oracle", "class_id": CLERIC, "cur_mp": 400}
        s.players[other] = s.position[:2]
        now, people = time.time(), [CLERIC_ID, WARRIOR_ID, ROGUE_ID, KNIGHT_ID, other]
        others = [self.play._anothers(1068, p, now) for p in people]
        self.assertEqual({True, False}, set(others))
        self.assertFalse(any(self.play._anothers(1068, p, now + 60) for p in people), "the other one does not come")
        roles, hurt = self.raid.roles, [{"id": KNIGHT_ID, "hp": 0.7}, {"id": ROGUE_ID, "hp": 0.6}]
        self.assertEqual(roles.patients(hurt, 0.75)[0]["id"], KNIGHT_ID)
        s.char.cur_mp = 0.3 * s.char.max_mp
        self.assertEqual(roles.patients(hurt, 0.75)[0]["id"], ROGUE_ID, "the one with more MP keeps the tank")


    def test_a_buff_on_its_way_is_not_given_again(self):
        s, now = self.make(CLERIC, "Cleric", "healer"), time.time()
        s.char.object_id, other = CLERIC_ID, 9
        s.party.members[other] = {**s.party.members[KNIGHT_ID], "name": "Oracle", "class_id": CLERIC}
        s.players[other] = s.position[:2]
        mine = next(p for p in (WARRIOR_ID, ROGUE_ID, KNIGHT_ID) if not self.play._anothers(1068, p, now))
        with mock.patch.object(packets, "parse_magic_skill_use", lambda body: {"caster_id": other, "target_id": mine, "skill_id": 1068}):
            self.play.listen(bytes([G.MAGIC_SKILL_USE]), now + 1)
        self.assertTrue(self.play._anothers(1068, mine, now + 2))
        self.assertFalse(self.play._anothers(1068, mine, now + 12))


class CampTest(Trip):
    def test_not_for_ever_for_one(self):
        s, now = self.make(KNIGHT, "Knight", "tank", way="lead"), time.time()
        self.raid_there()
        self.raid.tick(now)
        s.players[ROGUE_ID] = (s.position[0] - 9000, s.position[1])
        self.raid.tick(now + 1)
        self.assertFalse(self.raid._all_ready(now + 60))
        self.raid.tick(now + 130)
        self.assertEqual(self.raid._left_out(now + 130), {ROGUE_ID})
        self.assertTrue(self.raid._all_ready(now + 130))

    def test_not_again_when_the_boss_lost_little(self):
        s, now = self.make(KNIGHT, "Knight", "tank", way="lead"), time.time()
        self.raid_there()
        s.char.radar.entries[BOSS].update(cur_hp=900, max_hp=1000)
        self.raid.tick(now)
        self.raid._to("regroup", now)
        self.raid.tick(now + 1)
        self.assertEqual(self.raid.why, "beaten")


class RegroupTest(Trip):
    def test_tries_no_more_than_twice(self):
        s = self.make(KNIGHT, "Knight", "tank", way="lead")
        self.raid_there()
        now = time.time()
        for n in range(TRIES):
            self.begun(now, ME)
            self.raid.tick(now)
            self.assertEqual(self.raid.phase, "fight", n)
            now += 1
            self.says("Rogue", "відходимо", now)
            self.raid.tick(now)
            self.assertEqual(self.raid.phase, "retreat")
            s.position = (boss(KUTUS).spot.x - 3000, *s.position[1:])
            s.players = {o: s.position[:2] for o in s.players}
            self.play.fight.seen.on_us.clear()
            self.play.fight.seen.hit.clear()
            now += 20
            self.raid.tick(now)
            self.assertEqual(self.raid.phase, "regroup")
            now += 1
            self.raid.tick(now)
        self.assertEqual((self.raid.on, self.raid.why), (False, "beaten"))

    def test_a_boss_nobody_fights_any_more(self):
        self.make(KNIGHT, "Knight", "tank", way="lead")
        self.raid_there()
        now = time.time()
        self.begun(now, ME)
        self.raid.tick(now)
        self.play.fight.seen.on_us.clear()
        self.play.fight.seen.hit.clear()
        self.raid.tick(now + LEFT_S + 5)
        self.assertEqual(self.raid.phase, "regroup")
        self.assertTrue(forbidden(self.s, KUTUS))


class HoldTest(unittest.TestCase):
    def test_rooted_out_of_reach(self):
        s = FakeSession()
        s.mob(BOSS, 150, 0)
        s.encoder._equipment = ("SWORD",)
        s.tracker.position = lambda oid, now: (*(s.char.radar.entries[oid][k] for k in "xyz"),)
        approach = Approach(s, SimpleNamespace(geomap=None))
        self.assertFalse(approach.held_off(BOSS))
        s.char.buffs = [{"skill_id": 4197, "skill_level": 2, "duration": 30}]
        self.assertTrue(approach.held_off(BOSS))
        s.char.radar.entries[BOSS]["x"] = 60
        self.assertFalse(approach.held_off(BOSS), "beside it")


class DirectiveTest(unittest.TestCase):
    def test_the_boss_is_named(self):
        for command in ({"kind": "lead", "args": {"raid": KUTUS}}, {"kind": "party_play", "args": {"leader": "A", "raid": KUTUS}}):
            self.assertEqual(parse_command({**command, "why": "raid"}).args["raid"], KUTUS)


if __name__ == "__main__":
    unittest.main()

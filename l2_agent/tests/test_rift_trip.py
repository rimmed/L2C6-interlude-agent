"""
The trip through the Dimensional Rift without a server: the forecast, the waiting room, the rooms, the raid boss, the end.

Run from ``l2_agent/``: ``python -m unittest tests.test_rift_trip``.
"""

import time
import unittest
from types import SimpleNamespace
from unittest import mock

from l2_agent.mind.directives import parse_command
from l2_agent.mind.healer import HealerPlay
from l2_agent.mind.party_play import AGGRESSION, PartyPlay
from l2_agent.mind.tuning import DEFAULTS
from l2_agent.raid.permit import forbidden
from l2_agent.rift.book import RiftBook
from l2_agent.rift.forecast import LOW, RiftForecast
from l2_agent.rift.play import AGAIN_S, BACK_S, EARTHQUAKE, PATIENCE_S, READY_S
from l2_agent.tactics.facts.party import PartyProfile, Seat
from l2_agent.testing.books import books_for_module
from l2_client.tools.data import npc_data

from tests.test_party_play import ME, FakeFighter, FakeGeo, FakeSession, attack

KNIGHT, CLERIC, WARRIOR, ROGUE, WIZARD = 4, 15, 1, 7, 11
CLERIC_ID, WARRIOR_ID, ROGUE_ID, KNIGHT_ID = 2, 3, 4, 5
BOSS = 100


def setUpModule():
    books_for_module()


def cast_of(classes, level):
    book = RiftBook()
    return RiftForecast.of(PartyProfile.of([Seat(c, level) for c in classes]), book.tier(level), book)


class ForecastTest(unittest.TestCase):
    NINE = (KNIGHT, CLERIC, CLERIC, ROGUE, ROGUE, WARRIOR, WARRIOR, 56, WIZARD)

    def test_every_room_but_the_boss(self):
        f = cast_of(self.NINE, 33)
        self.assertEqual(sorted(f.waves), list(range(1, 9)))
        self.assertEqual(f.boss_time_s, 720.0)

    def test_nine_go_five_of_the_lowest_level_do_not(self):
        self.assertTrue(cast_of(self.NINE, 33).fits)
        self.assertFalse(cast_of(self.NINE[:1] + self.NINE[2:6], 30).fits)
        self.assertFalse(cast_of((WARRIOR, ROGUE, ROGUE, WARRIOR, WARRIOR), 30).fits, "no healer")

    def test_the_boss_is_for_the_strongest(self):
        self.assertFalse(cast_of(self.NINE, 30).takes_boss)
        self.assertLess(cast_of(self.NINE, 36).boss.fight_s, cast_of(self.NINE, 30).boss.fight_s)


class Trip(unittest.TestCase):
    """A party of four in tier 1, seen by one of them."""

    MEMBERS = {CLERIC_ID: ("Cleric", CLERIC), WARRIOR_ID: ("Warrior", WARRIOR), ROGUE_ID: ("Rogue", ROGUE), KNIGHT_ID: ("Knight", KNIGHT)}

    def make(self, name="Knight", class_id=KNIGHT, role="tank", way="lead"):
        npc_data.load_npc_names()
        self.book = RiftBook()
        s = self.s = FakeSession()
        s.char.class_id, s.char.level, s.char.name, s.char.exp = class_id, 33, "Me", 0
        s.char.skills = [{"id": AGGRESSION, "level": 1}]
        s.party.members = {o: {"name": n, "class_id": c, "level": 33, "cur_hp": 1000, "max_hp": 1000, "cur_mp": 400, "max_mp": 400}
                           for o, (n, c) in self.MEMBERS.items() if n != name}
        s.chat, self.said, self.walks = [], [], []
        s.world.last_hit_at, s.world.teleports = 0.0, 0
        fighter = FakeFighter(s)
        fighter.cfg.potion_hp = 0.7
        nav = SimpleNamespace(geomap=FakeGeo(), move_to=lambda goal, **k: self.walks.append(goal) or True)
        self.play = (HealerPlay if role == "healer" else PartyPlay)(
            s, fighter, nav, way=way, leader="Knight", role=role, tuning=dict(DEFAULTS), rift=1)
        self.play.say = lambda text, holds=None: self.said.append(text)
        self.play.waiting.why = lambda now: None
        self.gate = self.play.gate = mock.Mock(refusal="")
        self.gate.enter.return_value = self.gate.change_room.return_value = self.gate.give_up.return_value = True
        self.trip = self.play.raid
        self.now = time.time()
        self.all_at(self.book.waiting)
        return s

    def put(self, oid, at):
        self.s.party.members[oid]["pos"] = (at.x, at.y, at.z)
        self.s.players[oid] = (at.x, at.y)

    def all_at(self, at):
        self.s.position = (at.x, at.y, at.z)
        self.s.players = {}
        for oid in self.s.party.members:
            self.put(oid, at)

    def room(self, number):
        return self.book.rooms(1)[number - 1]

    def stands(self, oid, npc_id, dx=100):
        x, y, z = self.s.position
        self.s.mob(oid, x + dx, y, z)
        self.s.npcs[oid].npc_id = npc_id
        self.s.char.radar.entries[oid].update(object_id=oid, npc_id=npc_id, level=33)

    def cast(self, low=0.5, boss=False):
        return SimpleNamespace(waves={n: SimpleNamespace(low=low, seconds=40) for n in range(1, 9)}, takes_boss=boss,
                               boss=SimpleNamespace(fight_s=600.0))

    def enters(self, number, **cast):
        with mock.patch("l2_agent.rift.room.RoomFight.forecast", lambda _: self.cast(**cast)):
            self.all_at(self.room(number).at)
            return self.trip.tick(self.now)


class WaitingTest(Trip):
    def test_the_leader_enters_when_all_are_ready(self):
        self.make()
        self.s.party.members[CLERIC_ID]["cur_mp"] = 100
        self.trip.tick(self.now)
        self.trip.tick(self.now + READY_S + 1)
        self.gate.enter.assert_not_called()
        self.s.party.members[CLERIC_ID]["cur_mp"] = 400
        self.put(ROGUE_ID, self.room(5).at)
        self.trip.tick(self.now + 10)
        self.trip.tick(self.now + 20)
        self.gate.enter.assert_not_called()
        self.put(ROGUE_ID, self.book.waiting)
        self.trip.tick(self.now + 30)
        self.assertTrue(self.trip.tick(self.now + 31 + READY_S))
        self.gate.enter.assert_called_once_with(1)

    def test_a_member_does_not(self):
        self.make("Warrior", WARRIOR, "dps", "follow")
        for i in range(4):
            self.trip.tick(self.now + i * READY_S)
        self.gate.enter.assert_not_called()

    def test_why_it_is_not_let_in(self):
        for refusal, on in (("full", True), ("no fragments", False)):
            self.make()
            self.gate.enter.return_value, self.gate.refusal = False, refusal
            self.trip.tick(self.now)
            self.trip.tick(self.now + READY_S + 1)
            self.assertEqual(self.trip.on, on)
            self.assertEqual(len(self.said), 2)
            self.trip.tick(self.now + READY_S + 2)
            self.assertEqual(self.gate.enter.call_count, 1)
            self.trip.tick(self.now + READY_S + 2 + AGAIN_S)
            self.assertEqual(self.gate.enter.call_count, 2 if on else 1)

    def test_nobody_waits_for_ever(self):
        self.make()
        self.put(ROGUE_ID, self.room(5).at)
        self.trip.tick(self.now + PATIENCE_S + 1)
        self.assertEqual(self.trip.why, "late")


class RoomTest(Trip):
    def test_the_party_fights_what_is_there_but_no_chest(self):
        s = self.make()
        self.assertFalse(self.enters(5))
        self.assertTrue(self.trip.hunts and self.trip.recovers)
        self.stands(10, 18287, 60)
        self.stands(11, 21672, 150)
        for i in (1, 2):
            self.play.tick(self.now + i)
        self.assertEqual(self.play.pull, 11)
        self.assertNotIn(10, s.char.radar.entries)
        self.assertFalse(self.trip.recovers)
        self.gate.change_room.assert_not_called()

    def test_nobody_walks_through_the_walls(self):
        self.make("Warrior", WARRIOR, "dps", "follow")
        self.enters(5)
        self.put(KNIGHT_ID, self.book.waiting)
        self.assertTrue(self.trip.stays)
        self.assertIsNone(self.play.where(KNIGHT_ID))
        self.play.tick(self.now + 1)
        self.assertEqual(self.walks, [])
        self.assertFalse(self.trip.may_raise((self.book.waiting.x, self.book.waiting.y)))

    def test_a_room_too_hard_is_changed_the_last_one_left(self):
        self.make()
        self.assertTrue(self.enters(8, low=LOW - 0.1))
        self.gate.change_room.assert_called_once_with(hurried=True)
        for i, number in enumerate((1, 2), 1):
            self.now += 300
            self.enters(number)
        self.assertEqual(self.gate.change_room.call_count, 1)
        self.now += 300
        self.enters(6, low=LOW - 0.1)
        self.gate.give_up.assert_called_once_with(hurried=True)

    def test_out_when_half_are_down(self):
        self.make()
        self.enters(1)
        self.s.party.members[CLERIC_ID]["cur_hp"] = 0
        self.trip.tick(self.now + 10)
        self.gate.give_up.assert_not_called()
        self.s.party.members[WARRIOR_ID]["cur_hp"] = 0
        self.trip.tick(self.now + 20)
        self.gate.give_up.assert_called_once()
        self.assertEqual(self.trip.deaths, 2)

    def test_right_after_a_jump_nobody_is_lost(self):
        self.make()
        with mock.patch("l2_agent.rift.room.RoomFight.forecast", lambda _: self.cast()):
            self.s.position = tuple(getattr(self.room(6).at, c) for c in "xyz")  # the others still shown where they were
            self.s.players = {}
            self.trip.tick(self.now)
            self.trip.tick(self.now + 8)
            self.gate.give_up.assert_not_called()
            self.trip.tick(self.now + 20)
            self.gate.give_up.assert_called_once()

    def test_the_ground_shakes(self):
        self.make()
        self.enters(1)
        now = time.time()
        self.play.listen(bytes([EARTHQUAKE]) + bytes(20), now)
        self.assertFalse(self.trip.hunts)
        self.stands(11, 21661)
        self.play.tick(now)
        self.assertEqual(self.play.pull, 0)

    def test_back_in_the_waiting_room(self):
        self.make("Warrior", WARRIOR, "dps", "follow")
        self.enters(1)
        self.s.position = (self.book.waiting.x, self.book.waiting.y, self.book.waiting.z)  # it died, the others fight on
        self.trip.tick(self.now + 30)
        self.trip.tick(self.now + 30 + 3 * BACK_S)
        self.assertTrue(self.trip.on)
        self.now += 100
        self.enters(2)
        self.assertEqual(self.trip.rooms, [1, 2])
        self.all_at(self.book.waiting)
        self.trip.tick(self.now + 500)
        self.assertTrue(self.trip.on)
        self.trip.tick(self.now + 501 + BACK_S)
        self.assertEqual((self.trip.on, self.trip.why), (False, "done"))
        self.assertEqual(self.s.notes[-1]["rooms"], [1, 2])

    def test_a_new_play_goes_on_with_the_trip(self):
        s = self.make()
        self.enters(1)
        play = PartyPlay(s, self.play.fighter, self.play.nav, way="lead", leader="Knight", role="tank", tuning=dict(DEFAULTS), rift=1)
        self.assertIs(play.raid, self.trip)
        self.assertIs(self.trip.fight.play, play)


class BossTest(Trip):
    BOSS_ID = 25333

    def test_left_alone_by_most(self):
        self.make()
        self.assertTrue(self.enters(9))
        self.gate.change_room.assert_called_once()
        self.assertTrue(forbidden(self.s, self.BOSS_ID))

    def test_taken_by_the_strong(self):
        s = self.make()
        self.assertFalse(self.enters(9, boss=True))
        self.stands(BOSS, self.BOSS_ID)
        self.play.tick(self.now + 20)
        self.play.tick(self.now + 21)
        self.assertTrue(self.trip.fights and self.trip.holds)
        self.assertFalse(forbidden(s, self.BOSS_ID))
        self.assertEqual(self.play.wanted(self.now + 21), {BOSS})
        s.npcs[BOSS].dead = True
        self.trip.tick(self.now + 400)
        self.assertFalse(self.trip.fights)
        self.assertTrue(forbidden(s, self.BOSS_ID))
        self.gate.change_room.assert_called_once()

    def test_the_others_join_once_the_tank_has_it(self):
        s = self.make("Warrior", WARRIOR, "dps", "follow")
        self.enters(9, boss=True)
        self.stands(BOSS, self.BOSS_ID)
        self.trip.tick(self.now + 20)
        self.assertFalse(self.trip.fights)
        self.play.listen(attack(KNIGHT_ID, BOSS), self.now + 21)
        self.trip.tick(self.now + 21)
        self.assertNotEqual(self.play._focus[0], BOSS)
        self.play.listen(attack(BOSS, KNIGHT_ID), self.now + 22)
        self.trip.tick(self.now + 22)
        self.assertEqual(self.play._focus[0], BOSS)
        self.assertFalse(forbidden(s, self.BOSS_ID))

    def test_the_healer_looks_after_the_tank(self):
        self.make("Cleric", CLERIC, "healer", "follow")
        self.enters(9, boss=True)
        self.stands(BOSS, self.BOSS_ID)
        self.play.listen(attack(BOSS, KNIGHT_ID), self.now + 1)
        self.play.tick(self.now + 1)
        self.assertTrue(self.trip.fights)
        self.assertEqual(self.trip.roles.main_tank(), KNIGHT_ID)


class DirectiveTest(unittest.TestCase):
    def test_a_tier(self):
        d = parse_command({"kind": "lead", "args": {"rift": 2}, "why": "x"})
        self.assertEqual(d.args["rift"], 2)
        with self.assertRaises(ValueError):
            parse_command({"kind": "party_play", "args": {"leader": "A", "rift": 7}, "why": "x"})


if __name__ == "__main__":
    unittest.main()

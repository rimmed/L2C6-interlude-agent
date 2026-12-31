"""
The rooms of the catacombs and necropolises (``l2_agent/rooms``): the table against the datapack, the map on the geodata,
strangers, the forecast and what the keeper decides, alone and in a party.

Run from ``l2_agent/``: ``python -m unittest tests.test_rooms``.
"""

import math
import re
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent.geomap import GeoMap
from l2_agent.hunting import Hunter
from l2_agent.knowledge import DATA_DIR, Point
from l2_agent.localmap import LocalMap
from l2_agent.mind.healer import HealerPlay
from l2_agent.mind.party_play import PartyPlay
from l2_agent.mind.tuning import DEFAULTS
from l2_agent.mind.waiting import GO, STOP
from l2_agent.rooms.comfort import Comfort, Fight, Forecast, Member, Verdict
from l2_agent.rooms.keeper import HURT, HURT_STILL, NOTICE_S, WORDS, Order, RoomKeeper
from l2_agent.rooms.map import PASSAGE, RoomMap
from l2_agent.rooms.table import dungeon_at, dungeons, mob
from l2_agent.rooms.watch import RoomWatch
from l2_agent.talk.phrases import BEGIN, WAITS
from l2_agent.testing.books import books_for_module
from l2_client import packets
from tests.test_party_play import FakeFighter, FakeSession, attack

SPAWNS = Path(__file__).parents[2] / "L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data/spawns/Catacombs"
#: the place of the party on 2026-12-24, and the surface over it
BRANDED = (47357, 176952, -4976)
STRANGER, TANK = 77, 2


def setUpModule():
    books_for_module()


class TableTest(unittest.TestCase):
    def test_the_table_is_the_datapack(self):
        if not SPAWNS.exists():
            self.skipTest("no datapack")
        self.assertEqual({p.stem for p in SPAWNS.glob("*.xml")}, set(dungeons()))
        for path in SPAWNS.glob("*.xml"):
            text = path.read_text(encoding="utf-8")
            for axis in (0, 1):
                there = [int(m[axis]) for m in re.findall(r'<node x="(-?\d+)" y="(-?\d+)"', text)]
                ours = [p[axis] for s in dungeons()[path.stem].spawns for p in s.poly]
                self.assertEqual((min(ours), max(ours)), (min(there), max(there)), path.stem)

    def test_the_surface_above_is_none(self):
        self.assertEqual(dungeon_at(*BRANDED).name, "CatacombOfTheBranded")
        self.assertIsNone(dungeon_at(BRANDED[0], BRANDED[1], -3000))


class ComfortTest(unittest.TestCase):
    def test_a_wound_and_a_potion_count(self):
        npc = next(i for i in range(20000, 23000) if mob(i) is not None and mob(i).level == 42)
        fight, me = Fight(1, 0.0), [Member(1, 45, "dps", 2000, 2000)]
        for t in range(5):
            fight.note(t, 1600 - 100 * t, 2000, {5: (npc, 0.8), 6: (npc, 1.0)})
        c = Comfort()
        low = c.outlook(fight, me)[0]
        self.assertLess(c.outlook(fight, me, more=1)[0], low)
        self.assertLess(c.outlook(fight, me, lost=300)[0], low)
        self.assertGreater(c.outlook(fight, me, extra=50)[0], low)


@unittest.skipUnless((DATA_DIR / "l2jc6_geodata.parquet").exists(), "no geodata")
class RoomsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.geomap = GeoMap()
        cls.map = RoomMap.at(cls.geomap, *BRANDED)
        cls.easy = sorted((r for r in cls.map.rooms.values()), key=lambda r: r.level)[0]

    def session(self, room=None, class_id=34, party=False):
        """A character (a Bladedancer of level 49 as in the log) in a room."""
        s = FakeSession()
        c = s.char
        c.class_id, c.level, c.run_spd = class_id, 49, 130
        c.cur_hp = c.max_hp = 2600
        c.p_atk, c.p_atk_spd, c.p_def = 420, 480, 560
        s.chat, s.own_windows, s.listeners = [], set(), []
        s.items_of = lambda item: []
        s.pump = lambda t: None
        room = room or self.easy
        s.position = (room.middle.x, room.middle.y, room.middle.z)
        if party:
            s.party.leader_id = TANK
            s.party.members[TANK].update(class_id=33, level=49, cur_hp=2800, max_hp=2800, pos=s.position, name="Tank")
            s.players[TANK] = s.position[:2]
        else:
            s.party, s.players = None, {}
        s.tracker.position = lambda oid, now: next(((e["x"], e["y"], e["z"]) for e in [
            s.char.radar.entries.get(oid) or s.world._ignored_entries.get(oid)] if e), None)
        return s

    def keeper(self, s, risk=0.5):
        ground = LocalMap(s, self.geomap)
        approach = SimpleNamespace(map=ground, failed={}, interrupt=None, clear=lambda m: True,
                                   way_length=lambda m, now: ground.length_to(Point(*map(int, s.tracker.position(m, now)))))
        return RoomKeeper(s, approach, risk)

    def mobs(self, s, room, first=100):
        kind, n = room.mobs[0]
        for i in range(2):
            x, y = room.middle.x + 60 * i, room.middle.y
            s.mob(first + i, x, y, z=room.middle.z)
            s.npcs[first + i].npc_id = kind.npc_id
            s.char.radar.entries[first + i]["npc_id"] = kind.npc_id
        return first

    def other_room(self, room):
        return self.map.neighbours(room)[0][0]

    # -- the map ---------------------------------------------------------------------------------------------------

    def test_rooms_and_passages(self):
        self.assertEqual(len(self.map.rooms), 38)
        for room in self.map.rooms.values():
            self.assertEqual(self.map.room_of(room.middle.x, room.middle.y), room)
            self.assertGreater(room.count, 0)
        spots = self.map.safe_spots(self.easy.middle)
        self.assertTrue(spots)
        self.assertEqual(self.map.label(spots[0].point.x, spots[0].point.y), PASSAGE)
        self.assertTrue(self.map.safe(spots[0].point))

    def test_the_corridor_of_a_room_from_its_door(self):
        """
        Game of 2026-12-25, 18:51:21: the tank stood just inside room 7 with its eight around, no corridor was found, so
        the tactic refused; the monsters as the server's log has them.
        """
        s = self.session(class_id=33)
        s.position = (47630, 176947, -4976)
        room = self.map.room_of(*s.position[:2])
        for i, (npc, far, bearing) in enumerate(((21174, 395, 252), (21195, 851, 259), (21243, 874, 262), (21243, 968, 282),
                                                 (21195, 992, 292))):
            a = math.radians(bearing)
            s.mob(100 + i, round(48017 + far * math.sin(a)), round(176961 - far * math.cos(a)), z=-4976)
            s.npcs[100 + i].npc_id = s.char.radar.entries[100 + i]["npc_id"] = npc
        keeper = self.keeper(s)
        keeper.map = self.map
        self.assertIn("passage", [p.kind for p in keeper._ways_out(Point(*s.position))])
        self.assertIsNotNone(room)

    def test_what_a_way_leads_through(self):
        routes = self.map.routes(self.easy.middle)
        ways = self.map.ways(self.easy.middle)
        self.assertEqual(routes.keys(), ways.keys())
        for n, (way, through) in routes.items():
            self.assertAlmostEqual(way, ways[n], delta=1)
            self.assertNotIn(n, through)

    # -- strangers -------------------------------------------------------------------------------------------------

    def test_who_takes_a_room(self):
        s, now = self.session(), 1000.0
        watch, room = RoomWatch(s), self.easy
        at = (room.middle.x, room.middle.y)
        s.players[STRANGER] = at
        watch.see(self.map, now)
        self.assertFalse(watch.occupied(room, now), "may only run through")
        watch.see(self.map, now + 11)
        self.assertTrue(watch.occupied(room, now + 11))
        del s.players[STRANGER]
        watch.see(self.map, now + 60)
        self.assertTrue(watch.occupied(room, now + 60))
        self.assertFalse(watch.occupied(room, now + 72))
        s.players[STRANGER] = at
        s.players_sitting.add(STRANGER)
        watch.see(self.map, now + 200)
        self.assertTrue(watch.occupied(room, now + 200))

    def test_a_blow_takes_it_and_the_party_does_not(self):
        s, now = self.session(party=True), 1000.0
        mob_id = self.mobs(s, self.easy)
        watch = RoomWatch(s)
        watch.listen(attack(TANK, mob_id), now)
        for t in (0, 20):
            watch.see(self.map, now + t)
        self.assertFalse(watch.occupied(self.easy, now + 20))
        s.players[STRANGER] = (self.easy.middle.x, self.easy.middle.y)
        watch.listen(attack(STRANGER, mob_id), now + 21)
        watch.see(self.map, now + 21)
        self.assertTrue(watch.occupied(self.easy, now + 21))
        self.assertTrue(watch.theirs(mob_id, now + 22))

    # -- the keeper alone ------------------------------------------------------------------------------------------

    def test_alone_it_hits_the_nearest_rests_and_waits(self):
        s, now = self.session(), time.time()
        k = self.keeper(s)
        self.mobs(s, self.easy)
        self.assertTrue(k.tick(now))
        s.unnoticed = {100}  # just come into sight: another one, though 100 is nearer
        self.assertNotEqual(k.decide(now).mob, 100)
        s.unnoticed = set()
        self.assertEqual((k.decide(now).kind, k.decide(now).mob), ("hit", 100))
        s.char.cur_hp = 700
        order = k.decide(now + 1)
        self.assertEqual((order.kind, order.why), ("rest", "hp"))
        self.assertEqual(self.map.label(order.spot.x, order.spot.y), PASSAGE)
        s.char.cur_hp = 1900
        self.assertEqual(k.decide(now + 2).kind, "rest", "until it is whole")
        s.char.cur_hp = 2600
        self.assertEqual(k.decide(now + 3).kind, "hit")

    def test_the_next_room_when_ours_is_empty(self):
        s, now = self.session(), time.time()
        s.char.p_atk = 900
        k = self.keeper(s)
        k.tick(now)
        k.decide(now)
        self.assertEqual(k.room.id, self.easy.id)
        order = k.decide(now + 3)
        self.assertIn(order.kind, ("go", "wait"))
        if order.kind == "go":
            self.assertIn(order.room, k.choice)
            self.assertNotEqual(k.choice[order.room][1].verdict, Verdict.DANGEROUS)
        wish = next(n for n in k.choice if n not in (self.easy.id, order.room))
        self.assertTrue(k.wish(wish))
        self.assertEqual(k.decide(now + 4).room, wish)
        self.assertFalse(k.wish(9999))
        k.choice = {}  # looked last when it was alone
        self.assertTrue(k.wish(wish))

    def test_strangers_first_and_strangers_later(self):
        for first in (True, False):
            s, now = self.session(), time.time()
            k = self.keeper(s)
            self.mobs(s, self.easy)
            if not first:
                k.tick(now)
                k.decide(now)
            s.players[STRANGER] = (self.easy.middle.x + 200, self.easy.middle.y)
            k.watch.listen(attack(STRANGER, 100), now + 1)
            k.tick(now + 2)
            order = k.decide(now + 2)
            if first:
                self.assertNotEqual(order.room, self.easy.id)
                self.assertFalse(order.mob)
            else:
                self.assertEqual((order.kind, order.mob), ("hit", 101), "ours: we stay, and leave them theirs")
            k.listen(attack(100, s.char.object_id), now + 3)
            self.assertTrue(k.may_pull(100, now + 3), "who attacks us is fought")

    def test_the_corridor_before_death(self):
        hard = max(self.map.rooms.values(), key=lambda r: r.level * r.count)
        s, now = self.session(hard), time.time()
        k = self.keeper(s)
        self.mobs(s, hard)
        k.killed[hard.id] = {900 + i: now - hard.respawn_s[0] + 1 for i in range(4)}  # four are back in a moment
        orders = []
        for t in range(40):
            s.char.cur_hp = 2600 - 40 * t
            for m in (100, 101):
                k.listen(attack(m, s.char.object_id), now + t)
            k.tick(now + t)
            order = k.retreat(now + t, True)
            if order is not None:
                orders.append((t, order))
                break
        self.assertTrue(orders, "it stands there until it dies")
        self.assertEqual(orders[0][1].kind, "retreat")
        self.assertGreater(s.char.cur_hp / s.char.max_hp, 0.2, "early")

    def test_no_flight_that_leads_nowhere(self):
        """2026-12-24: the tank ran 3000 units with four monsters behind and died alone at the entrance."""
        hard = max(self.map.rooms.values(), key=lambda r: r.level * r.count)
        for hp, rooted in ((900, False), (900, True)):
            s, now = self.session(hard, party=True), time.time()
            k = self.keeper(s)
            self.mobs(s, hard)
            if rooted:
                s.char.buffs = [{"skill_id": 110, "duration": 30}]
            orders = []
            for t in range(12):
                s.char.cur_hp = hp - 60 * t
                for m in (100, 101, 102):
                    k.listen(attack(m, s.char.object_id), now + t)
                k.tick(now + t)
                order = k.retreat(now + t, True)
                orders += [order.why] if order is not None else []
            self.assertNotIn("flees", orders)
            if rooted:
                self.assertFalse(orders, "Ultimate Defense holds it to its place")

    def test_a_lost_fight_is_left_while_it_can_be(self):
        """2026-12-25: a tank knew at 84 % that it was lost and waited for 50 %, too late to run; another time no way
        led to the corridor between the monsters that slept, and it thought of nothing else."""
        room = self.map.rooms[6]
        for walled in (False, True):
            s, now = self.session(room, class_id=33, party=True), time.time()
            s.party.members[TANK].update(class_id=34)
            k = self.keeper(s)
            for first in (100, 102):
                self.mobs(s, room, first)
            if walled:
                k._ways_out = lambda *a: []
            fled = 0.0
            for t in range(25):
                s.char.cur_hp = s.char.max_hp * 0.95 - 90 * t
                for m in range(100, 104):
                    k.listen(attack(m, s.char.object_id), now + t)
                k.tick(now + t)
                order = k.retreat(now + t, True)
                if order is not None and order.why == "flees":
                    fled = s.char.cur_hp / s.char.max_hp
                    break
            self.assertGreater(fled, 0.5, f"walled {walled}")
            self.assertLess(fled, 0.9, "not at the first blow")

    def test_no_flight_to_and_fro(self):
        """2026-12-25: after a flight that did not shake them off the tank ran back at once, held by its Ultimate Defense
        for half a minute without a blow."""
        room = self.map.rooms[6]
        s, now = self.session(room, class_id=33, party=True), time.time()
        s.party.members[TANK].update(class_id=34)
        k = self.keeper(s)
        for first in (100, 102):
            self.mobs(s, room, first)
        orders = []
        for t in range(40):
            s.char.cur_hp = max(s.char.max_hp * 0.95 - 90 * min(t, 14), 1)
            for m in range(100, 104):
                k.listen(attack(m, s.char.object_id), now + t)
            k.tick(now + t)
            order = k.retreat(now + t, True)
            orders.append(order.why if order is not None else "")
            if order is not None:
                if t == 12:
                    s.char.buffs = [{"skill_id": 110, "duration": 30}]
                    self.assertIsNone(k.retreat(now + t, True), "rooted it fights")
                    s.char.buffs = []
        self.assertIn("flees", orders[:13])
        self.assertFalse(any(orders[13:]), "once is enough")

    def test_those_standing_near_may_join(self):
        room = max(self.map.rooms.values(), key=lambda r: r.count)
        s, now = self.session(room), time.time()
        k = self.keeper(s)
        for first in range(100, 108, 2):
            self.mobs(s, room, first)
        k.listen(attack(100, s.char.object_id), now)
        k.tick(now)
        self.assertGreater(k.joining(now, 10.0), 0)

    def test_the_rooms_on_the_way_come_first(self):
        s, now = self.session(), time.time()
        s.char.p_atk = 900
        k = self.keeper(s)
        k.tick(now)
        k.decide(now)
        k.survey(now)
        far = next(n for n, t in k._through.items() if any(m in k.choice and m != self.easy.id for m in t))
        k._worth = lambda room, f, way, now: 1000.0 if room.id == far else 1.0
        order = k._choose(now, True)
        self.assertEqual(order.kind, "go")
        self.assertIn(order.room, k._through[far])

    def test_without_potions_a_room_is_harder(self):
        """2026-12-24: the tank's last potion was gone, the room still comfortable by the fights won with potions."""
        c, me = Comfort(), [Member(1, 49, "tank", 2150, 2150, 420, 480, 560)]
        kind = self.easy.mobs[0][0]
        for n in range(3):
            fight = Fight(self.easy.id, 0.0)
            fight.note(1.0, 2150, 2150, {n: (kind.npc_id, 1.0)})
            fight.note(10.0, 1300, 2150, {n: (kind.npc_id, 0.5)})
            fight.note(20.0, 2050, 2150, {n: (kind.npc_id, 0.1)}, {n})
            c.learn(fight, me)
        whole = c.forecast(self.easy, me).low
        c.dry = True
        self.assertLess(c.forecast(self.easy, me).low, whole - 0.2)

    def test_rests_until_the_next_fight_is_comfortable(self):
        s, now = self.session(), time.time()
        s.char.p_atk = 900
        k = self.keeper(s)
        self.mobs(s, self.easy)
        k.tick(now)
        k.decide(now)
        low = k.comfort.forecast(self.easy, k.team(k.mates())).low
        enough = max(1 - low + k.comfort.hard + 0.15, 0.7)
        self.assertLess(enough, 0.9)
        k.resting = True
        s.char.cur_hp = (enough - 0.03) * s.char.max_hp
        self.assertEqual(k.decide(now + 1).kind, "rest")
        s.char.cur_hp = (enough + 0.01) * s.char.max_hp
        self.assertEqual(k.decide(now + 2).kind, "hit")

    def test_no_rest_before_a_hard_fight_it_can_take(self):
        """2026-12-25: at 85-89 % of HP the tank sat down with monsters in the room, the next fight took 26 %."""
        s, now = self.session(), time.time()
        k = self.keeper(s)
        self.mobs(s, self.easy)
        k.tick(now)
        k.decide(now)
        f = lambda low: lambda *_: Forecast(low, Verdict.HARD, 2.5, 14.0, 225.0, False)
        k.comfort.forecast = f(0.74)
        line = 1 - 0.74 + k.comfort.comfortable
        self.assertTrue(0.6 < line < 0.86, line)
        for hp, kind in ((line + 0.01, "hit"), (line - 0.03, "rest"), (line + 0.01, "rest"), (0.91, "hit")):
            s.char.cur_hp = hp * s.char.max_hp
            now += 1
            self.assertEqual(k.decide(now).kind, kind, hp)
        k.comfort.forecast = f(0.45)  # one that takes more than half: whole again before each
        s.char.cur_hp = 0.88 * s.char.max_hp
        self.assertEqual(k.decide(now + 1).kind, "rest")

    def test_a_rest_is_said_once_and_only_when_it_lasts(self):
        s, now = self.session(class_id=33, party=True), time.time()
        play, k = self.play(s)
        self.mobs(s, self.easy)
        s.char.cur_hp = 0.3 * s.char.max_hp
        for t in range(0, 40, 4):
            play.tick(now + t)
        self.assertEqual(play.said.count(WORDS["rest"]), 1)
        holds = play.holds[play.said.index(WORDS["rest"])]
        self.assertTrue(holds())
        k.listen(attack(100, s.char.object_id), time.time())
        self.assertFalse(holds(), "a monster is on us before it is typed")

    def leads_a_hurt_player(self, hp=0.45):
        """The tank leads a player that is hurt, as on 2026-12-28 in the Branded."""
        s, now = self.session(class_id=33, party=True), time.time()
        s.party.members[TANK].update(class_id=51, name="Garnakh", cur_hp=hp * 1000, max_hp=1000)
        play, k = self.play(s, role="tank")
        self.mobs(s, self.easy)
        play.tick(now)
        self.assertEqual((k.order.kind, k.order.why, play.pull), ("rest", "hp", 0))
        return s, play, k, now

    def test_go_on_ends_the_wait_for_the_hp_of_a_member(self):
        say = lambda s, at, text: s.chat.append({"time": at, "own": False, "channel": "party", "name": "Garnakh",
                                                 "text": text, "object_id": TANK})
        for hp in (0.6, 0.45):  # above the share a rest begins at, and still below it
            s, play, k, now = self.leads_a_hurt_player()
            s.party.members[TANK]["cur_hp"] = 1000 * hp
            play.tick(now + 5)
            self.assertEqual(k.order.why, "hp", "it lasts until 80 %")
            say(s, now + 6, "веди")
            play.tick(now + 7)
            self.assertEqual((k.order.kind, play.pull), ("hit", 100), hp)
        s, play, k, now = self.leads_a_hurt_player()
        say(s, now + 1, "веди")
        say(s, now + 2, "стій")
        play.tick(now + 3)
        self.assertEqual(play.pull, 0, "told to stop after it")
        s, play, k, now = self.leads_a_hurt_player()
        s.char.cur_hp = 0.4 * s.char.max_hp
        say(s, now + 1, "веди")
        play.tick(now + 3)
        self.assertEqual((k.order.why, play.pull), ("hp", 0), "its own HP is below half")

    def test_a_word_from_before_the_wounds_does_not_end_the_wait(self):
        s, now = self.session(class_id=33, party=True), time.time()
        s.party.members[TANK].update(class_id=51, name="Garnakh")
        _, k = self.play(s, role="tank")
        self.mobs(s, self.easy)
        k.tick(now)
        k.told_on = (now, now + 120)
        self.assertEqual(k.decide(now + 1).kind, "hit")
        s.party.members[TANK].update(cur_hp=300, max_hp=1000)
        self.assertEqual((k.decide(now + 10).kind, k.order.why), ("rest", "hp"))
        k.told_on = (now + 11, now + 131)
        self.assertEqual(k.decide(now + 12).kind, "hit")
        self.assertEqual(k.decide(now + 132).kind, "rest", "the word holds for a while only")

    def test_says_whose_hp_it_waits_for(self):
        s, play, k, now = self.leads_a_hurt_player()
        self.assertEqual(play.said, ["чекаю, поки в Garnakh буде HP"])
        ask = lambda at: s.chat.append({"time": at, "own": False, "channel": "party", "name": "Garnakh", "text": "йдемо?",
                                        "object_id": TANK})
        for at, words in ((20, "ще чекаю, поки в Garnakh буде HP"), (40, WORDS["wait"]), (130, "ще чекаю, поки в Garnakh буде HP")):
            play.said.clear()
            ask(now + at)
            play.tick(now + at + 1)
            play.tick(now + at + 2)
            self.assertEqual(play.said, [words], at)
        for text in (HURT, HURT_STILL):  # the others take it for a wait, not for «стій» or «веди»
            text = text.format("Garnakh").lower()
            self.assertTrue(WAITS.search(text) and not STOP.search(text) and not GO.search(text) and not BEGIN.search(text))

    def test_the_healer_rests_with_the_leader(self):
        s, now = self.session(class_id=15, party=True), time.time()
        play, k = self.play(s, role="healer", kind=HealerPlay)
        s.char.cur_mp, s.char.max_mp = 500, 1000
        s.players_sitting.add(TANK)
        play.tick(now)
        self.assertEqual(s.sent[-1], packets.build_request_action_use(0))
        s.world.sitting = True
        s.players_sitting.clear()
        sent = len(s.sent)
        play.tick(now + 2)
        self.assertEqual(s.sent[sent:], [packets.build_request_action_use(0)], "up when the leader is up")

    def test_a_flight_leads_past_no_other_room(self):
        """2026-12-24: alone a rogue ran to the entrance, and the rooms on the way sent their monsters after it."""
        for room in list(self.map.rooms.values())[:12]:
            spot = self.map.flight(room.middle, 3000.0)
            if spot is None:
                continue
            self.assertEqual(self.map.label(spot.point.x, spot.point.y), PASSAGE)
            self.assertTrue(self.map.safe(spot.point))
            self.assertLessEqual(spot.way, 3000.0)
            self.assertGreaterEqual(spot.way, min(s.way for s in self.map.safe_spots(room.middle)))

    #: 2026-12-25 23:40, Branded: the door of room 7 where the two rested, and where the tank met a third priest of room 8
    DOOR, DEEP, PRIEST = (48168, 177048, -4976), (47866, 179233, -4976), 21243

    def at_the_door(self, tank=True, rests=True, mate=(48136, 177035), come=2):
        """The two at the door of room 7, priests on the tank: (session, keeper, now)."""
        room = self.map.rooms[7]
        s, now = self.session(room, class_id=33 if tank else 34, party=True), time.time()
        s.party.members[TANK].update(class_id=34 if tank else 33, pos=(*mate, -4976))
        s.players[TANK] = mate
        s.position = self.DOOR
        s.char.cur_hp = 0.8 * s.char.max_hp
        k = self.keeper(s)
        k.tick(now - 1)
        k._hold(room, now)
        if rests:
            k.order = Order("rest", "hp")
        for i, m in enumerate(range(100, 100 + come)):
            s.mob(m, self.DOOR[0] + 40 * i, self.DOOR[1], z=-4976)
            s.npcs[m].npc_id = s.char.radar.entries[m]["npc_id"] = self.PRIEST
            s.char.radar.entries[m].update(max_hp=8067, cur_hp=8067)
        return s, k, now

    def beaten(self, s, k, now, t, on=None, each=90):
        """A second of the fight: the priests hit, the first of them loses HP as it did there; the order."""
        if on is None:
            s.char.cur_hp = max(0.8 * s.char.max_hp - each * t, 1)
        s.char.radar.entries[100]["cur_hp"] = 8067 - 240 * t
        for m in (m for m in s.npcs if 100 <= m < 110):
            k.listen(attack(m, on or s.char.object_id), now + t)
        k.tick(now + t)
        return k.retreat(now + t, on is None)

    def test_those_who_come_to_a_rest_are_fought_there(self):
        """Two priests took 60 HP a second from the tank: that is won where it is, so nobody runs."""
        s, k, now = self.at_the_door()
        self.assertIsNone(self.map.room_of(*self.DOOR[:2]))
        orders = [self.beaten(s, k, now, t, each=60) for t in range(16)]
        self.assertFalse(any(orders), orders)
        self.assertIs(k._caught, k.fight)

    def test_too_many_at_a_rest_are_run_from_together_and_once(self):
        s, k, now = self.at_the_door(come=4)
        orders = [self.beaten(s, k, now, t, each=90) for t in range(8)]
        t, order = next((t, o) for t, o in enumerate(orders) if o is not None)
        self.assertEqual(order.why, "flees")
        self.assertIn(WORDS["retreat"], k.said)
        self.assertLess(Point(*self.DOOR).distance(order.spot.x, order.spot.y), 900.0)
        s.position = (order.spot.x, order.spot.y, order.spot.z)
        s.players[TANK] = s.position[:2]  # both there, the monsters too: now it is fought out
        self.assertFalse(any(self.beaten(s, k, now, t, each=90) for t in range(8, 16)))
        self.assertIsNone(k.withdrawal)

    def test_too_many_at_a_rest_without_a_clean_way_are_fought(self):
        s, k, now = self.at_the_door(come=4)
        with mock.patch.object(self.map, "flight", return_value=None) as asked:
            self.assertFalse(any(self.beaten(s, k, now, t, each=90) for t in range(16)))
        self.assertTrue(asked.called)

    def test_a_flight_goes_back_the_way_we_came(self):
        """The tank ran 2400 into the depth, to the door of the next room, and a third one came; now not even near it."""
        s, k, now = self.at_the_door(rests=False)
        k._trail = [(48344, 176984), (48216, 176824), (48216, 176400)]
        order = next(o for t in range(16) if (o := self.beaten(s, k, now, t)) is not None)
        self.assertEqual(order.why, "flees")
        self.assertGreater(s.char.cur_hp / s.char.max_hp, 0.45)
        self.assertLess(order.spot.distance(48216, 176400), 250)
        self.assertGreater(order.spot.distance(*self.DEEP[:2]), 2500)

    def test_the_way_of_a_flight_is_out_of_sight(self):
        start = Point(*self.DOOR)
        self.assertIn(8, self.map.looked_at(*GeoMap.cell(47896, 179112), -4976))
        self.assertFalse(self.map.looked_at(*GeoMap.cell(48072, 177960), -4976))
        spot = self.map.flight(start, 3000.0, 600.0, frozenset({7}))
        self.assertTrue(600.0 <= spot.way < 900.0, spot)
        # a monster that strolls in the corridor closes it: the other way then
        wild = [(spot.point.x, spot.point.y, 450.0)]
        other = self.map.flight(start, 3000.0, 600.0, frozenset({7}), wild=wild)
        self.assertGreater(other.point.distance(spot.point.x, spot.point.y), 450.0)
        self.assertIsNone(self.map.flight(start, 3000.0, 600.0, frozenset({7}), wild=[(48216, 177300, 450.0), (48216, 176800, 450.0)]))

    def test_without_a_clean_way_it_fights_on(self):
        s, k, now = self.at_the_door(rests=False)
        k.map = SimpleNamespace(flight=lambda *a: None, room_of=self.map.room_of, rooms=self.map.rooms, safe_spots=lambda *a, **kw: [])
        k.active = lambda now: True
        self.assertFalse(any(self.beaten(s, k, now, t) for t in range(16)))

    def test_who_runs_waits_for_the_others(self):
        s, k, now = self.at_the_door(rests=False)
        t = next(t for t in range(16) if self.beaten(s, k, now, t) is not None)
        for far, goes in ((600, True), (800, False), (600, False), (400, True)):
            s.players[TANK] = (self.DOOR[0], self.DOOR[1] - far)
            t += 1
            order = self.beaten(s, k, now, t, each=80)
            self.assertEqual(order is not None, goes, far)
        self.assertIsNotNone(k.withdrawal)

    def test_the_others_run_with_the_one_who_leads(self):
        """The dancer held the corridor 2000 behind the tank. By its word at once, and without a word when it gets away."""
        for said in (True, False):
            s, k, now = self.at_the_door(tank=False)
            s.char.cur_hp = s.char.max_hp
            s.party.members[TANK]["cur_hp"] = 1900
            self.beaten(s, k, now, 0, on=TANK)
            if said:
                s.chat.append({"time": time.time() + 1, "own": False, "channel": "party", "text": WORDS["retreat"], "object_id": TANK,
                               "name": "Tank"})
            began = None
            for t in range(1, 9):
                s.players[TANK] = (48168, 177048 + 125 * t)
                order = self.beaten(s, k, now, t, on=TANK)
                if order is not None and order.why == "after" and began is None:
                    began = 125 * t
                if began is not None:
                    self.assertEqual((order.why, order.spot.y), ("after", s.players[TANK][1]))
            self.assertLessEqual(began, 500 if said else 750)
            s.position = (*s.players[TANK], -4976)  # with it: over when it stands
            self.assertIsNotNone(self.beaten(s, k, now, 9, on=TANK))
            self.assertIsNone(self.beaten(s, k, now, 11, on=TANK))

    def test_who_lures_is_not_run_after(self):
        """The one who leads comes back with a monster behind, or goes to the next one after the fight, or past us to its
        place in the corridor (2026-12-26 00:37: the dancer left hers)."""
        s, k, now = self.at_the_door(tank=False)
        for t in range(9):
            s.players[TANK] = (48168, 177048 + 125 * t)
            self.assertIsNone(self.beaten(s, k, now, t, on=TANK))
        s, k, now = self.at_the_door(tank=False)
        s.party.members[TANK]["cur_hp"] = 1900
        for t in range(6):
            s.players[TANK] = (48168, 177048 + 900 - 125 * t)
            self.assertIsNone(self.beaten(s, k, now, t, on=TANK))
        s, k, now = self.at_the_door(tank=False)
        for t in range(6):
            s.players[TANK] = (48168, 177048 + 200 * t)
            k.tick(now + t)
            self.assertIsNone(k.retreat(now + t, False))

    def test_alone_it_runs_and_drinks_on_the_way(self):
        hard = max(self.map.rooms.values(), key=lambda r: r.level * r.count)
        s, now = self.session(hard), time.time()
        k = self.keeper(s)
        s.items_of = lambda item: [{"object_id": 555, "item_id": item, "count": 9}] if item == 1539 else []
        s.item_count = lambda item: 9 if item == 1539 else 0
        for first in (100, 102, 104):
            self.mobs(s, hard, first)
        fled = None
        for t in range(12):
            s.char.cur_hp = 2600 - 400 * min(t, 5)
            for m in range(100, 106):
                k.listen(attack(m, s.char.object_id), now + t)
            k.tick(now + t)
            fled = k.retreat(now + t, True) or fled
        self.assertEqual((fled.kind, fled.why), ("retreat", "flees"))
        self.assertIn(packets.build_use_item(555), s.sent)
        self.assertNotEqual(fled.spot, self.map.dungeon.inside)

    def test_a_lost_fight_closes_the_room(self):
        s, now = self.session(), time.time()
        k = self.keeper(s)
        self.mobs(s, self.easy)
        for t in range(3):
            k.listen(attack(100, s.char.object_id), now + t)
            k.tick(now + t)
        s.world.dead, s.char.cur_hp = True, 0
        k.tick(now + 4)
        self.assertEqual(k.comfort.forecast(self.easy, k.team(k.mates())).verdict, Verdict.DANGEROUS)

    # -- the party -------------------------------------------------------------------------------------------------

    def play(self, s, way="hold", auto=True, role="dps", leader="", kind=PartyPlay):
        fighter = FakeFighter(s)
        k = self.keeper(s)
        fighter.approach, fighter.rooms = k.approach, k
        walked = []
        play = kind(s, fighter, SimpleNamespace(geomap=self.geomap, move_to=lambda p, **kw: walked.append(p) or True),
                         way=way, auto=auto, role=role, leader=leader, tuning=dict(DEFAULTS))
        play.said, play.walked = [], walked
        play.holds = []
        play.say = lambda text, holds=None: (play.said.append(text), play.holds.append(holds))
        return play, k

    def test_without_a_word_the_tank_leads_and_the_dancer_follows(self):
        s, now = self.session(party=True), time.time()
        self.mobs(s, self.easy)
        play, _ = self.play(s)
        play.tick(now)
        self.assertEqual((play.way, play.leader, play.pull), ("follow", "Tank", 0))
        s = self.session(class_id=33, party=True)
        s.party.members[TANK].update(class_id=17, name="Prophet")  # the player leads the party, the tank the way
        self.mobs(s, self.easy)
        play, _ = self.play(s, role="tank")
        play.tick(now)
        self.assertEqual((play.way, play.pull), ("lead", 100))

    def test_alone_without_a_word(self):
        s, now = self.session(), time.time()
        self.mobs(s, self.easy)
        play, _ = self.play(s)
        play.tick(now)
        self.assertEqual((play.way, play.pull), ("lead", 100))

    def test_going_on_ends_at_the_next_room(self):
        """2026-12-24: «йдемо далі» of a member held for two minutes, the tank turned round in the door of each room."""
        s, now = self.session(class_id=33, party=True), time.time()
        s.party.members[TANK].update(class_id=17, name="Friend")
        play, k = self.play(s, role="tank")
        self.mobs(s, self.easy)
        k.tick(now)
        k.decide(now)
        s.chat.append({"time": now + 1, "own": False, "channel": "party", "name": "Friend", "text": "йдемо далі", "object_id": TANK})
        play.tick(now + 1)
        self.assertTrue(play.waiting.further(now + 1))
        k.room = self.other_room(self.easy)
        play._by_rooms(now + 2, lambda: False)
        self.assertFalse(play.waiting.further(now + 2))

    def test_told_to_stop_it_stops(self):
        s, now = self.session(), time.time()
        self.mobs(s, self.easy)
        play, _ = self.play(s, auto=False)
        play.tick(now)
        self.assertEqual((play.way, play.pull), ("hold", 0))

    def test_begins_behind_a_player_who_stands(self):
        s, now = self.session(class_id=33, party=True), time.time()
        s.party.members[TANK].update(class_id=17, name="Player")
        self.mobs(s, self.easy)
        play, _ = self.play(s, way="follow", auto=False, role="tank", leader="Player")
        play.tick(now)
        self.assertEqual((play.way, play.pull), ("follow", 0))
        for t in range(1, 45):
            play.tick(now + t)
            self.hears(s, play.said, now + t)
        self.assertEqual((play.way, play.pull), ("lead", 100))

    @staticmethod
    def hears(s, said, now):
        """What the character said is in the chat."""
        s.chat += [{"time": now, "own": True, "channel": "party", "name": "Me", "object_id": 1, "text": x} for x in said]
        said.clear()

    def three(self, class_id):
        """The tank (33), the dancer (34) and a player they follow, in a room with monsters; the first is us."""
        s = self.session(class_id=class_id, party=True)
        s.char.max_hp = s.char.cur_hp = 2600
        s.party.members[TANK].update(class_id=52, name="Player")
        other = 34 if class_id == 33 else 33
        s.party.members[3] = {"name": "Other", "class_id": other, "level": 49, "cur_hp": 2600, "max_hp": 2600, "pos": s.position}
        s.players[3] = s.position[:2]
        self.mobs(s, self.easy)
        return s

    def party(self, me, members, leader=TANK, at=None, spots=None, mobs=True, answers=(), seconds=200, held=(), step=None, word=None):
        """
        A party seen by each of ``me`` (ids), whose words the others hear: ``members`` id -> (class, HP). ``answers``: the
        agents that lead and answer; ``held``: told to stand; ``step(t, s)``: what changes. What is said, and who leads when.
        """
        now, chat, keepers, said, led = time.time(), [], {}, [], {m: [] for m in me}
        for who in me:
            s = self.session(self.map.rooms[7] if at else None, class_id=members[who][0], party=True)
            s.position = at or s.position
            s.char.object_id, s.char.cur_hp, s.char.max_hp = who, members[who][1], members[who][1]
            s.party.leader_id, s.chat = leader, []
            s.party.members = {o: {"name": f"M{o}", "class_id": c, "level": 49, "cur_hp": hp, "max_hp": hp, "pos": s.position}
                               for o, (c, hp) in members.items() if o != who}
            s.players = {o: s.position[:2] for o in s.party.members}
            if mobs:
                self.mobs(s, self.map.rooms[7] if at else self.easy)
            keepers[who] = self.keeper(s)
        for t in range(seconds):
            for who, k in keepers.items():
                s = k.session
                for o in led:
                    if o != who and led[o] and led[o][-1] >= t - 1:  # it goes for the monsters
                        s.players[o] = (s.position[0] + 100 * (t % 2), s.position[1])
                if step is not None:
                    step(t, s)
                s.chat = [{**x, "own": x["object_id"] == who} for x in chat]
                if k.tick(now + t) and who not in held and k.leads(now + t, word if who != word else None):
                    led[who].append(t)
                for text in k.said:
                    said.append((t, who, text))
                    chat.append({"time": now + t + 0.1 * who, "channel": "party", "name": f"M{who}", "object_id": who, "text": text})
                k.said = []
            for at_s, who, text in answers:
                if at_s == t:
                    chat.append({"time": now + t + 0.5, "channel": "party", "name": f"M{who}", "object_id": who, "text": text})
        return said, led, keepers

    DOOR = (48216, 176824, -4976)

    def test_a_tank_that_was_told_to_stand_is_asked_answers_and_is_not_begun_for(self):
        """2026-12-26 10:47: the tank was held at the door of a full room, after 30 s the dancer went in and brought four."""
        said, led, _ = self.party((1, 2), {1: (34, 2600), 2: (33, 2800)}, at=self.DOOR, held=(2,), seconds=900)
        self.assertEqual(led[1], [])
        asked = [t for t, who, text in said if text == WORDS["ask"]]
        self.assertTrue(30 <= asked[0] <= 33, asked)
        self.assertEqual([t for t, who, text in said if (who, text) == (2, WORDS["wait"])], asked, "always an answer")
        self.assertLessEqual(len(asked), 4, "less and less often")
        self.assertEqual({who for _, who, text in said if text == WORDS["ask"]}, {1})

    def test_a_silent_leader_is_begun_for_whoever_plays_it(self):
        """A fighter without a tank, a healer, a tank: asked, and half a minute later the agent begins beside the party."""
        for class_id in (7, 17, 33):
            said, led, k = self.party((1,), {1: (34, 2600), 2: (class_id, 2700)}, at=self.DOOR, seconds=80)
            self.assertEqual([(who, text) for _, who, text in said], [(1, WORDS["ask"])], class_id)
            self.assertTrue(30 <= said[0][0] <= 33 and 60 <= led[1][0] <= 65, (class_id, said, led[1][:1]))
            self.assertEqual(k[1].room.id, 7, "the monsters beside us")
            self.assertEqual(led[1], list(range(led[1][0], 80)))
        said, led, _ = self.party((1,), {1: (34, 2600), 2: (7, 2700)}, seconds=60)
        self.assertTrue(6 <= said[0][0] <= 9 and 36 <= led[1][0] <= 41, "among monsters sooner")

    def test_a_word_or_a_step_of_the_leader_counts(self):
        members = {1: (34, 2600), 2: (7, 2700)}
        for word in ("ще хвилину, я афк", "ага зара", "чекаємо"):
            _, led, _ = self.party((1,), members, at=self.DOOR, answers=((40, 2, word),), seconds=69)
            self.assertEqual(led[1], [], word)
        _, led, _ = self.party((1,), members, at=self.DOOR, answers=((40, 2, "давай"),), seconds=60)
        self.assertEqual(led[1][0], 41)
        _, led, _ = self.party((1,), members, at=self.DOOR, answers=((70, 2, "я поведу"),), seconds=85)
        self.assertTrue(led[1] and led[1][-1] == 70, "its word: it leads again")

        def walks(t, s):
            s.players[2] = (s.position[0] - 150 * (t >= 70), s.position[1])
        _, led, _ = self.party((1,), members, at=self.DOOR, step=walks, seconds=85)
        self.assertTrue(led[1] and led[1][-1] == 69)

    def test_a_healer_who_leads_lets_the_fighters_begin(self):
        said, led, _ = self.party((1, 2), {1: (34, 2600), 2: (17, 2300)}, at=self.DOOR, held=(2,), seconds=60)
        self.assertEqual([(w, x) for _, w, x in said][:2], [(1, WORDS["ask"]), (2, WORDS["begin"])])
        self.assertTrue(31 <= led[1][0] <= 36)

    def test_of_two_fighters_one_asks_and_begins_always_the_same(self):
        for player in (7, 17, 33):
            for hp in ((2600, 3300), (3300, 2600)):  # the buffs of one of them, then of the other
                said, led, _ = self.party((1, 3), {1: (34, hp[0]), 2: (player, 2700), 3: (34, hp[1])}, at=self.DOOR, seconds=120)
                self.assertEqual({who for _, who, _ in said}, {1}, (player, hp))
                self.assertTrue(led[1] and not led[3], (player, hp))

    def test_the_next_one_asks_when_the_first_does_not(self):
        """The one before it, a player, says nothing either."""
        said, led, _ = self.party((3,), {1: (34, 2600), 2: (7, 2700), 3: (34, 2600)}, at=self.DOOR, seconds=120)
        self.assertTrue(60 <= said[0][0] <= 64 and led[3][0] >= 90, said)

    def test_the_tank_asks_the_player_it_follows(self):
        said, led, _ = self.party((1, 3), {1: (33, 2800), 2: (52, 2400), 3: (34, 2600)}, word=2, seconds=60)
        self.assertEqual([(w, x) for _, w, x in said], [(1, WORDS["ask"])])
        self.assertTrue(led[1] and not led[3])

    def test_no_question_when_the_reason_is_to_be_seen(self):
        def sits(t, s):
            s.players_sitting.add(2)

        def hurt(t, s):
            s.party.members[2]["cur_hp"] = 900

        def dry(t, s):
            s.party.members[2].update(cur_mp=50, max_mp=1000)
        fighter, healer = {1: (34, 2600), 2: (7, 2700)}, {1: (34, 2600), 2: (17, 2300)}
        for name, members, step, mobs in (("rest", fighter, sits, True), ("hp", fighter, hurt, True), ("mp", healer, dry, True),
                                          ("respawn", fighter, None, False)):
            said, led, _ = self.party((1,), members, at=self.DOOR, step=step, mobs=mobs, seconds=100)
            self.assertEqual((said, led[1]), ([], []), name)

    def test_who_begins_for_another_goes_to_no_other_room(self):
        _, _, k = self.party((1,), {1: (34, 2600), 2: (7, 2700)}, at=self.DOOR, seconds=70)
        k, now = k[1], time.time() + 70
        self.assertTrue(k.acting)
        for m in list(k.session.char.radar.entries):
            k.session.npcs[m].dead = True
        k.session.char.radar.entries.clear()
        for t in range(40):
            k.tick(now + t)
            self.assertNotEqual(k.decide(now + t).kind, "go")

    def test_a_dead_leader_is_waited_for_and_then_replaced(self):
        s, now = self.session(party=True), time.time()
        k = self.keeper(s)
        k.tick(now)
        s.party.members[TANK]["cur_hp"] = 0
        for t in (1, 100, 250):
            k.tick(now + t)
            self.assertFalse(k.leads(now + t, k.who_leads(k.mates(), now + t)), "it lies here: raised first")
        s.party.members[TANK].update(cur_hp=900, pos=(80000, 150000, -3000))  # to a town, and it does not come back
        s.players.pop(TANK)
        k.tick(now + 300)
        self.assertFalse(k.leads(now + 300, k.who_leads(k.mates(), now + 300)))
        k.tick(now + 700)
        self.assertTrue(k.leads(now + 700, k.who_leads(k.mates(), now + 700)))

    def test_a_leader_that_is_lost_or_left_the_party(self):
        s, now = self.session(self.map.rooms[7], party=True), time.time()
        s.position = self.DOOR
        self.mobs(s, self.map.rooms[7])
        k = self.keeper(s)
        for t, x, leads in ((1, 0, False), (2, 3500, False), (3, 6000, True), (4, 0, False)):
            s.players[TANK] = (self.DOOR[0], self.DOOR[1] - x)
            s.party.members[TANK]["pos"] = (*s.players[TANK], -4976)
            k.tick(now + t)
            self.assertEqual(k.leads(now + t), leads, x)
        del s.party.members[TANK], s.players[TANK]
        s.party.leader_id = s.char.object_id
        k.tick(now + 5)
        self.assertTrue(k.leads(now + 5), "it left the party")

    def test_who_begins_does_so_a_while_after_the_fight_and_in_the_room_it_was_led_to(self):
        s, now = self.three(33), time.time()
        k = self.keeper(s)
        k.tick(now)
        k.room = self.other_room(self.easy)
        k.listen(attack(100, TANK), now + 10)
        began = 0
        for t in range(1, 100):
            k.tick(now + t)
            if k.leads(now + t, TANK):
                began = t
                break
            self.assertTrue(not k.said or t > 10 + 8 + 5, t)
            self.hears(s, k.said, now + t)
        self.assertGreater(began, 10 + 8 + 5 + 30)
        self.assertEqual(k.room.id, self.easy.id)

    def test_a_tank_that_sat_is_not_idle_when_it_gets_up(self):
        """2026-12-25: the tank sat until the monsters were back, got up to go, and the dancer led beside it at once."""
        s, now = self.three(34), time.time()
        s.party.members[TANK].update(class_id=33, name="Tank")
        del s.party.members[3], s.players[3]
        k = self.keeper(s)
        s.players_sitting.add(TANK)
        for t in range(60):
            k.tick(now + t)
            self.assertFalse(k.leads(now + t))
        s.players_sitting.clear()
        for t in range(60, 65):
            k.tick(now + t)
            self.assertFalse(k.leads(now + t))
        k.acting = True
        s.players[TANK] = (s.position[0] + 200, s.position[1])
        k.tick(now + 66)
        self.assertFalse(k.leads(now + 66), "it goes on itself: behind it again")

    def test_a_party_takes_no_room_of_four(self):
        s, now = self.three(33), time.time()
        small = min((r for r in self.map.rooms.values() if r.count < 6), key=lambda r: r.level)
        large = min((r for r in self.map.rooms.values() if r.count >= 6), key=lambda r: r.level)
        k = self.keeper(s)
        k.tick(now)
        k.room = small
        fine = k.comfort.forecast(small, k.team(k.mates()))
        k.survey = lambda now: {small.id: (0.0, fine), large.id: (40000.0, fine)}
        k._through = {}
        self.assertEqual((k._choose(now, False).kind, k._choose(now, False).room), ("go", large.id))
        k.survey = lambda now: {small.id: (0.0, fine)}
        self.assertEqual(k._choose(now, False).kind, "wait", "nothing larger in reach")

    def test_a_cleared_room_is_kept_until_they_are_back(self):
        """2026-12-25: a party cleared eight monsters and ran to the full room beside it instead of waiting."""
        s, now = self.three(33), time.time()
        room = next(r for r in self.map.rooms.values() if r.count >= 6
                    and any(n.count >= 6 and n.level <= r.level for n, _ in self.map.neighbours(r)[:2]))
        for oid in (100, 101):
            s.char.radar.entries.pop(oid)
        s.position = (room.middle.x, room.middle.y, room.middle.z)
        s.players[TANK] = s.players[3] = s.position[:2]
        k = self.keeper(s)
        k.tick(now)
        k._hold(room, now)
        k.killed[room.id] = {900 + i: now for i in range(room.count)}
        k._empty[room.id] = now
        fine = k.comfort.forecast(self.easy, k.team(k.mates()))
        beside = self.map.neighbours(room)[0][0]
        beside = beside if beside.count >= 6 else self.map.neighbours(room)[1][0]
        k.survey = lambda now: {n: w for n, w in {room.id: (0.0, fine), beside.id: (600.0, fine)}.items() if k._bad.get(n, 0) <= now}
        k._through = {}
        for later in (1, 60, 130, 200):
            order = k._choose(now + later, False)
            self.assertEqual((order.kind, order.room), ("wait", room.id), later)
        self.assertEqual(k._choose(now + 5, True).room, beside.id, "told to go on")
        self.assertEqual(k._choose(now + room.respawn_s[1] + 70, False).room, beside.id, "nobody came back")

    def test_a_party_leaves_a_fight_once(self):
        s, now = self.session(class_id=33, party=True), time.time()
        s.party.members[TANK].update(class_id=34)
        s.char.cur_hp = 700
        self.mobs(s, self.easy)
        k = self.keeper(s)
        for m in (100, 101):
            k.listen(attack(m, s.char.object_id), now)
        k.tick(now)
        k._left_fight = k.fight
        self.assertIsNone(k.retreat(now + 1, True))

    def test_no_retreat_through_the_rest_of_the_room(self):
        """2026-12-25: the nearest corridor lay behind the monsters that slept; the party ran there and woke them."""
        s, now = self.session(class_id=33), time.time()
        room = next(r for r in self.map.rooms.values() if r.count >= 6 and any(k.aggro for k, _ in r.mobs)
                    and (p := self.map.safe_spots(r.middle)) and p[0].kind == "passage" and r.middle.distance(p[0].point.x, p[0].point.y) > 900)
        s = self.session(room=room, class_id=33)
        k = self.keeper(s)
        spot = self.map.safe_spots(room.middle)[0].point
        kind = next(m for m, _ in room.mobs if m.aggro)
        x, y = (room.middle.x + spot.x) // 2, (room.middle.y + spot.y) // 2
        s.mob(200, x, y, z=room.middle.z)
        s.npcs[200].npc_id = s.char.radar.entries[200]["npc_id"] = kind.npc_id
        k.tick(now)
        self.assertNotIn(spot, [p.point for p in k._ways_out(room.middle)])
        k.listen(attack(200, s.char.object_id), time.time())
        self.assertIn(spot, [p.point for p in k._ways_out(room.middle)], "one that fights us comes along anyway")

    def test_a_word_to_keep_a_room(self):
        for text, keeps in (("займаємо цю кімнату", True), ("давай у цій кімнаті будемо", True), ("будемо тут", True),
                            ("не будемо тут", False), ("будемо у цій кімнаті?", False), ("тут весело", False)):
            s, now = self.three(33), time.time()
            other = self.other_room(self.easy)
            s.players[TANK] = (other.middle.x, other.middle.y)
            play, k = self.play(s, way="follow", auto=False, role="tank", leader="Player")
            play.tick(now)
            say = lambda words, at: s.chat.append({"time": at, "own": False, "channel": "party", "name": "Player",
                                                   "text": words, "object_id": TANK})
            say(text, now + 1)
            play.tick(now + 1)
            self.assertEqual(k.kept, other.id if keeps else 0, text)
            if not keeps:
                continue
            self.assertEqual((k.room.id, play.way), (other.id, "lead"))
            self.assertIn("ок, тримаємо цю кімнату", play.said)
            k.killed[other.id] = {900 + i: now for i in range(other.count)}
            self.assertEqual(k._choose(now + 2, False).room, other.id, "waits there for them to come back")
            say("за мною", now + 3)
            play.tick(now + 3)
            self.assertEqual((k.kept, play.way), (0, "follow"))

    def test_a_kept_room_is_kept_though_a_fight_was_lost_there(self):
        """2026-12-25: told to keep the room the tank had died in, it agreed and walked off to another one."""
        s, now = self.three(33), time.time()
        other = self.other_room(self.easy)
        s.players[TANK] = (other.middle.x, other.middle.y)
        play, k = self.play(s, way="follow", auto=False, role="tank", leader="Player")
        play.tick(now)
        k.comfort.lost[other.id], k._beaten[other.id] = 1, now
        self.assertNotIn(other.id, k.survey(now))
        s.chat.append({"time": now + 1, "own": False, "channel": "party", "name": "Player",
                       "text": "займаємо цю кімнату", "object_id": TANK})
        play.tick(now + 1)
        self.assertIn(other.id, k.survey(now + 1))
        self.assertEqual((k.kept, k._choose(now + 1, False).room), (other.id, other.id))

    # -- one of us is down -----------------------------------------------------------------------------------------

    def fallen(self, asked="Tank"):
        """The dancer alone beside the dead tank, monsters in the room."""
        s, now = self.session(party=True), time.time()
        self.mobs(s, self.easy)
        play, k = self.play(s, way="follow" if asked else "hold", auto=not asked, role="dps", leader=asked)
        play.tick(now)
        s.party.members[TANK]["cur_hp"] = 0
        return s, play, k, now

    def test_nobody_goes_on_without_the_one_who_leads(self):
        """2026-12-25: the dancer pulled the next monsters while the tank lay dead."""
        for asked in ("Tank", ""):
            s, play, k, now = self.fallen(asked)
            for t in range(1, 90):
                play.tick(now + t)
                self.assertEqual((play.pull, play.way), (0, "follow"), (asked, t))
            self.assertTrue(play.note.startswith("waits for Tank"), play.note)
            s.party.members[TANK]["pos"] = (80000, 150000, -3000)  # in a town, on its way back
            s.players.pop(TANK)
            s.party.members[TANK]["cur_hp"] = 900
            for t in range(90, 120):
                play.tick(now + t)
                self.assertEqual(play.pull, 0)
            self.assertFalse(k.down(TANK, now + 120 + 400), "not for ever")

    def test_a_scroll_not_among_the_monsters(self):
        s, play, k, now = self.fallen()
        s.items_of = lambda item: [{"object_id": 5, "count": 1}] if item == 737 else []
        spot = s.party.members[TANK]["pos"]
        k._wild = lambda: [(spot[0] + 100, spot[1], 300.0)]
        play.tick(now + 1)
        self.assertNotIn(packets.build_use_item(5), s.sent)
        k._wild = lambda: []
        play.tick(now + 30)
        self.assertIn(packets.build_use_item(5), s.sent)

    def test_a_death_loses_the_fight_for_everybody(self):
        """2026-12-25: of six deaths of the tank three went into the books as fights won."""
        s, now = self.session(party=True), time.time()
        self.mobs(s, self.easy)
        k = self.keeper(s)
        k.tick(now)
        k.listen(attack(100, TANK), now + 1)
        k.tick(now + 1)
        s.party.members[TANK]["cur_hp"] = 0
        k.tick(now + 2)
        self.assertTrue(k.fight.lost)
        k.fight = Fight(self.easy.id, now)  # and the own one, however soon it is raised
        k.comfort.lost.clear()
        k.fell(now + 3)
        self.assertEqual((k.fight, k.comfort.lost), (None, {self.easy.id: 1}))

    def test_a_chosen_room_outlasts_a_lost_fight_but_not_before_a_rest(self):
        s, now = self.session(party=True), time.time()
        k = self.keeper(s)
        k.tick(now)
        k.kept = self.easy.id
        k.fight = Fight(self.easy.id, now)
        k.fell(now + 1)
        self.assertTrue(k.resting)
        self.assertIn(self.easy.id, k.survey(now + 2))
        self.mobs(s, self.easy)
        s.char.cur_hp = 0.6 * s.char.max_hp
        self.assertEqual((k.decide(now + 2).kind, k.order.why), ("rest", "hp"))
        s.char.cur_hp = s.char.max_hp
        self.assertEqual((k.decide(now + 3).kind, k.order.room), ("hit", self.easy.id))

    # -- soulshots --------------------------------------------------------------------------------------------------

    def test_the_forecast_knows_whether_we_have_soulshots(self):
        room = self.map.rooms[3]
        team = lambda shots: [Member(1, 51, "tank", 2284, 2284, shots=shots), Member(2, 51, "dps", 2335, 2335, shots=shots)]
        c = Comfort()
        self.assertGreater(c.forecast(room, team(True)).low, c.forecast(room, team(False)).low + 0.1)
        self.assertAlmostEqual(c.forecast(room, team(False)).kill_s, 2 * c.forecast(room, team(True)).kill_s, delta=0.1)
        self.assertEqual(c.forecast(self.map.rooms[4], team(False)).verdict, Verdict.DANGEROUS)
        # the numbers a tank read of itself in the game (2026-12-25), below what its level gives it
        crowd = self.map.rooms[6]
        real = lambda shots: [replace(m, **(dict(patk=320.0, speed=432.0, pdef=620.0) if m.role == "tank" else {})) for m in team(shots)]
        self.assertEqual(c.forecast(crowd, real(False)).verdict, Verdict.DANGEROUS)
        self.assertEqual(c.forecast(crowd, real(True)).verdict, Verdict.HARD)

    def test_the_blows_tell_who_has_soulshots(self):
        s, now = self.session(party=True), time.time()
        k = self.keeper(s)
        self.assertTrue(all(m.member.shots for m in k.mates()), "nothing is known")
        k.shots._in_the_bag = lambda: False
        self.assertFalse(any(m.member.shots for m in k.mates()), "none in the bag")
        for i in range(3):
            k.shots.blow({"attacker_id": TANK, "hits": [(100, 50, 0x10)]})
            k.shots.blow({"attacker_id": s.char.object_id, "hits": [(100, 50, 0)]})
        self.assertEqual([m.member.shots for m in k.mates()], [False, True])

    def test_who_strikes_nothing_is_no_power(self):
        s, now = self.session(party=True), time.time()
        k = self.keeper(s)
        k.tick(now)
        for i in range(2):
            k.fight, k._struck = Fight(self.easy.id, now), {s.char.object_id}
            k._over(now, k.team(k.mates()))
        self.assertEqual([m.member.strikes for m in k.mates()], [True, False])

    def test_a_rest_somebody_asked_for(self):
        s, now = self.session(party=True), time.time()
        s.char.cur_hp = 0.8 * s.char.max_hp  # enough for the next fight, not whole
        play, k = self.play(s, auto=True)
        play.tick(now)
        k.asked_rest = now
        play.tick(now + 1)
        self.assertEqual(play.note, "rests (asked)")
        self.assertIn(packets.build_request_action_use(0), s.sent)
        s.chat.append({"time": now + 2, "own": False, "channel": "party", "name": "Tank", "text": "веди", "object_id": TANK})
        play.tick(now + 2)
        self.assertNotEqual(play.note, "rests (asked)")
        k.asked_rest = now + 3
        s.char.cur_hp = s.char.max_hp
        play.tick(now + 3)
        self.assertEqual(k.asked_rest, 0.0, "whole")

    def test_to_a_rest_not_through_living_monsters(self):
        """2026-12-25: the tank went to rest by the far door of a room full of monsters and brought them all."""
        checked = 0
        for room in self.map.rooms.values():
            here = room.middle
            plain = self.map.safe_spots(here)
            if not plain or plain[0].kind != "passage":
                continue
            to = plain[0].point
            mob = ((here.x + to.x) / 2, (here.y + to.y) / 2, 300.0)
            if here.distance(*mob[:2]) < 400:
                continue
            checked += 1
            for spot in self.map.safe_spots(here, wild=[mob]):
                self.assertGreater(spot.point.distance(*mob[:2]), 280)
        self.assertGreater(checked, 0)

    def test_nobody_is_left_sitting_or_behind(self):
        s, now = self.session(class_id=33, party=True), time.time()
        s.party.members[TANK].update(class_id=17)
        self.mobs(s, self.easy)
        k = self.keeper(s)
        k.tick(now)
        s.players_sitting.add(TANK)
        self.assertEqual(k.decide(now).kind, "hit", "whole, or short of MP it does not live on: it gets up with us")
        s.party.members[TANK]["cur_hp"] = 1500
        self.assertEqual((k.decide(now).kind, k.order.why), ("rest", "sits"))
        s.players_sitting.clear()
        s.party.members[TANK]["cur_hp"] = 2800
        self.assertEqual(k.decide(now).kind, "hit")
        s.players[TANK] = (s.position[0] + 1500, s.position[1])
        self.assertEqual((k.decide(now).kind, k.order.why), ("stand", "behind"))
        self.assertEqual(k.decide(now + 9).kind, "go")

    def left_behind(self):
        """The tank leaves a room too hard for us, a player stays among its monsters: (session, keeper, room, time)."""
        s, now = self.session(class_id=33, party=True), time.time()
        s.party.members[TANK].update(class_id=52)
        self.mobs(s, self.easy)
        k = self.keeper(s)
        real = k.comfort.forecast
        k.comfort.forecast = lambda room, team: replace(
            real(room, team), low=0.4, verdict=Verdict.DANGEROUS if room.id == self.easy.id else Verdict.HARD)
        far = max((r.middle for r in self.map.rooms.values() if self.easy.middle.distance(r.middle.x, r.middle.y) < 2400),
                  key=lambda at: self.easy.middle.distance(at.x, at.y))
        s.position = (far.x, far.y, far.z)
        self.assertGreater(s.distance(*s.players[TANK]), 900)
        k.tick(now)
        self.assertEqual((k.decide(now).kind, k.order.why), ("stand", "behind"))
        order = k.decide(now + 9)
        self.assertEqual((order.kind, order.why), ("go", "behind"))
        s.position = (order.spot.x, order.spot.y, order.spot.z)
        return s, k, now + 16

    def test_a_player_who_stays_is_stayed_with(self):
        """2026-12-25 18:53:34-18:54:23: out for another room, back for the player among the monsters, and out again."""
        s, k, now = self.left_behind()
        for t in range(0, 40, 4):
            k.tick(now + t)
            order = k.decide(now + t)
            self.assertEqual((order.kind, order.room), ("hit", self.easy.id), "with the player, in its room")

    def test_a_rest_beside_a_player_who_stays(self):
        s, k, now = self.left_behind()
        s.char.cur_hp = 900
        order = k.decide(now)
        self.assertEqual((order.kind, order.why), ("rest", "hp"))
        s.position = (order.spot.x, order.spot.y, order.spot.z)
        for t in (1, 12, 60):
            self.assertEqual(k.decide(now + t).kind, "rest", "it is not called back from its rest")
        s.char.cur_hp = s.char.max_hp
        self.assertEqual(k.decide(now + 61).kind, "hit")

    def test_the_room_of_a_player_is_free_again(self):
        def leaves(s, k):
            there = self.other_room(self.easy).middle
            s.players[TANK] = (there.x, there.y)

        def cleared(s, k):
            k.decide(k.stays_now)
            for m in list(s.char.radar.entries):
                del s.char.radar.entries[m]

        def told(s, k):
            k._heard_at = 0.0
            s.chat.append({"time": 1.0, "own": False, "channel": "party", "text": "йдемо далі", "object_id": TANK, "name": "x"})

        for how in (leaves, cleared, told):
            s, k, now = self.left_behind()
            k.stays_now = now
            self.assertEqual(k.fixed, self.easy.id)
            how(s, k)
            for t in range(1, 6):
                k.tick(now + t)
                k.decide(now + t)
            self.assertNotEqual(k.fixed, self.easy.id, how.__name__)

    def test_a_player_who_stays_does_not_hold_up_a_retreat(self):
        s, k, now = self.left_behind()
        s.char.cur_hp = 700
        k.listen(attack(100, s.char.object_id), now)
        k.tick(now)
        s.chat.append({"time": time.time() + 1, "own": False, "channel": "party", "text": "відходимо", "object_id": TANK, "name": "x"})
        k.tick(now + 1)
        self.assertIsNotNone(k.withdrawal)
        self.assertEqual(k.fixed, self.easy.id)

    def test_who_sat_down_stands_up_for_the_others(self):
        s, now = self.session(class_id=33, party=True), time.time()
        s.party.members[TANK].update(class_id=17, cur_hp=1500)
        self.mobs(s, self.easy)
        k = self.keeper(s)
        k.tick(now)
        k.decide(now)
        s.world.sitting = True
        s.players_sitting.add(TANK)  # it sat down with the one who leads
        order = k.decide(now + 1)
        s.position = (order.spot.x, order.spot.y, order.spot.z)
        k.act(order, None, lambda: False, now + 1)
        self.assertEqual(s.sent[-1], packets.build_request_action_use(0))
        s.world.sitting = False
        s.players_sitting.clear()
        self.assertEqual(k.decide(now + 2).kind, "hit")

    def test_a_leader_who_waits_for_someone_keeps_the_lead(self):
        for behind in (True, False):
            s, now = self.session(party=True), time.time()
            s.party.members[3] = {"name": "Late", "class_id": 7, "level": 49, "cur_hp": 1, "max_hp": 1, "pos": s.position}
            s.party.members[TANK].update(class_id=17)
            s.players[3] = (s.position[0] + (1500 if behind else 50), s.position[1])
            self.mobs(s, self.easy)
            k = self.keeper(s)
            for t in range(16):
                k.tick(now + t)
                k.leads(now + t)
            self.assertEqual(k.said, [] if behind else [WORDS["ask"]])

    def test_a_dry_healer_waits_only_where_it_is_needed(self):
        s, now = self.session(class_id=33, party=True), time.time()
        s.party.members[TANK].update(class_id=16, cur_mp=10, max_mp=900)
        k = self.keeper(s)
        k.tick(now)
        mates = k.mates()
        easy = self.easy
        alone = k.comfort.forecast(easy, [m for m in k.team(mates) if m.role != "healer"]).verdict
        self.assertEqual(k.unfit(easy, mates, now), "" if alone != Verdict.DANGEROUS else "mp")

    def test_says_it_goes_on_and_gives_time(self):
        s, now = self.session(class_id=33, party=True), time.time()
        s.char.p_atk = 900
        s.party.members[TANK].update(class_id=17)
        play, k = self.play(s, role="tank")
        k.killed[self.easy.id] = {900 + i: now for i in range(self.easy.count)}
        for t in range(int(NOTICE_S) + 6):
            play.tick(now + t)
            if play.walked and k.order.kind == "go":
                break
        self.assertGreaterEqual(t, NOTICE_S - 1)
        self.assertEqual(play.said.count("йдемо далі"), 1)

    def test_cut_off_from_the_party_it_runs_to_it(self):
        """2026-12-24: a rogue ran on into the next room when the tank turned round, and stood there until it died."""
        for far, runs in ((900, True), (200, False)):
            s, now = self.session(class_id=7, party=True), time.time()
            self.mobs(s, self.easy)
            s.party.members[TANK]["pos"] = (s.position[0] + far, s.position[1], s.position[2])
            s.players[TANK] = s.party.members[TANK]["pos"][:2]
            k = self.keeper(s)
            for m in (100, 101):
                k.listen(attack(m, s.char.object_id), now)
            k.tick(now)
            order = k.retreat(now, False)
            self.assertEqual(order is not None, runs)
            if runs:
                self.assertEqual((order.spot.x, order.spot.y), tuple(map(int, s.players[TANK])))

    def test_one_that_sets_off_beside_us_does_not_leave_us_cut_off(self):
        """2026-12-27: an archer stepped back from a monster, the tank beside it ran to where the archer was to go, into the room."""
        for later, runs in ((0.5, False), (4.0, True)):
            s, now = self.session(class_id=7, party=True), time.time()
            self.mobs(s, self.easy)
            x, y, z = s.position
            s.players[TANK] = (x + 60, y)
            k = self.keeper(s)
            k.tick(now)
            s.players[TANK] = (x + 460, y + 300)
            for m in (100, 101):
                k.listen(attack(m, s.char.object_id), now + later)
            k.tick(now + 0.5)
            k.tick(now + later)
            self.assertEqual(k.retreat(now + later, False) is not None, runs, later)

    def test_a_word_to_withdraw(self):
        s, now = self.session(party=True), time.time()
        self.mobs(s, self.easy)
        play, k = self.play(s)
        play.tick(now)
        for m in (100, 101):
            play.rooms.listen(attack(m, s.char.object_id), now)
        play.tick(now + 1)
        s.chat.append({"time": now + 1.5, "channel": "party", "object_id": TANK, "name": "Tank",
                       "text": "виходимо в коридор", "own": False})
        ticks = play.fighter.ticks
        for t in range(2, 8):
            play.tick(now + t)
        self.assertTrue(play.walked, play.note)
        self.assertEqual(self.map.label(play.walked[-1].x, play.walked[-1].y), PASSAGE)
        self.assertLess(play.fighter.ticks - ticks, 6, "the model is not asked while it withdraws")

    def test_the_hunter_alone_goes_by_the_same_rules(self):
        s, now = self.session(), time.time()
        self.mobs(s, self.easy)
        k = self.keeper(s)
        k.tick(now)
        engaged, walked = [], []
        h = Hunter.__new__(Hunter)
        h.session, h._pull, h._skip = s, (0, 0.0), {}
        h.fighter = SimpleNamespace(rooms=k, loot_near=lambda: False, engage=engaged.append)
        h.traveller = SimpleNamespace(nav=SimpleNamespace(move_to=lambda p, **kw: walked.append(p) or True))
        self.assertFalse(h._by_rooms(k, now, lambda: False, None))
        self.assertEqual(engaged, [100])
        s.char.cur_hp, h._pull = 500, (0, 0.0)
        self.assertTrue(h._by_rooms(k, now + 1, lambda: False, None))
        self.assertEqual(self.map.label(walked[-1].x, walked[-1].y), PASSAGE)
        s.char.cur_hp = 2600
        self.assertTrue(h._by_rooms(k, now + 2, lambda: False, {1}) or engaged == [100], "others than the quest's are left")

    def test_quick(self):
        s, now = self.session(), time.time()
        k = self.keeper(s)
        self.mobs(s, self.easy)
        k.tick(now)
        k.decide(now)
        t0 = time.perf_counter()
        for i in range(100):
            k.tick(now + i)
            k.decide(now + i)
        self.assertLess((time.perf_counter() - t0) / 100, 0.02)


if __name__ == "__main__":
    unittest.main()

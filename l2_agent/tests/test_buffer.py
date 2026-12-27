"""
The buffers beside the main character: the parking spot (``l2_agent.parking``), where the main character hunts
(``Pilot.lead``), the walk of a window (``l2_agent.walker``) and what a buffer does (``l2_agent.buffer``), on fakes.

Run from ``l2_agent/``: ``python -m unittest tests.test_buffer``.
"""

import math
import random
import time
import unittest
from types import SimpleNamespace

from l2_agent import buffer, buffrun, buffsets, parking, walker
from l2_agent.buffer import BufferPlay
from l2_agent.buffrun import BuffRun
from l2_agent.knowledge import Point
from l2_agent.pilot import Lead, Pilot
from l2_client import packets


class FakeGeo:
    """Flat dry ground everywhere; ``walls``: points no way leads to (within 100)."""

    def __init__(self, walls=(), open_field=False):
        self.walls = list(walls)
        self.open_field = open_field  # nothing stands between any two points: no search needed
        self.searches = 0

    def straight(self, a, b, strict=True):
        return self.open_field

    def height_near(self, x, y, z):
        return 0

    @staticmethod
    def cell(x, y):
        return int(x) // 16, int(y) // 16

    def wet(self, cx, cy, h):
        return False

    def find_path(self, a, b, danger=()):
        self.searches += 1
        if any(w.distance(b.x, b.y) < 100 for w in self.walls):
            return None
        return [a, b]


class FakeSession:
    """A character standing still until it is moved by hand (``at``); it notes what it sends."""

    def __init__(self, x=0, y=0, z=0):
        self.pos = (x, y, z)
        self.sent = []
        self.motion = None
        self.entries = {}
        self.players = {}
        self.compass_zone = 0x0F
        self.char = SimpleNamespace(radar=SimpleNamespace(entries=self.entries), cur_hp=1000.0, max_hp=1000,
                                    cur_mp=500.0, max_mp=500, class_id=0, level=40)
        self.world = SimpleNamespace(dead=False, sitting=False, char=self.char, cast_until=0.0, teleports=0)
        self.char.skills, self.char.buffs, self.char.object_id = [], [], 0
        self.conn = SimpleNamespace(character_name="me")
        self.items = {}
        self.party = None
        self.party_invite = None
        self.trade_request = None
        self.trade = None
        self.npcs = {}
        self.dialog = None
        self.own_windows = set()
        self.knowledge = SimpleNamespace(threats=lambda a, b, level, margin: [], npc=lambda npc_id: None)
        self.cfg = SimpleNamespace(account="main", server_ip="10.0.0.1")
        self.tickers = []

    @property
    def position(self):
        return self.pos

    def at(self, x, y, z=0):
        self.pos = (x, y, z)

    def distance(self, x, y):
        return math.hypot(self.pos[0] - x, self.pos[1] - y)

    def send(self, packet):
        self.sent.append(packet)

    def items_of(self, item_id):
        return [{"object_id": 900 + item_id}] if self.items.get(item_id) else []

    def item_count(self, item_id):
        return self.items.get(item_id, 0)

    @property
    def adena(self):
        return self.items.get(57, 0)


class ParkingTest(unittest.TestCase):
    """The spot keeps clear of the monsters, close to the hunt."""

    def test_away_from_the_monsters_and_close(self):
        centre = Point(10000, 10000, 0)
        spawns = [(10000 + 900, 10000, 0, 400.0)]  # east of the centre: its range and roaming reach ~2000
        spot = parking.choose(FakeGeo(), centre, spawns, [], rng=random.Random(1))
        self.assertIsNotNone(spot)
        self.assertGreater(math.hypot(spot.point.x - 10900, spot.point.y - 10000), 400 + parking.ROAM)
        self.assertLessEqual(centre.distance(spot.point.x, spot.point.y), parking.RINGS[1] + 1)
        self.assertGreaterEqual(spot.clearance, 0)

    def test_monsters_in_sight_count(self):
        centre = Point(0, 0, 0)
        seen = [(int(700 * math.cos(a)), int(700 * math.sin(a)), 0) for a in [k * math.pi / 4 for k in range(8)]]
        spot = parking.choose(FakeGeo(), centre, [], seen, rng=random.Random(2))
        self.assertIsNotNone(spot)
        nearest = min(math.hypot(spot.point.x - x, spot.point.y - y) for x, y, _ in seen)
        self.assertGreaterEqual(nearest, parking.SEEN_RANGE + parking.SEEN_MARGIN)

    def test_other_floors_do_not_count(self):
        spawns = [(300, 0, 2000, 3000.0)]  # far above: another floor
        self.assertIsNotNone(parking.choose(FakeGeo(), Point(0, 0, 0), spawns, [], rng=random.Random(3)))

    def test_none_when_surrounded(self):
        spawns = [(0, 0, 0, 3000.0)]
        self.assertIsNone(parking.choose(FakeGeo(), Point(0, 0, 0), spawns, [], rng=random.Random(4)))

    def test_banned_and_unreachable_spots_are_skipped(self):
        centre = Point(0, 0, 0)
        first = parking.choose(FakeGeo(), centre, [], [], rng=random.Random(5)).point
        again = parking.choose(FakeGeo(walls=[first]), centre, [], [], rng=random.Random(5)).point
        self.assertGreater(first.distance(again.x, again.y), 50)
        banned = parking.choose(FakeGeo(), centre, [], [], banned=[first], rng=random.Random(5)).point
        self.assertGreaterEqual(first.distance(banned.x, banned.y), parking.BANNED)

    def test_close_in_a_town(self):
        spot = parking.choose(FakeGeo(), Point(0, 0, 0), [], [], town=True, rng=random.Random(6))
        self.assertLessEqual(math.hypot(spot.point.x, spot.point.y), max(parking.TOWN_RINGS) + 1)


class LeadTest(unittest.TestCase):
    """Where the main character hunts."""

    def test_settles_and_leaves(self):
        lead = Lead()
        s = lead.session = FakeSession(5000, 5000)
        now = 1000.0
        for k in range(40):  # running: 150 a second
            s.at(5000 + 150 * k, 5000)
            lead.note(now + k)
        self.assertIsNone(lead.centre(now + 39))
        for k in range(40, 90):  # hunting round a place
            s.at(7000 + 300 * math.cos(k), 5000 + 300 * math.sin(k))
            lead.note(now + k)
        centre = lead.centre(now + 89)
        self.assertIsNotNone(centre)
        self.assertLess(centre.distance(7000, 5000), 200)
        s.at(7000 + 1200, 5000)  # farther than the 300 round it, closer than LEFT_RADIUS
        self.assertIs(lead.centre(now + 90), centre, "a pull a little farther does not end the hunt")
        s.at(7000 + 2000, 5000)
        self.assertIsNone(lead.centre(now + 91))


class WalkerTest(unittest.TestCase):
    """The walk of a window, a step at a time."""

    def test_walks_turn_by_turn_and_arrives(self):
        s = FakeSession()
        w = walker.Walker(s, FakeGeo(), None)
        w.go(Point(2000, 0, 0))
        self.assertEqual(w.state, walker.WALKING)
        self.assertEqual(len(s.sent), 1)
        s.at(1990, 0)
        self.assertEqual(w.step(time.time()), walker.ARRIVED)

    def test_stalled_walk_searches_again_then_gives_up(self):
        s, geo = FakeSession(), FakeGeo()
        w = walker.Walker(s, geo, None)
        w.go(Point(2000, 0, 0))
        start = time.time()
        w.step(start + 0.1)  # where it stands: the progress is measured from here
        w.step(start + 1.5)
        self.assertGreaterEqual(len(s.sent), 2, "the leg is sent again when nothing moves")
        w.step(start + walker.STALL_S + 0.5)
        self.assertEqual(geo.searches, 2, "searched again once")
        w.step(start + walker.STALL_S + 0.6)
        w.step(start + 2 * walker.STALL_S + 1.0)
        self.assertEqual(w.state, walker.STUCK)

    def test_a_close_new_goal_keeps_the_walk(self):
        s, geo = FakeSession(), FakeGeo()
        w = walker.Walker(s, geo, None)
        w.go(Point(2000, 0, 0))
        w.go(Point(2050, 30, 0))
        self.assertEqual(geo.searches, 1)
        w.go(Point(5000, 0, 0))
        self.assertEqual(geo.searches, 2)

    def test_no_search_across_an_open_field(self):
        s, geo = FakeSession(), FakeGeo(open_field=True)
        w = walker.Walker(s, geo, None)
        w.go(Point(2000, 0, 0))
        self.assertEqual((w.state, geo.searches), (walker.WALKING, 0))

    def test_a_moving_goal_far_off_is_followed_without_a_new_route(self):
        s, geo = FakeSession(), FakeGeo(open_field=True)
        w = walker.Walker(s, geo, None)
        w.go(Point(4000, 0, 0))
        sent = len(s.sent)
        w.go(Point(4000, 500, 0))  # 500 off, an eighth of the way: on to it straight
        self.assertEqual(w.goal, Point(4000, 500, 0))
        self.assertEqual(len(s.sent), sent + 1, "the new leg is sent at once")
        geo.open_field = False
        w.go(Point(4000, 2500, 0))  # far off the way: a new route
        self.assertEqual(geo.searches, 1)


class BufferFixture(unittest.TestCase):
    """A main character, a buffer window and a pilot that searches at once."""

    def setUp(self):
        self.main = FakeSession(10000, 10000)
        self.me = FakeSession(10000 + 2000, 10000)
        win = SimpleNamespace(account="buf1", session=self.me)
        self.pilot = Pilot([win], geo=FakeGeo())
        self.pilot.pool.shutdown()
        self.pilot.pool = None  # searches at once (Walker) ...
        self.pilot.attach(self.main)
        self.play = BufferPlay(win, self.pilot, rng=random.Random(7))

    def spot_now(self, centre):
        # ... and the spot search too
        self.pilot._spot = (centre, parking.choose(FakeGeo(), centre, [], [], rng=random.Random(8)).point, time.time())


class BufferTest(BufferFixture):
    """Follow, park, defend."""

    def test_follows_the_main_character_on_the_move(self):
        self.play.step(time.time())
        self.assertEqual(self.play.state, buffer.FOLLOW)
        self.assertTrue(self.play.walker.busy)
        goal = self.play.walker.goal
        self.assertLess(self.main.distance(goal.x, goal.y), buffer.FOLLOW_FAR)

    def test_parks_and_sits_while_the_main_character_hunts(self):
        centre = Point(10000, 10000, 0)
        self.pilot.lead._centre = centre
        self.spot_now(centre)
        now = time.time()
        self.play.step(now)
        self.assertEqual(self.play.state, buffer.TO_SPOT)
        spot = self.play.spot
        self.me.at(spot.x, spot.y)
        self.play.step(now + 1)
        self.assertEqual(self.play.state, buffer.PARKED)
        self.me.sent.clear()
        self.play.step(now + 20)
        self.assertTrue(self.me.sent, "sits down after a while")

    def test_defends_by_running_to_the_main_character(self):
        centre = Point(10000, 10000, 0)
        self.pilot.lead._centre = centre
        self.spot_now(centre)
        now = time.time()
        self.play.step(now)
        spot = self.play.spot
        self.me.at(spot.x, spot.y)
        self.play.step(now + 1)
        self.me.entries[77] = {"name": "Wolf", "x": spot.x + 50, "y": spot.y, "z": 0, "attacking_me_until": now + 60}
        self.me.char.cur_hp = 400.0
        self.me.items[1061] = 3
        self.play.step(now + 2)
        self.assertEqual(self.play.state, buffer.DEFEND)
        self.assertEqual(self.play.potions, 1)
        self.assertEqual(self.pilot.calls[-1][2], [77])
        self.assertEqual(len(self.pilot.banned), 1)
        self.assertIsNone(self.pilot._spot, "the spot is given up")
        self.assertLess(self.main.distance(self.play.walker.goal.x, self.play.walker.goal.y), 1)
        self.play.step(now + 3)
        self.assertEqual(self.play.potions, 1, "not a second potion at once")

    def test_runs_off_when_nobody_helps(self):
        now = time.time()
        self.play.step(now)
        x, y, _ = self.me.position
        self.me.entries[77] = {"name": "Watchman", "x": x - 50, "y": y, "z": 0, "attacking_me_until": now + 600}
        self.play.step(now + 1)
        self.assertEqual(self.play.state, buffer.DEFEND)
        self.play.step(now + 1 + buffer.FLEE_AFTER_S[1] + 0.5)
        goal = self.play.walker.goal
        self.assertGreater(goal.x - x, buffer.FLEE_FAR - 1, "away from the attacker")
        self.assertEqual(len(self.pilot.calls), 1, "one call for help, not one a step")

    def test_waits_when_the_main_character_is_far(self):
        self.me.at(10000 + 9000, 10000)
        self.play.step(time.time())
        self.assertEqual(self.play.state, buffer.FAR_AWAY)

    def test_dead_buffer_goes_to_town_later(self):
        self.me.world.dead = True
        now = time.time()
        self.play.step(now)
        self.assertEqual(self.play.state, buffer.DEAD)
        self.assertFalse(self.me.sent)
        self.play.step(now + 30)
        self.assertEqual(len(self.me.sent), 1)



class BuffsetsTest(unittest.TestCase):
    """What a buffer casts."""

    def test_dances_for_a_fighter(self):
        out = buffsets.for_class({271, 274, 275, 272, 1}, main_is_mystic=False)
        self.assertEqual([b.skill_id for b in out], [271, 274, 275])
        self.assertTrue(all(b.party for b in out))

    def test_mystic_buffs_on_the_target(self):
        out = buffsets.for_class({1068, 1040, 1085, 1011}, main_is_mystic=False)
        self.assertEqual([b.skill_id for b in out], [1068, 1040])
        self.assertFalse(any(b.party for b in out))
        self.assertEqual([b.skill_id for b in buffsets.for_class({1068, 1040, 1085}, True)], [1085, 1040])


class BuffingTest(BufferFixture):
    """The main character comes for its buffs."""

    def setUp(self):
        super().setUp()
        self.main.char.object_id = 5
        self.main.conn = SimpleNamespace(character_name="Main")
        self.me.at(10000 + 150, 10000)
        self.me.char.skills = [{"id": 271, "level": 1}, {"id": 274, "level": 1}]
        self.window = self.play.window
        self.window.up, self.window.role = True, self.play

    def request(self):
        self.pilot.request_buffs(5, self.play.offer)
        self.pilot.request["buffers"] = ["buf1"]

    def cast_sent(self):
        return [p for p in self.me.sent if p in (packets.build_use_skill(271), packets.build_use_skill(274))]

    def test_dances_after_joining_the_party_then_leaves_it(self):
        self.request()
        now = time.time()
        self.play.step(now)
        self.assertEqual(self.play.state, buffer.BUFFING)
        self.assertFalse(self.cast_sent(), "no dance before it is in the party")
        self.me.party_invite = {"name": "Main", "received": now}
        self.play.step(now + 0.2)
        self.assertIn(packets.build_answer_join_party(True), self.me.sent)
        self.me.party = SimpleNamespace(leader_id=5, members={})
        self.play.step(now + 0.4)
        self.assertEqual(self.cast_sent(), [packets.build_use_skill(271)])
        self.me.world.cast_until = now + 3.0  # the server shows the cast
        self.play.step(now + 1.0)
        self.play.step(now + 3.1)
        self.assertEqual(self.play.casts, 1)
        self.play.step(now + 3.2)
        self.assertEqual(self.cast_sent()[-1], packets.build_use_skill(274))
        self.play.step(now + 3.2 + buffer.CAST_START_S + 0.1)  # this one never starts (no MP)
        self.assertEqual(self.play.failed_casts, 1)
        self.play.step(now + 6)
        self.assertTrue(self.pilot.request_done())
        self.assertIn(packets.build_withdraw_party(), self.me.sent)

    def test_gets_up_before_the_first_dance(self):
        self.request()
        self.me.party = SimpleNamespace(leader_id=5, members={})
        self.me.world.sitting = True
        now = time.time()
        self.play.step(now)
        self.play.step(now + 0.3)
        self.assertEqual(self.me.sent.count(packets.build_request_action_use(0)), 1, "one stand-up, not a toggle")
        self.me.world.sitting = False  # the server shows it standing
        self.play.step(now + 1.0)
        self.assertFalse(self.cast_sent(), "the server refuses a skill while it gets up")
        self.play.step(now + buffer.STAND_UP_S + 0.1)
        self.assertEqual(self.cast_sent(), [packets.build_use_skill(271)])

    def test_buffs_on_the_target_need_no_party(self):
        self.me.char.skills = [{"id": 1068, "level": 3}]
        self.request()
        now = time.time()
        self.play.step(now)
        x, y, z = self.me.position
        self.assertEqual(self.me.sent[-1], packets.build_action(5, x, y, z))
        self.play.step(now + 0.2)
        self.assertEqual(self.me.sent[-1], packets.build_use_skill(1068))

    def test_comes_closer_first(self):
        self.me.at(10000 + 2500, 10000)
        self.request()
        self.play.step(time.time())
        self.assertTrue(self.play.walker.busy)
        self.assertFalse(self.cast_sent())

    def test_turns_down_strangers(self):
        now = time.time()
        self.me.party_invite = {"name": "Stranger", "received": now}
        self.play.step(now + 0.5)
        self.assertIsNotNone(self.me.party_invite)
        self.play.step(now + buffer.DECLINE_AFTER_S[1] + 0.1)
        self.assertIn(packets.build_answer_join_party(False), self.me.sent)


class BuffRunTest(unittest.TestCase):
    """When the main character goes for its buffs."""

    def setUp(self):
        self.s = FakeSession()
        self.s.char.object_id = 5
        offer = [buffsets.Buff(271, True), buffsets.Buff(274, True)]
        role = SimpleNamespace(offer=offer, ready=True)
        self.pilot = SimpleNamespace(ready_buffers=lambda: [SimpleNamespace(role=role)],
                                     offered=lambda mystic: offer, calls=[])
        self.run = BuffRun(SimpleNamespace(session=self.s), self.pilot, random.Random(1))

    def test_due_when_the_dances_are_gone_or_ending(self):
        now = time.time()
        self.assertTrue(self.run.due(now))
        self.s.char.buffs = [{"skill_id": 271, "duration": 100}, {"skill_id": 274, "duration": 100}]
        self.assertFalse(self.run.due(now))
        self.assertTrue(self.run.due(now + 95), "about to end")

    def test_a_party_play_stops_for_it_when_due_or_called(self):
        now = time.time()
        self.assertTrue(self.run.wanted_now(now))
        self.run._next_at = now + 30
        self.assertFalse(self.run.wanted_now(now))
        self.pilot.calls = [(now - 2, "buf", [77])]
        self.assertTrue(self.run.wanted_now(now), "a buffer calls for help")

    def test_the_leader_of_a_party_of_others_goes_for_them(self):
        self.s.party = SimpleNamespace(leader_id=5, members={9: {"name": "Other"}})
        self.assertTrue(self.run.due(time.time()))

    def test_not_in_a_party_of_others(self):
        self.s.party = SimpleNamespace(leader_id=9, members={9: {"name": "Other"}})
        self.assertFalse(self.run.due(time.time()))
        self.s.party = SimpleNamespace(leader_id=9, members={9: {"name": "buf"}})
        self.s.own_windows = {"buf"}
        self.assertTrue(self.run.due(time.time()), "a party of its own buffers is no hindrance")

    def test_not_again_at_once_and_not_without_buffers(self):
        self.run._next_at = time.time() + 30
        self.assertFalse(self.run.due(time.time()))
        self.run._next_at = 0
        self.pilot.ready_buffers = lambda: []
        self.assertFalse(self.run.due(time.time()))

    def test_a_dance_that_never_comes_is_not_asked_for_a_while(self):
        now = time.time()
        self.s.char.buffs = [{"skill_id": 274, "duration": 120}]
        self.run._missed[271] = now + buffrun.MISSED_S  # a run did not bring it (a BD without dual swords)
        self.assertEqual([b.skill_id for b in self.run.wanted(now)], [274])
        self.assertFalse(self.run.due(now), "the one it can get is fresh")
        self.assertTrue(self.run.due(now + 110))
        self.assertEqual(len(self.run.wanted(now + buffrun.MISSED_S + 1)), 2)


class HuntTeleportedTest(unittest.TestCase):
    """The server puts the character elsewhere alive (a zone that sends players out): the hunt there is over."""

    def _hunter(self, jump_to: tuple[int, int]):
        from l2_agent.hunting import Hunter
        from l2_agent.journal import Journal

        world = SimpleNamespace(dead=False, teleports=0, home=None, target_alive=lambda: False,
                                events=SimpleNamespace(kills=0, items_picked=0))
        s = SimpleNamespace(world=world, journal=Journal(), position=(12500, 145300, -2880), pumps=0)

        def pump(_dt):
            s.pumps += 1
            if s.pumps == 3:
                world.teleports += 1
                s.position = (*jump_to, -3100)

        s.pump = pump
        s.distance = lambda x, y: math.hypot(s.position[0] - x, s.position[1] - y)
        fighter = SimpleNamespace(session=s, deaths=0, loot_left=0, loot_refused=0, ready=lambda *a: False,
                                  attackers=lambda *a: [], loot_near=lambda: False,
                                  rooms=SimpleNamespace(tick=lambda now: False, own_rest=lambda on: None))
        h = Hunter.__new__(Hunter)
        h.session, h.fighter, h.between, h._to_spoil, h._to_sweep = s, fighter, None, set(), {}
        return h

    def test_ends_when_put_far_off(self):
        h = self._hunter((19016, 145096))
        result = h.hunt(Point(12550, 145316, -2882), until=lambda: False, timeout=5.0)
        self.assertEqual(result.reason, "teleported")
        self.assertLess(h.session.pumps, 10)

    def test_a_short_hop_keeps_hunting(self):
        h = self._hunter((12900, 145300))
        result = h.hunt(Point(12550, 145316, -2882), until=lambda: h.session.pumps >= 20, timeout=5.0)
        self.assertEqual(result.reason, "done")

if __name__ == "__main__":
    unittest.main()

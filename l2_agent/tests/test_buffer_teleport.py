"""
The buffers after the main character's jumps (pilot route, window trip), its supplies by trade, the hole and the
pause after quick failures, and the own windows in the mind's state.
"""

import random
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from test_buffer import FakeGeo, FakeSession

from l2_agent import buffer, escort, windowtrip
from l2_agent.buffer import BufferPlay
from l2_agent.character import Character
from l2_agent.knowledge import Point
from l2_agent.mind.cli import render
from l2_agent.pilot import Departure, Lead, Pilot
from l2_agent.session import Dialog, Link, Npc, Trade
from l2_agent.travel import HOLE_TIMES, UNSTUCK_TRIES, Traveller
from l2_client import packets

GATEKEEPER = 30080


class Fixture(unittest.TestCase):
    """A main character, a buffer beside it and a pilot whose searches are done at once."""

    def setUp(self):
        self.main = FakeSession(10000, 10000)
        self.main.char.object_id = 5
        self.me = FakeSession(10200, 10000)
        self.win = SimpleNamespace(account="buf1", session=self.me, up=True)
        self.pilot = Pilot([self.win], geo=FakeGeo())
        self.pilot.pool.shutdown()
        self.pilot.pool = None
        self.pilot.attach(self.main)
        self.play = BufferPlay(self.win, self.pilot, rng=random.Random(7))
        self.win.role = self.play
        self.pilot.lead.note(time.time())  # the teleports so far

    def jump(self, kind="gatekeeper", to=(60000, 60000), **details):
        """The main character jumps from where it stands (beside the gatekeeper) to ``to``."""
        x, y, z = self.main.position
        if kind:
            self.pilot.lead.leaving(Departure(kind, Point(x, y, z), **details))
        self.main.world.teleports += 1
        self.main.at(*to)
        self.pilot.lead.note(time.time())


class LeadRouteTest(Fixture):
    """The pilot knows each jump of the main character and what kind it was."""

    def test_a_told_jump_and_an_untold_one(self):
        self.jump(npc_id=GATEKEEPER, destination="Cruma Tower", fee=4000)
        self.jump(kind=None, to=(80000, 80000))  # a respawn: nobody told
        route = self.pilot.lead.route
        self.assertEqual([d.kind for d in route], ["gatekeeper", "escape"])
        self.assertEqual(route[0].destination, "Cruma Tower")
        self.assertEqual((route[0].end.x, route[0].end.y), (60000, 60000))
        self.assertEqual(self.pilot.lead.jumps, 2)

    def test_an_old_word_is_not_taken_for_a_later_jump(self):
        lead = self.pilot.lead
        lead.leaving(Departure("gatekeeper", Point(0, 0, 0), destination="Giran"))
        lead.pending.at -= 120.0
        self.jump(kind=None)
        self.assertEqual(lead.route[-1].kind, "escape")

    def test_a_new_session_is_no_jump(self):
        lead = Lead()
        lead.session = FakeSession()
        lead.session.world.teleports = 4
        lead.note(1.0)
        self.assertEqual(lead.jumps, 0)


class TripTest(Fixture):
    """The buffer makes the jumps after the main character."""

    def gatekeeper_here(self, listing_first=False):
        self.me.npcs[700] = Npc(700, GATEKEEPER, 10050, 10000, 0, False, False, time.time())
        place = Link("bypass", "npc_700_teleport NORMAL 9", "Cruma Tower - 4000 Adena")
        first = [Link("bypass", "npc_700_showTeleports", "Teleport")]
        self.pages = [[place]] if listing_first else [first, [place]]

    def answer(self):
        """The server's answer to what the buffer sent last: the next page."""
        if self.pages:
            self.me.dialog = Dialog(700, "<html/>", 1e12 + len(self.pages), self.pages.pop(0))

    def test_follows_a_gatekeeper_jump(self):
        self.gatekeeper_here()
        self.me.items[57] = 10000
        self.jump(npc_id=GATEKEEPER, destination="Cruma Tower", fee=4000)
        now = time.time()
        self.play.step(now)
        self.assertEqual(self.play.state, buffer.TRIP)
        trip = self.play.trip
        self.assertEqual(trip.legs[0].destination, "Cruma Tower")
        self.assertEqual(self.play.walker.goal, trip.legs[0].start, "walks to where the main character talked")
        self.me.at(10020, 10000)
        for k in range(1, 6):  # there: clicks, the pages come
            self.play.step(now + k)
            self.answer()
        self.assertEqual(trip._phase, "teleport")
        self.assertIn(b"npc_700_teleport NORMAL 9", b"".join(self.me.sent).replace(b"\x00", b""))
        self.me.world.teleports += 1
        self.me.at(60100, 60000)
        self.play.step(now + 7)
        self.assertEqual(trip.done, 1)
        self.play.step(now + 12)
        self.assertIsNone(self.play.trip)
        self.assertEqual(self.play.jumps, self.pilot.lead.jumps)
        self.assertNotEqual(self.play.state, buffer.TRIP)
        self.assertTrue(self.pilot.caught_up())

    def test_no_fare_strands_it_and_holds_the_main_character(self):
        self.gatekeeper_here()
        self.jump(npc_id=GATEKEEPER, destination="Cruma Tower", fee=4000)
        self.play.step(time.time())
        self.play.step(time.time() + 1)
        self.assertEqual(self.play.state, buffer.STRANDED)
        self.assertEqual(self.pilot.stranded(), [self.win])
        e = escort.Escort(SimpleNamespace(session=self.main), self.pilot, random.Random(1))
        self.assertFalse(e.may_leave())

    def test_follows_a_scroll_of_escape(self):
        self.me.items[windowtrip.SCROLL_OF_ESCAPE] = 3
        self.jump(kind="escape")
        now = time.time()
        for k in range(3):
            self.play.step(now + k)
        self.assertEqual(self.play.trip._phase, "cast")
        self.assertTrue(self.me.sent)
        self.me.world.teleports += 1
        self.play.step(now + 4)
        self.assertEqual(self.play.trip.done, 1)

    def test_no_scroll_takes_the_long_way(self):
        self.jump(kind="escape")
        now = time.time()
        for k in range(3):
            self.play.step(now + k)
        self.assertEqual(self.play.state, buffer.TRIP)
        self.assertEqual(self.play.trip._phase, "cast")
        self.assertGreater(self.play.trip._until - now, 300, "/unstuck: a long cast")

    def test_close_to_the_main_character_already_it_needs_no_trip(self):
        self.jump(kind="escape", to=(10300, 10000))
        self.play.step(time.time())
        self.assertIsNone(self.play.trip)
        self.assertEqual(self.play.jumps, 1)


class TradeTest(Fixture):
    """The main character hands the buffer adena and scrolls; the buffer takes them."""

    def test_the_buffer_takes_the_main_characters_trade_only(self):
        now = time.time()
        self.me.trade_request = (5, now)
        self.play.step(now)
        self.assertIsNone(self.me.trade_request)
        self.me.trade = Trade(5)
        self.me.trade.other = [{"object_id": 1, "item_id": 57, "count": 100000}]
        self.me.sent.clear()
        self.play.step(now + 1)
        self.assertFalse(self.me.sent, "not before the main character pressed OK")
        self.me.trade.other_ok = True
        self.play.step(now + 2)
        self.assertEqual(len(self.me.sent), 1)
        self.assertEqual(self.play.trades, 1)

    def test_it_stands_still_while_the_main_character_comes_to_trade(self):
        self.main.at(11500, 10000)  # on the move, 1300 off
        self.pilot.trading = "buf1"
        self.play.step(time.time())
        self.assertFalse(self.play.walker.busy)
        self.pilot.trading = None
        self.play.step(time.time() + 1)
        self.assertTrue(self.play.walker.busy, "follows again")

    def test_a_strangers_trade_is_turned_down(self):
        now = time.time()
        self.me.trade_request = (99, now)
        self.play.step(now)
        self.assertIsNotNone(self.me.trade_request, "not at once")
        self.play.step(now + 10)
        self.assertIsNone(self.me.trade_request)

    def test_what_is_given_is_what_the_main_character_can_spare(self):
        e = escort.Escort(SimpleNamespace(session=self.main), self.pilot, random.Random(1))
        self.main.items.update({57: 120_000, windowtrip.SCROLL_OF_ESCAPE: 6})
        self.assertEqual(e.needs(self.win), (70_000, 4))
        self.main.items[57] = 51_000  # no walk for a thousand
        self.assertEqual(e.needs(self.win), (0, 4))
        self.me.items.update({57: 60_000, windowtrip.SCROLL_OF_ESCAPE: 5})
        self.assertEqual(e.needs(self.win), (0, 0))
        self.me.items[windowtrip.SCROLL_OF_ESCAPE] = 1
        self.assertEqual(e.scrolls_wanted(), 9)


class EscortWaitTest(Fixture):
    """After a jump the main character waits for its buffers."""

    def test_waits_until_they_caught_up(self):
        waited = []

        def wait_until(cond, timeout):
            waited.append(timeout)
            self.play.jumps = self.pilot.lead.jumps
            self.me.at(*self.main.position)
            return cond()

        self.main.wait_until = wait_until
        c = SimpleNamespace(session=self.main, fighter=SimpleNamespace(attackers=lambda: []))
        e = escort.Escort(c, self.pilot, random.Random(1))
        self.main.world.teleports += 1
        self.main.at(60000, 60000)
        e.after_jump()
        self.assertEqual(len(waited), 1)
        self.assertTrue(self.pilot.caught_up())
        e.after_jump()
        self.assertEqual(len(waited), 1, "with it already: no wait")


class ObserverTest(unittest.TestCase):
    """The traveller tells its observer of a scroll read, before and after."""

    def test_escape_is_told(self):
        from l2_agent.journal import Journal  # noqa: PLC0415

        told = []
        s = FakeSession(1000, 1000)
        s.items[windowtrip.SCROLL_OF_ESCAPE] = 1
        s.world.events = SimpleNamespace(deaths=0)
        s.journal = Journal()
        s.idle = lambda t: None

        def wait_until(cond, t):
            s.world.teleports += 1
            return cond()

        s.wait_until = wait_until
        t = Traveller.__new__(Traveller)
        t.session, t.nav = s, SimpleNamespace(stand_up=lambda: None)
        t.observer = SimpleNamespace(leaving=lambda kind, **k: told.append(("leaving", kind)),
                                     after_jump=lambda: told.append(("after", None)))
        t.fighter = SimpleNamespace(attackers=lambda: [])
        self.assertTrue(t.escape())
        self.assertEqual(told, [("leaving", "escape"), ("after", None)])


class HoleTest(unittest.TestCase):
    """No way from the same spot again and again: the character gets out."""

    def traveller(self):
        t = Traveller.__new__(Traveller)
        t.session = FakeSession(1000, 1000)
        from collections import deque  # noqa: PLC0415
        t._no_ways, t._got_out_at = deque(maxlen=HOLE_TIMES), 0.0
        t.outs = 0

        def out():
            t.outs += 1
            t._got_out_at = time.time()
            t._no_ways.clear()
            return True

        t._get_out = out
        return t

    def unstuck(self, happens):
        """``happens(cast, seconds into it, clock, state)`` at every half second of an /unstuck; (worked, state)."""
        from l2_agent.journal import Journal  # noqa: PLC0415

        t, state = self.traveller(), SimpleNamespace(now=1000.0, casts=0, attackers=[], fights=0, sent=[], stood=[])
        s = t.session
        t.frozen, t.observer = False, None
        t.nav = SimpleNamespace(stand_up=lambda: state.stood.append(state.now))

        def defend(timeout, or_run=False):
            state.fights, state.attackers = state.fights + 1, []

        t.fighter = SimpleNamespace(attackers=lambda: state.attackers, outclassed=lambda: False, runs_on=lambda: False, defend=defend)
        s.journal, s.idle, s.cast_broken_at, s.world.dead = Journal(), lambda _s: None, 0.0, False
        s.world.cast_until = 0.0
        s.send = state.sent.append

        def wait_until(cond, seconds):
            state.casts, began = state.casts + 1, state.now
            while not cond() and state.now < began + seconds:
                state.now += 0.5
                happens(state.casts, state.now - began, state, s)

        s.wait_until = wait_until
        with mock.patch("l2_agent.travel.time.time", lambda: state.now):
            return t._unstuck(), t.frozen, state

    def test_who_is_held_fast_is_known(self):
        """2026-12-26: a character stood for hours, no step, scroll or /unstuck moved it."""
        ok, frozen, state = self.unstuck(lambda *_: None)
        self.assertEqual((ok, frozen, state.casts), (False, True, 1))

    def test_a_monster_stops_the_cast_and_is_fought(self):
        """2026-12-27: the cast went on for the server, the character could not strike back and died of one monster."""
        def happens(cast, at, state, s):
            if cast == 1 and at == 38.0:
                state.attackers = [1]
            if cast == 2 and at == 300.0:
                s.world.teleports += 1

        ok, frozen, state = self.unstuck(happens)
        self.assertEqual((ok, frozen, state.casts, state.fights), (True, False, 2, 1))
        self.assertIn(packets.build_target_cancel(cast_too=True), state.sent)

    def test_monsters_for_ever(self):
        def happens(cast, at, state, s):
            if at == 10.0:
                state.attackers = [1]

        ok, frozen, state = self.unstuck(happens)
        self.assertEqual((ok, frozen, state.casts), (False, False, UNSTUCK_TRIES))

    def test_a_blow_breaks_the_cast(self):
        def happens(cast, at, state, s):
            if at == 10.0:
                s.cast_broken_at = state.now

        self.assertLess(self.unstuck(happens)[2].now, 1000.0 + 20 * UNSTUCK_TRIES)

    def test_the_word_before_the_cast_does_not_break_it(self):
        """2026-12-27: the server's /unstuck sends MagicSkillCanceled, then its cast of five minutes."""
        def happens(cast, at, state, s):
            if at == 0.5:
                s.cast_broken_at, s.world.cast_until = state.now, state.now + 300.0
            if at == 300.0:
                s.world.teleports += 1

        ok, frozen, state = self.unstuck(happens)
        self.assertEqual((ok, frozen, state.casts), (True, False, 1))

    def test_a_blow_breaks_the_cast_that_began(self):
        def happens(cast, at, state, s):
            if at == 0.5:
                s.cast_broken_at, s.world.cast_until = state.now, state.now + 300.0
            if at == 10.0:
                s.cast_broken_at = s.world.cast_until = state.now

        ok, frozen, state = self.unstuck(happens)
        self.assertEqual((ok, frozen, state.casts), (False, False, UNSTUCK_TRIES))
        self.assertLess(state.now, 1000.0 + 20 * UNSTUCK_TRIES)

    def test_the_third_time_it_gets_out(self):
        t = self.traveller()
        self.assertFalse(t.no_way())
        self.assertFalse(t.no_way())
        self.assertTrue(t.no_way())
        self.assertEqual(t.outs, 1)
        for _ in range(3):
            t.no_way()
        self.assertEqual(t.outs, 1, "not again at once")

    def test_one_target_out_of_reach_is_no_hole(self):
        t = self.traveller()
        for _ in range(5):
            t.no_way(Point(1500, 1000, 0))
        self.assertEqual(t.outs, 0)
        t.no_way(Point(1000, 2000, 0))
        t.no_way(Point(3000, 1000, 0))
        self.assertEqual(t.outs, 1, "three targets, none in reach")

    def test_from_different_spots_it_is_no_hole(self):
        t = self.traveller()
        for k in range(3):
            t.session.at(1000 + 1000 * k, 1000)
            t.no_way()
        self.assertEqual(t.outs, 0)


class PaceTest(unittest.TestCase):
    """Quick steps in a row: a pause that grows, up to a limit; a step that took a while ends it."""

    def test_who_is_hit_fights_back(self):
        """2026-12-26: no way anywhere and a monster at it: 900 choices in two minutes, none to fight."""
        done, runs = [], False
        c = SimpleNamespace(left_offline=False, _quick_fails=3, rng=random.Random(1), in_fight=True,
                            fighter=SimpleNamespace(defend=lambda timeout, or_run: done.append("defend"),
                                                    runs_on=lambda: runs, shake_off=lambda: done.append("runs off")),
                            session=SimpleNamespace(wait_until=lambda cond, t: None, idle=lambda t: done.append(t),
                                                    world=SimpleNamespace(dead=False)))
        Character._pace(c, False, 0.0)
        self.assertEqual(done, ["defend", 1.0])
        done[:], runs = [], True  # one it does not stand up to
        Character._pace(c, False, 0.0)
        self.assertEqual(done, ["defend", "runs off", 1.0])

    def test_no_pause_for_one_that_left_an_offline_store(self):
        c = SimpleNamespace(left_offline=True, _quick_fails=3, session=None)
        Character._pace(c, True, 0.0)

    def test_pauses_grow(self):
        waits = []
        c = SimpleNamespace(left_offline=False, _quick_fails=0, rng=random.Random(1), in_fight=False,
                            session=SimpleNamespace(wait_until=lambda cond, t: waits.append(t)))
        for _ in range(8):
            Character._pace(c, False, 0.1)
        self.assertEqual(len(waits), 7, "the first quick failure goes on at once")
        self.assertLess(waits[0], waits[3])
        self.assertLessEqual(max(waits), 30.0 * 1.3)
        Character._pace(c, True, 0.1)
        self.assertEqual(c._quick_fails, 9, "a step that did nothing at once counts as well")
        c._quick_fails = 2000
        Character._pace(c, False, 0.1)  # 2026-12-27: past the 1025th the power overflowed and the agent went down
        Character._pace(c, True, 30.0)
        self.assertEqual(c._quick_fails, 0)
        Character._pace(c, False, 60.0)
        self.assertEqual(c._quick_fails, 0, "a long step that failed is no spin")


class CompanionsTest(Fixture):
    """The mind's state names the windows as the character's own, not as people or a party."""

    def test_companions_and_their_line(self):
        self.me.conn.character_name = "Velkara"
        self.me.char.class_id = 34
        comp = self.pilot.companions()
        self.assertEqual(comp[0]["name"], "Velkara")
        self.assertEqual(comp[0]["role"], "buffer")
        self.assertEqual(comp[0]["distance"], 200)
        status = {"name": "Main", "class_id": 4, "level": 34, "hp": [1, 1], "mp": [1, 1], "cp": [1, 1], "adena": 1,
                  "items": {"healing_potions": 0, "soulshot_d": 0, "spiritshot_d": 0, "blessed_spiritshot_d": 0,
                            "mana_potions": 0, "scroll_of_escape": 0},
                  "position": [0, 0, 0], "area": "Dion", "party": [], "party_leader": None, "companions": comp,
                  "players": [], "monsters": [], "step": None, "play": None, "options": [], "directives": [],
                  "closed": [], "chat": [], "persona": {}, "mood": {}, "dead": False, "target": None, "mode": {}}
        status.update(time=time.time(), sitting=False, invited_by=None, trade=None)
        text = render(status)
        self.assertIn("own windows", text)
        self.assertIn("Velkara", text)


if __name__ == "__main__":
    unittest.main()

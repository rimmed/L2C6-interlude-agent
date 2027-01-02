"""The breath: a bar that goes on over dry land, and who really drowns."""

from __future__ import annotations

import struct
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from l2_agent.agent import Agent
from l2_agent.breath import (BESIDE, BESIDE_S, DRY_S, LOGIN_GAP_S, LOGINS, LOGINS_WITHIN_S, NO_AIR, SHORE_CELLS, Breath, Drowning,
                             DrownsAshore)
from l2_agent.character import Character
from l2_agent.geomap import GeoMap, _Zone
from l2_agent.knowledge import Point
from l2_agent.mind.mind import Mind
from l2_agent.navigation import Frozen
from l2_agent.session import SETUP_GAUGE, Session

LAKE, FIELD, BANK = (500, 500, -100), (5000, 500, 0), (1050, 500, 0)


def lake() -> GeoMap:
    geomap = GeoMap.__new__(GeoMap)
    geomap.water, geomap._wet = [_Zone("Cuboid", [(0, 0), (1000, 1000)], -500, -50, None)], {}
    return geomap


class BreathTest(unittest.TestCase):

    def setUp(self):
        self.s = SimpleNamespace(position=FIELD, system_messages=[], diving=False, trade=None, short_of_breath=False, tickers=[],
                                 char=SimpleNamespace(cur_hp=900, max_hp=1000))
        self.s.world = SimpleNamespace(dead=False, char=self.s.char)
        self.fights, self.now = False, 10_000.0
        self.breath = Breath(self.s, lake(), lambda: self.fights, [])
        self.breath.watching = True

    def gauge(self, left: int, colour: int = 2) -> None:
        Session._handle(self.s, bytes([SETUP_GAUGE]) + struct.pack("<iii", colour, left, left), self.now)

    def live(self, seconds: float, hurts: bool = False, caught: bool = True) -> float | None:
        """Seconds until something is raised (``None``: nothing was); what is in ``self.raised``."""
        for n in range(int(seconds)):
            self.now += 1.0
            if hurts:
                self.s.system_messages.append((self.now, NO_AIR))
            try:
                self.breath.tick(self.now)
            except Frozen as why:
                self.raised = why
                if caught and isinstance(why, DrownsAshore):
                    self.breath.logins.append(self.now)  # as Character.play_round does
                return n
        return None

    def test_the_session_calls_it(self):
        self.assertEqual(self.s.tickers, [self.breath.tick])

    def test_the_bar_goes_on_over_land(self):
        self.gauge(60000)
        self.assertIsNone(self.live(60), "the bar alone harms nobody")
        self.assertLess(self.live(60, hurts=True), DRY_S)
        self.assertNotIsInstance(self.raised, Drowning)

    def test_the_bar_ends(self):
        self.gauge(60000)
        self.live(4)
        self.gauge(0)
        self.assertIsNone(self.live(60))

    def test_the_bar_of_a_cast_is_another(self):
        self.gauge(60000, colour=0)
        self.assertIsNone(self.live(60))

    def test_the_damage_alone_tells_it_too(self):
        self.assertIsNotNone(self.live(60, hurts=True))

    def test_swims(self):
        self.s.position = LAKE
        self.gauge(60000)
        self.assertIsNone(self.live(60))

    def test_beside_the_water_it_takes_its_time(self):
        self.s.position = BANK
        self.assertAlmostEqual(self.live(60, hurts=True), BESIDE_S + 5, delta=2)

    def test_beside_the_water_without_the_hp_to_wait(self):
        self.s.position, self.s.char.cur_hp = BANK, 300
        self.assertLess(self.live(60, hurts=True), DRY_S + 7)

    def test_many_cells_as_one(self):
        geomap = lake()
        x, y = np.array([10, 40, 70, 10]), np.array([10, 10, 10, 10])
        z = np.array([-100, -400, -100, 0])
        self.assertEqual(list(geomap.wet_cells(x, y, z)), [geomap.wet(*map(int, c)) for c in zip(x, y, z)])
        self.assertEqual(list(geomap.wet_cells(x, y, z)), [True, True, False, False])

    def test_not_in_a_fight_nor_a_trade_nor_dead(self):
        self.gauge(60000)
        self.fights = True
        self.assertIsNone(self.live(60, hurts=True))
        self.fights, self.s.trade = False, object()
        self.assertIsNone(self.live(60, hurts=True))
        self.s.trade, self.s.world.dead = None, True
        self.assertIsNone(self.live(60, hurts=True))
        self.s.world.dead = False  # back to life, and the bar began again
        self.assertAlmostEqual(self.live(60, hurts=True), DRY_S, delta=1)

    def test_nobody_would_catch_it(self):
        self.gauge(60000)
        self.breath.watching = False
        self.assertIsNone(self.live(60, hurts=True))

    def test_new_logins_have_a_limit(self):
        self.gauge(60000)
        self.assertIsNotNone(self.live(60, hurts=True))
        self.assertGreater(self.live(600, hurts=True), LOGIN_GAP_S - 60)
        times = 2
        while self.live(600, hurts=True) is not None:
            times += 1
        self.assertEqual(times, LOGINS)
        self.now += LOGINS_WITHIN_S
        self.assertIsNotNone(self.live(60, hurts=True))

    def test_one_that_was_swallowed_is_no_login(self):
        self.gauge(60000)
        self.assertIsNotNone(self.live(60, hurts=True, caught=False))
        for _ in range(2 * LOGINS):
            self.assertEqual(self.live(60, hurts=True, caught=False), 0)
        self.assertEqual(self.breath.logins, [])

    def test_the_mind_lets_it_through(self):
        mind = Mind.__new__(Mind)
        for what, passes in ((DrownsAshore("dry"), True), (Drowning("wet"), True), (ValueError("bad"), False)):
            mind.feed = SimpleNamespace(poll=mock.Mock(side_effect=what))
            if passes:
                with self.assertRaises(type(what)):
                    mind.tick(1.0)
            else:
                with self.assertLogs("l2_agent.mind.mind", "ERROR"):
                    mind.tick(1.0)

    def test_drowns_in_the_water(self):
        self.s.position = LAKE
        self.assertIsNone(self.live(30, hurts=True))  # enough HP to go on
        self.s.char.cur_hp = 400
        self.s.diving = True
        self.assertIsNone(self.live(30, hurts=True))  # on purpose
        self.s.diving = False
        self.assertIsNotNone(self.live(5, hurts=True))
        self.assertIsInstance(self.raised, Drowning)
        self.assertEqual(self.breath.logins, [])

    def test_the_nearest_shore(self):
        side = 2 * SHORE_CELLS + 1
        length, height = np.full((side, side), -1.0, np.float32), np.zeros((side, side), np.int16)
        row = length[:, SHORE_CELLS]
        row[:] = np.abs(np.arange(side) - SHORE_CELLS)
        geomap = self.breath.geomap
        geomap.covers, geomap.spread = lambda x, y: True, lambda start, radius: (length, height, None)
        cx, _ = geomap.cell(*LAKE[:2])
        geomap.wet_cells = lambda x, y, z: (cx - 30 < x) & (x < cx + 12)
        self.s.position = LAKE
        geomap.height_near = lambda x, y, z: self.ground
        self.ground = LAKE[2] - 20
        found = self.breath.shore()
        self.assertEqual(geomap.cell(found.x, found.y)[0], cx + 12)
        for self.ground in (LAKE[2] + 750, None):
            self.assertIsNone(self.breath.shore(), "the map knows nothing here")

    def test_how_far_from_the_water(self):
        geomap = lake()
        self.assertEqual(geomap.off_water(*LAKE, BESIDE), 0)
        self.assertEqual(geomap.off_water(500, 500, 2000, BESIDE), BESIDE)  # on a bridge high above
        self.assertEqual(geomap.off_water(*FIELD, BESIDE), BESIDE)
        self.assertTrue(0 < geomap.off_water(*BANK, BESIDE) < BESIDE)


class RoundTest(unittest.TestCase):

    def test_who_drowns_swims_ashore_and_plays_on(self):
        c, shore = Character.__new__(Character), Point(1, 2, 3)
        c.breath = SimpleNamespace(watching=False, shore=lambda: shore)
        c.traveller = SimpleNamespace(nav=mock.Mock(), escape=mock.Mock())

        def drowns() -> bool:
            self.assertTrue(c.breath.watching)
            raise Drowning("out of breath")

        c._play_round = drowns
        self.assertTrue(c.play_round())
        self.assertEqual(c.traveller.nav.move_to.call_args[0][0], shore)
        self.assertFalse(c.breath.watching)
        c.traveller.escape.assert_not_called()
        shore = None
        self.assertTrue(c.play_round())
        c.traveller.escape.assert_called_once()
        self.assertEqual(c.traveller.nav.move_to.call_count, 1)

    def test_dry_land_is_for_the_agent(self):
        c = Character.__new__(Character)
        c.breath = SimpleNamespace(watching=False)
        c._breath_logins = []
        for why, logins in ((Frozen("held"), 0), (DrownsAshore("dry"), 1)):
            c._play_round = mock.Mock(side_effect=why)
            with self.assertRaises(Frozen):
                c.play_round()
            self.assertFalse(c.breath.watching)
            self.assertEqual(len(c._breath_logins), logins)


class LogInAgainTest(unittest.TestCase):

    def test_a_player_with_windows_enters_as_at_the_start(self):
        """The windows beside it have to get to know the new session."""
        a = Agent.__new__(Agent)
        a.playing, a.pilot, a._play = mock.Mock(), mock.Mock(), mock.Mock()
        a._log_in_again()
        a._play.assert_called_once_with(a.playing)
        a.playing.log_in.assert_not_called()


if __name__ == "__main__":
    unittest.main()

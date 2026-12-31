"""
``l2_agent.place_report``: the character's place told to the server, so closed doors do not throw it back.

Run from ``l2_agent/``: ``python -m unittest tests.test_place_report``.
"""

import struct
import unittest
from unittest import mock

from l2_agent.place_report import AGAIN_S, FRESH_S, PlaceReport
from l2_agent.session import Session, SessionConfig
from l2_agent.tracking import MOVE_TO_PAWN
from l2_client.packets import GameClientPacket as C
from l2_client.packets import GameServerPacket as G

from .test_tracking import ME, MOB, moves, runs_at, stops

Z = -3107


class PlaceReportTest(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.report = PlaceReport(self.sent.append)

    def hear(self, body, now, waited=0.05):
        self.report.handle(body, ME, now, now - waited)

    def places(self):
        for p in self.sent:
            self.assertEqual((len(p), p[2]), (23, C.VALIDATE_POSITION))  # length, opcode, five numbers
        return [struct.unpack_from("<iii", p, 3) for p in self.sent]

    def test_the_start_of_a_move_not_its_goal(self):
        self.hear(moves(ME, (10, 20, Z), (2000, 20, Z)), 10.0)
        self.assertEqual(self.places(), [(10, 20, Z)])

    def test_a_run_at_a_monster_and_a_stop(self):
        self.hear(runs_at(ME, MOB, 40, (10, 20, Z), (900, 20, Z)), 10.0)
        self.hear(stops(ME, (700, 20, Z)), 14.0)
        self.assertEqual(self.places(), [(10, 20, Z), (700, 20, Z)])

    def test_others_are_not_reported(self):
        self.hear(moves(MOB, (10, 20, Z), (2000, 20, Z)), 10.0)
        self.hear(bytes([MOVE_TO_PAWN]), 10.0)
        self.hear(bytes([G.DIE]) + struct.pack("<i", ME) + bytes(20), 10.0)
        self.assertEqual(self.sent, [])

    def test_the_same_spot_is_no_news_for_a_while(self):
        self.hear(stops(ME, (0, 0, Z)), 10.0)
        self.hear(stops(ME, (50, 0, Z)), 11.0)
        self.assertEqual(len(self.sent), 1)
        self.hear(stops(ME, (50, 0, Z)), 10.0 + AGAIN_S)  # the first may have come during a cast, unheard
        self.assertEqual(self.places()[1:], [(50, 0, Z)])

    def test_an_old_packet_is_not_reported(self):
        self.hear(moves(ME, (10, 20, Z), (2000, 20, Z)), 10.0, waited=FRESH_S + 0.1)
        self.assertEqual(self.sent, [], "the server would take the character back there")
        self.hear(moves(ME, (400, 20, Z), (2000, 20, Z)), 12.0)
        self.assertEqual(self.places(), [(400, 20, Z)], "the next one is")


class SessionReportsTest(unittest.TestCase):
    def test_the_pump_reports_unless_the_agent_was_busy(self):
        s = Session(SessionConfig(), knowledge=mock.Mock())
        s.world, s.conn = mock.Mock(), mock.Mock()
        s.world.char.object_id = ME
        s._handle = s.tracker.handle = s.tracker.sync = s._take_raise = mock.Mock()
        clock = [100.0]
        with mock.patch("l2_agent.session.time.time", lambda: clock[0]):
            for at, start, reports in ((100.0, 0, 0), (100.1, 300, 1), (103.0, 600, 1), (103.1, 900, 2)):
                clock[0] = at
                s.conn.poll.return_value = [moves(ME, (start, 0, Z), (5000, 0, Z))]
                s.pump(0)
                self.assertEqual(s.conn.send.call_count, reports, f"at {at}")
        self.assertFalse(s.journal.ring, "no room of the journal taken")


if __name__ == "__main__":
    unittest.main()

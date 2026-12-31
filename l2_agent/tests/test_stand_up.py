"""
Nothing is put on while the character stands up from its store; a journey the mind calls off is no failure.

Run from ``l2_agent/``: ``python -m unittest tests.test_stand_up``.
"""

import json
import struct
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_actor.world import WorldState
from l2_agent import equipment
from l2_agent.equipment import Equipment
from l2_agent.journal import Journal
from l2_agent.knowledge import Point
from l2_agent.navigation import HELD_S, HELD_WALKS, STANCE_S, Frozen, Navigator
from l2_agent.travel import Traveller
from l2_client import packets
from l2_client.packets import GameServerPacket


class StandUpTest(unittest.TestCase):
    def test_the_weapon_waits_until_it_stands(self):
        """2026-12-31: the server ignored it 726 times just after a store had closed."""
        clock, idled = [1000.0], []
        item = {"object_id": 5, "item_id": 8824}
        s = SimpleNamespace(journal=Journal(), char=SimpleNamespace(items=[item]), stance_at=999.5,
                            knowledge=SimpleNamespace(item_name=str))

        def idle(seconds):
            idled.append(seconds)
            clock[0] += seconds

        def send(_packet):
            item["equipped"] = clock[0] >= s.stance_at + STANCE_S

        s.idle, s.send, s.wait_until = idle, send, lambda on, _t: on()
        worn = Equipment.__new__(Equipment)
        worn.session = s
        with mock.patch.object(equipment, "time", SimpleNamespace(time=lambda: clock[0])):
            self.assertTrue(worn.wear(item, "weapon"))
            self.assertAlmostEqual(idled[0], STANCE_S - 0.5)
            clock[0] += 60
            worn.wear(item, "weapon")
        self.assertIn(0.4, idled, "it has long stood")

    def test_a_journey_called_off_is_not_a_failed_one(self):
        """2026-12-31: 1857 of 2269 "failed" journeys were only called off."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "j.jsonl"
            s = SimpleNamespace(journal=Journal(path), position=(0, 0, 0), adena=0, item_count=lambda _i: 0,
                                world=SimpleNamespace(dead=False, teleports=0))
            t = Traveller.__new__(Traveller)
            t.session, t.observer, t.fighter = s, None, SimpleNamespace(deaths=0)
            t.plan, t._towns, t.walk = lambda *_a, **_k: [], lambda: [], lambda *_a, **_k: False
            self.assertFalse(t.reach(Point(1000, 0, 0), interrupt=lambda: True))
            line = json.loads(path.read_text().splitlines()[-1])
        self.assertEqual((line["kind"], line["status"], line["reason"]), ("journey", "interrupted", "called off"))


class Held:
    """A server that moves the character nowhere; ``sits``: its seat there, ``None``: it hears nothing at all."""

    def __init__(self, sits):
        self.sits, self.position, self.stance_at, self.motion, self.asked = sits, (100, 100, 0), 0.0, None, 0
        self.world = SimpleNamespace(dead=False, sitting=False, teleports=0)

    def send(self, packet):
        if packet == packets.build_request_action_use(0):
            self.asked += 1
            if self.sits is not None:
                self.sits = self.world.sitting = not self.sits
                self.stance_at = time.time() - STANCE_S

    def wait_until(self, on, _timeout):
        return on()


class HeldTest(unittest.TestCase):
    def held(self, sits):
        s = Held(sits)
        nav = Navigator(s)
        nav._held = (s.position, time.time() - HELD_S - 1, HELD_WALKS - 1)
        return s, nav

    def test_who_hears_nothing_is_frozen(self):
        _, nav = self.held(None)
        with self.assertRaises(Frozen):
            nav._note_held()

    def test_who_sat_without_knowing_stands(self):
        s, nav = self.held(True)
        nav._note_held()
        self.assertEqual((s.sits, s.asked), (False, 1))

    def test_who_stands_at_a_wall_sits_and_stands_once(self):
        s, nav = self.held(False)
        nav._note_held()
        self.assertEqual((s.sits, s.asked), (False, 2))
        nav._held = (s.position, time.time() - HELD_S - 1, HELD_WALKS)
        nav._note_held()
        self.assertEqual(s.asked, 2, "not again so soon")

    def test_a_walk_that_ends_elsewhere_begins_the_count_anew(self):
        s, nav = self.held(None)
        s.position = (200, 100, 0)
        nav._note_held()
        self.assertEqual(s.asked, 0)

    def test_it_sits_through_a_teleport(self):
        world = WorldState.__new__(WorldState)
        world.char = SimpleNamespace(object_id=7, x=0, y=0, z=0, radar=SimpleNamespace(entries={}))
        world._send, world.pending_loot, world.sitting, world.teleports = lambda _p: None, [], True, 0
        world.handle(bytes([GameServerPacket.TELEPORT_TO_LOCATION]) + struct.pack("<iiiii", 7, 1, 2, 3, 0))
        self.assertEqual((world.teleports, world.sitting), (1, True))


if __name__ == "__main__":
    unittest.main()

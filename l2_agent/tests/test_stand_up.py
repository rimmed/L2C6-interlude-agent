"""
Nothing is put on while the character stands up from its store; a journey the mind calls off is no failure.

Run from ``l2_agent/``: ``python -m unittest tests.test_stand_up``.
"""

import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent import equipment
from l2_agent.equipment import Equipment
from l2_agent.journal import Journal
from l2_agent.knowledge import Point
from l2_agent.navigation import STANCE_S
from l2_agent.travel import Traveller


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


if __name__ == "__main__":
    unittest.main()

"""A hunt against the clock: who fights without mana does not sit down for it (2026-12-28, the clan's herbs)."""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from l2_actor.executor import ActionExecutor, ExecutorConfig


class HurryTest(unittest.TestCase):

    def executor(self, class_id=36, hp=1800, mp=100, sitting=False) -> tuple[ActionExecutor, list]:
        char = SimpleNamespace(cur_hp=hp, max_hp=1832, cur_mp=mp, max_mp=729, class_id=class_id,
                               radar=SimpleNamespace(entries={}))
        world = SimpleNamespace(char=char, sitting=sitting, target_alive=lambda: False, cast_until=0.0)
        sent = []
        ex = ActionExecutor(sent.append, world, SimpleNamespace(), ExecutorConfig(rest_heal=False, caster_classes=frozenset({10})))
        ex.busy = lambda now: False
        return ex, sent

    def test_no_sitting_down_for_mana_in_a_hurry(self):
        ex, sent = self.executor()
        self.assertTrue(ex.rest(1000.0))
        self.assertEqual(len(sent), 1)
        ex, sent = self.executor()
        ex.hurry = True
        self.assertFalse(ex.rest(1000.0))
        ex, sent = self.executor(sitting=True)  # it sits already: up
        ex.hurry = True
        ex.rest(1000.0)
        self.assertEqual(len(sent), 1)

    def test_for_health_it_does_and_a_mystic_for_mana_too(self):
        for kind in ({"hp": 200}, {"class_id": 10}):
            ex, sent = self.executor(**kind)
            ex.hurry = True
            self.assertTrue(ex.rest(1000.0), kind)


if __name__ == "__main__":
    unittest.main()

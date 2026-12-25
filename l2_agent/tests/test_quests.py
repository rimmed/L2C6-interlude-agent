"""
A quest from the quest table alone (:func:`l2_agent.quests.run_generic`) and what breaks it off.

Run from ``l2_agent/``: ``python -m unittest tests.test_quests``.
"""

import unittest
from types import SimpleNamespace

from l2_agent.hunting import HuntResult
from l2_agent.quests import run_generic

QUEST, MARIA, ALEX = 660, 30608, 30291


class Runner:
    """A quest taken, two NPCs to talk to and monsters to hunt; ``left`` calls of :meth:`stop` say no."""

    def __init__(self, left):
        self.left, self.visited, self.hunts, self.area = left, [], 0, None
        self.session = SimpleNamespace(quests={QUEST: 1}, position=(0, 0, 0), item_count=lambda i: 0, knowledge=SimpleNamespace(
            quest=lambda q: {"constants": [], "source": ""}, npc_name=str, item_name=str))
        facts = SimpleNamespace(name="Aiding the Floran Village", start_npcs=[MARIA], talk_npcs=[MARIA, ALEX],
                                kill_npcs=[1], quest_items=[])
        self.book = SimpleNamespace(facts=lambda q: facts)

    def stop(self):
        self.left -= 1
        return self.left < 0

    def refresh(self):
        return self.session.quests

    def advance(self, npc_id, facts):
        self.visited.append(npc_id)

    def _spawns(self, facts):
        return [1]

    def hunt_spread(self, facts, until, timeout, max_deaths):
        self.hunts += 1
        return HuntResult(reason="done" if until() else "timeout")


class StopTest(unittest.TestCase):
    def test_a_party_waits(self):
        """2026-12-25: agents taken into a party went on with their quest for 10 minutes and more."""
        r = Runner(1)
        self.assertEqual(run_generic(r, QUEST, stop=r.stop), "paused")
        self.assertEqual((r.visited, r.hunts), ([ALEX], 0))

    def test_in_the_hunt(self):
        r = Runner(2)
        self.assertEqual(run_generic(r, QUEST, stop=r.stop), "paused")
        self.assertEqual((r.visited, r.hunts), ([ALEX, MARIA], 1))

    def test_nobody_calls(self):
        r = Runner(0)
        self.assertEqual(run_generic(r, QUEST, max_rounds=2), "stuck")
        self.assertEqual(r.hunts, 2)


if __name__ == "__main__":
    unittest.main()

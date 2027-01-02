"""The way to a quest's NPCs is weighed like a hunting place (2026-12-29: newbies dead at the letters to Sir Collin Windawood)."""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from l2_agent.character import Character
from l2_agent.knowledge import DANGER_LEVELS, Point
from l2_agent.quests import QuestRunner
from l2_agent.travel import FOOTSTEP, Traveller

GATE, ARRIVAL, SIR = Point(0, 0, 0), Point(50000, 0, 0), Point(54000, 0, 0)
GIVER_ID, SIR_ID, QUEST = 30006, 30311, 155
WOLF, WOLF_LEVEL = Point(52000, 600, 0), 10


class QuestWayTest(unittest.TestCase):

    def setUp(self):
        self.asked, self.packed, self.alone = [], False, True

        def dangerous_at(points, level):
            self.asked.append(points)
            return [WOLF_LEVEL > level + DANGER_LEVELS and WOLF.distance(p.x, p.y) <= 1200 for p in points]

        where = {GIVER_ID: GATE, SIR_ID: SIR}
        knowledge = SimpleNamespace(dangerous_at=dangerous_at, npc_name=str,
                                    nearest_spawn=lambda n, x, y, area=None: where.get(n))
        self.char = SimpleNamespace(level=5)
        self.session = SimpleNamespace(knowledge=knowledge, char=self.char, position=(300, 0, 0))
        traveller = Traveller.__new__(Traveller)
        traveller.session = self.session
        traveller.nav = SimpleNamespace(geomap=object(), way=lambda a, b: [Point(52000, 0, 0), b] if b == SIR else [b])
        traveller.plan = lambda goal, start=None: [SimpleNamespace(arrival=ARRIVAL)] if goal == SIR else []
        traveller.town_gate = lambda: GATE
        self.traveller = traveller
        self.runner = QuestRunner.__new__(QuestRunner)
        self.runner.session, self.runner.traveller, self.runner._hard_ways = self.session, _Here(traveller), {}
        self.runner.hunter = SimpleNamespace(too_much=lambda points, passing=False: [self.packed] * len(points))
        self.runner.book = SimpleNamespace(facts=lambda q: SimpleNamespace(start_npcs=[GIVER_ID], talk_npcs=[SIR_ID, GIVER_ID]))
        self.runner.hunter.alone = True

    def test_the_steps_after_the_last_jump(self):
        steps = self.traveller.footsteps(SIR, GATE)
        self.assertEqual(steps[-1], SIR)
        self.assertTrue(all(p.x > ARRIVAL.x for p in steps), "not the way by gatekeeper")
        self.assertTrue(all(abs(b.x - a.x) <= FOOTSTEP for a, b in zip(steps, steps[1:])))
        self.traveller.plan = lambda goal, start=None: None
        self.assertEqual(self.traveller.footsteps(SIR, GATE), [])

    def test_strong_monsters_on_the_way_put_it_off(self):
        self.assertTrue(self.runner.hard_way(QUEST), "none lives around the NPC itself")
        self.char.level = WOLF_LEVEL - DANGER_LEVELS
        self.assertFalse(self.runner.hard_way(QUEST), "it has grown")

    def test_looked_at_once_a_level(self):
        self.runner.hard_way(QUEST)
        asked = len(self.asked)
        self.session.position = (900, 0, 0)
        self.runner.hard_way(QUEST)
        self.assertEqual(len(self.asked), asked)

    def test_the_bold_go_earlier(self):
        self.char.level = WOLF_LEVEL - DANGER_LEVELS - 1
        self.assertTrue(self.runner.hard_way(QUEST))
        self.assertFalse(self.runner.hard_way(QUEST, bold=1))
        self.char.level += 1
        self.assertTrue(self.runner.hard_way(QUEST, bold=-1))

    def test_with_a_party_it_is_another_matter(self):
        self.runner.hunter.alone = False
        self.assertFalse(self.runner.hard_way(QUEST))

    def test_too_many_monsters_around_the_npc(self):
        self.char.level, self.packed = 25, True
        self.assertTrue(self.runner.hard_way(QUEST))

    def test_no_step_of_it_is_made(self):
        c = Character.__new__(Character)
        c.quests, c.persona, c.session = self.runner, SimpleNamespace(risk=0.5), self.session
        c._bring_for_quest = lambda q: self.fail("it goes for it")
        self.assertTrue(c._do_quest(QUEST), "put off, not failed")


class _Here:
    """The traveller with an area of its own."""

    def __init__(self, traveller):
        self._traveller, self.here = traveller, None

    def __getattr__(self, name):
        return getattr(self._traveller, name)


if __name__ == "__main__":
    unittest.main()

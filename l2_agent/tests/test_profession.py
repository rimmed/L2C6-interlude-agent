"""The first class quests of the two healers that recharge: their steps, and the monsters an NPC calls."""

import unittest
from types import SimpleNamespace

from l2_agent.hunting import HuntResult
from l2_agent.profession import PROFESSIONS, Career, Fight, Hunt, Talk, choices
from l2_agent.quests import QuestFacts, QuestRunner
from l2_agent.regions import RACES

ORACLE, SHILLIEN = PROFESSIONS[29], PROFESSIONS[42]


def nothing(_item_id):
    return 0


class PlanTest(unittest.TestCase):
    def who(self, profession):
        return [step.npc_id if isinstance(step, (Talk, Fight)) else step.item
                for step in (profession.plan(cond, nothing) for cond in range(1, 8))]

    def test_steps(self):
        self.assertEqual(self.who(ORACLE), [30424, 30424, 30424, 30428, 30428, 30424, 30293])
        self.assertEqual(self.who(SHILLIEN), [30377, 1264, 30377, 30375, 1268, 30375, 30330])
        self.assertEqual(SHILLIEN.plan(5, nothing), Hunt((20457, 20458, 20514, 20515), 1268, 10))

    def test_every_starting_class_has_all_its_first_classes(self):
        self.assertEqual({base: {p.class_id for p in choices(base)} for base in RACES},
                         {0: {1, 4, 7}, 10: {11, 15}, 18: {19, 22}, 25: {26, 29}, 31: {32, 35}, 38: {39, 42},
                          44: {45, 47}, 49: {50}, 53: {54, 56}})


class FightTest(unittest.TestCase):
    def career(self, cond):
        self.did = did = []
        s = SimpleNamespace(quests={409: cond}, position=(1.0, 2.0, 3.0), item_count=nothing, idle=lambda _s: None,
                            knowledge=SimpleNamespace(npc_name=str))
        facts = QuestFacts.__new__(QuestFacts)
        object.__setattr__(facts, "id", 409)
        object.__setattr__(facts, "name", "Oracle")
        object.__setattr__(facts, "quest_items", [])

        def hunt(home, until, monsters, **_):
            did.append(("hunt", home.x, sorted(monsters), until()))
            s.quests[409] += 1
            did.append(until())
            return HuntResult(reason="done")

        quests = SimpleNamespace(book=SimpleNamespace(facts=lambda _i: facts), refresh=lambda: s.quests, area=None,
                                 advance=lambda npc, _f, prefer=(): did.append(("talk", npc)))
        return Career(s, ORACLE, quests, SimpleNamespace(hunt=hunt),
                      SimpleNamespace(go_to_npc=lambda npc: did.append(("go", npc)) or True), None)

    def test_the_lizardmen_are_there_already(self):
        self.assertTrue(Career.advance.__wrapped__(self.career(2)))
        self.assertEqual(self.did, [("go", 30424), ("hunt", 1, [27032, 27033, 27034], False), True])

    def test_perrin_calls_his_guard(self):
        self.assertTrue(Career.advance.__wrapped__(self.career(4)))
        self.assertEqual(self.did[:2], [("go", 30428), ("talk", 30428)])


class EventTest(unittest.TestCase):
    def test_an_event_without_a_page_is_sent_once(self):
        event = SimpleNamespace(text="So those were your circumstances",
                                command="Script Q00409_PathOfTheElvenOracle spawn_lizards")
        page, sent = SimpleNamespace(links=[event], html=""), []
        runner = QuestRunner.__new__(QuestRunner)
        runner.session = SimpleNamespace(knowledge=SimpleNamespace(npc_name=str))
        runner.talker = SimpleNamespace(follow=lambda link: sent.append(link.command))
        runner.open, runner.refresh = lambda *_: page, lambda: {}
        facts = SimpleNamespace(name="Oracle", script="Q00409_PathOfTheElvenOracle", start_events=[])
        runner.advance(30424, facts, prefer=("spawn_lizards",))
        self.assertEqual(sent, [event.command])


if __name__ == "__main__":
    unittest.main()

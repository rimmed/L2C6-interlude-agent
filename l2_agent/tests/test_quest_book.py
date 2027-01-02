"""The quest table while the knowledge service is late: no answer for a quest must not end the agent."""

import unittest
from types import SimpleNamespace
from unittest import mock

from l2_agent import character
from l2_agent.character import Character
from l2_agent.quests import QuestBook

ROW = {"id": 45, "name": "To Talking Island", "script": "Q00045", "source": "", "start_npcs": [30097],
       "talk_npcs": [30097], "kill_npcs": [], "quest_items": [], "min_level": 3, "repeatable": False}


class Late:
    """A knowledge service that answers only when ``late`` is off."""

    def __init__(self):
        self.late, self.asked = True, 0

    def quest(self, quest_id):
        self.asked += 1
        return None if self.late else ROW

    def quests_starting_in(self, area, level):
        return [45]


class QuestBookTest(unittest.TestCase):
    def test_facts_are_kept_but_a_missing_answer_is_not(self):
        k = Late()
        book = QuestBook(SimpleNamespace(knowledge=k))
        self.assertRaises(LookupError, book.facts, 45)
        k.late = False
        self.assertEqual(book.facts(45).start_npcs, [30097])
        k.late = True
        self.assertEqual(book.facts(45).name, "To Talking Island")
        self.assertEqual(k.asked, 2)

    def test_the_agent_weighs_on_without_the_quest(self):
        k = Late()
        session = SimpleNamespace(knowledge=k, char=SimpleNamespace(level=39), quests={})
        me = SimpleNamespace(session=session, persona=None, traveller=SimpleNamespace(here=None), career=None,
                             cfg=SimpleNamespace(second_class=False), _saving=lambda: False, _needs_party=lambda: False,
                             state=SimpleNamespace(done_quests=[], failed={}, quest_deaths={}, quest_slow={}),
                             _quest_waits=lambda q: False, quests=SimpleNamespace(book=QuestBook(session)))
        with mock.patch.object(character, "LoneDeaths", lambda d: SimpleNamespace(put_off=lambda *a: False)):
            self.assertEqual(Character._quest_options(me), [])


if __name__ == "__main__":
    unittest.main()

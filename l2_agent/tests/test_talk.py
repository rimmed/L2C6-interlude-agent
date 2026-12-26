"""
What a character says: the phrase memory, the choice of a reply, the words of the play.

Run from ``l2_agent/``: ``python -m unittest tests.test_talk``.
"""

import json
import random
import tempfile
import unittest
from pathlib import Path

from l2_agent.mind import waiting
from l2_agent.mind.party_play import ASK_HEAL
from l2_agent.mind.port import append_line
from l2_agent.mind.supplies import ASK, ASK_WORDS
from l2_agent.rooms import keeper
from l2_agent.society.buffs import KINDS
from l2_agent.society.society import Society
from l2_agent.society.style import ukrainian
from l2_agent.society.talker import BANK
from l2_agent.talk.chooser import ACT, ASK as ASKS, POINT, SHORT, SILENT, ReplyChooser
from l2_agent.talk.memory import AGAIN_S, PhraseMemory, plain
from l2_agent.talk.phrases import ASKS_ON, BEGIN, PHRASES, WAITS, phrase_of
from l2_agent.talk.situation import ChatSituation

CALM, FIGHT, DEAD = ChatSituation(), ChatSituation(fight=True), ChatSituation(dead=True)


class PhraseTest(unittest.TestCase):
    def test_every_plain_line_of_the_play_has_its_words(self):
        lines = [*keeper.WORDS.values(), *(text for _, text in waiting.REASONS.values()), *ASK_HEAL, "сек, афк", "сідаю на ману",
                 "піднімаю свитком, секунду", "кімната чиста, сідаю відновитись", "треба відпочити, хп мало"]
        for line in lines:
            self.assertIsNotNone(phrase_of(line), line)

    def test_the_others_understand_a_withdrawal_and_nothing_else_by_mistake(self):
        for p in PHRASES:
            for text in p.texts:
                self.assertEqual(bool(keeper.WITHDRAW.search(text)), p.key == "retreat", text)
                self.assertIsNone(waiting.STOP.search(text), text)
                if p.key not in ("go", "told_stop"):
                    self.assertIsNone(waiting.GO.search(text), text)
                    self.assertIsNone(keeper.MOVE_ON.search(text), text)
                if p.key != "keep":
                    self.assertIsNone(keeper.KEEP.search(text), text)
        self.assertIsNone(keeper.WITHDRAW.search("я в коридор, 5 хвилин афк"), "only that player goes")

    def test_a_question_whether_we_go_on_and_the_answers_are_read_by_the_others(self):
        for p in PHRASES:
            for text in p.texts:
                self.assertEqual(bool(ASKS_ON.search(text)), p.key == "ask_on", text)
                if p.key in ("wait", "begin"):
                    self.assertEqual((bool(WAITS.search(text)), bool(BEGIN.search(text))), (p.key == "wait", p.key == "begin"), text)
        for text in ("го далі?", "хто веде?", "мана є? чекаю"):
            self.assertIsNone(ASKS_ON.search(text), text)

    def test_a_request_for_shots_is_read_by_the_others(self):
        for words in ASK_WORDS:
            self.assertEqual(ASK.search(words.format(what="соски C на 9 хв"))[1], "соски C")

    def test_all_of_it_is_ukrainian(self):
        for text in [t for p in PHRASES for t in p.texts] + [t for ts in BANK.values() for t in ts] \
                + [t for k in KINDS for t in k.ask + k.fell]:
            self.assertTrue(ukrainian(text), text)


class MemoryTest(unittest.TestCase):
    def test_the_same_words_come_again_only_after_a_while(self):
        m, rng = PhraseMemory(), random.Random(1)
        said = []
        for i in range(3):
            text = m.fresh(("ок", "добре", "ага"), 100.0 + i, rng)
            m.heard("Vexara", text, 100.0 + i)
            said.append(text)
        self.assertEqual(len(set(said)), 3)
        self.assertIsNone(m.fresh(("ок", "добре", "ага"), 104.0, rng))
        self.assertIsNotNone(m.fresh(("ок", "добре", "ага"), 104.0 + AGAIN_S, rng))
        self.assertEqual(plain("Дякую))) "), plain("дякую :)"))

    def test_a_line_heard_by_two_agents_is_one(self):
        m = PhraseMemory()
        m.heard("Urkesh", "стій", 10.0)
        m.heard("Urkesh", "стій", 10.4)
        m.heard("Urkesh", "стій", 16.0)
        self.assertEqual(m.count("стій", "Urkesh", 17.0, 60.0), 2)


class ChooserTest(unittest.TestCase):
    def setUp(self):
        self.c = ReplyChooser("Drelvath", rng=random.Random(3))

    def test_ways_to_answer(self):
        ask = lambda key, now=CALM, **kw: self.c.to_request(key, now, 1000.0, **{"acts": True, "to_me": False, **kw}).how
        self.assertEqual(ask("few_shots"), POINT)
        self.assertEqual(ask("unknown"), ASKS)
        self.assertEqual(ask("not_my_role"), SILENT, "whoever can was meant")
        self.assertEqual(ask("not_my_role", to_me=True), POINT)
        self.assertEqual(self.c.to_request("come", DEAD, 1000.0, acts=True, to_me=False).key, "dead")
        self.assertEqual({ask("come") for _ in range(50)}, {SHORT, ACT})

    def test_asked_twice(self):
        for at in (1000.0, 1020.0):
            self.c.memory.heard("Urkesh", "до мене", at)
        reply = self.c.to_request("come", CALM, 1020.0, acts=True, to_me=False, speaker="Urkesh", text="до мене")
        self.assertEqual((reply.how, reply.key), (SHORT, "again"))

    def test_in_a_fight_only_a_question_or_the_name(self):
        self.assertFalse(self.c.to_talk(True, FIGHT, to_me=False, question=False).speaks)
        self.assertTrue(self.c.to_talk(True, FIGHT, to_me=True, question=False).speaks)
        self.assertTrue(self.c.to_talk(True, FIGHT, to_me=False, question=True).speaks)

    def test_the_play_is_not_heard_twice_but_a_withdrawal_always(self):
        first = self.c.line(keeper.WORDS["rest"], 1000.0)
        self.c.said(first, 1000.0)
        self.assertIsNone(self.c.line(keeper.WORDS["rest"], 1300.0))
        self.assertIsNotNone(self.c.line(keeper.WORDS["rest"], 3000.0))
        words = []
        for i in range(8):
            words.append(self.c.line(keeper.WORDS["retreat"], 5000.0 + 60 * i))
            self.c.said(words[-1], 5000.0 + 60 * i)
        self.assertEqual(len(set(words)), 8)

    def test_another_one_was_quicker(self):
        words = self.c.line(keeper.WORDS["go"], 1000.0)
        self.c.said(words, 1000.0)
        self.assertTrue(self.c.still(words, 1002.0))
        self.c.memory.heard("Vexara", "го далі", 1001.0)
        self.assertFalse(self.c.still(words, 1002.0))

    def test_a_proposed_line_said_before_is_not_taken(self):
        self.c.said("поруч нікого, куди далі?", 1000.0)
        self.assertFalse(self.c.takes("Поруч нікого, куди далі?)", 1100.0))
        self.assertTrue(self.c.takes("глянь праворуч", 1100.0))


class TellingTest(unittest.TestCase):
    """The society: a member tells how it is with it."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        self.status = {"name": "Drelvath", "class_id": 33, "level": 50, "hp": [900, 1000], "mp": [500, 700], "area": "x",
                       "step": ["mind", "hold"], "play": "", "party_leader": "me", "items": {}, "rooms": {"room": 4},
                       "party": [{"name": "Urkesh", "class_id": 52, "mp": 90, "hp": 100, "distance": 900}],
                       "players": [{"name": "Urkesh"}], "monsters": [], "buffs": []}
        self.folder = self.root / "mind" / "tk"
        self.folder.mkdir(parents=True)
        (self.folder / "events.jsonl").write_text("")
        self.write()
        self.now = 10_000.0
        self.s = Society(["tk"], rng=random.Random(1), root=self.root / "mind", social_dir=self.root / "social",
                         persona_dir=self.root / "persona")
        self.s.step(self.now)

    def tearDown(self):
        self.dir.cleanup()

    def write(self, **more):
        self.status.update(more)
        (self.folder / "status.json").write_text(json.dumps({**self.status, "time": getattr(self, "now", 10_000.0)}))

    def hears(self, text, channel="party"):
        append_line(self.folder / "events.jsonl", {"id": 1, "time": self.now, "kind": "chat", "channel": channel,
                                                   "name": "Urkesh", "text": text, "own": False})
        self.s.step(self.now)
        self.now += 9.0
        self.s.step(self.now)

    def sent(self):
        path = self.folder / "commands.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def test_no_mana_a_word_and_no_more_asking(self):
        buffs = [{"id": 1251, "left": 100}, {"id": 1252, "left": 100}]
        self.write(buffs=buffs)
        self.s.step(self.now)
        self.hears("нема мани на баф")
        said = [c["args"]["text"] for c in self.sent()]
        self.assertEqual(len(said), 1)
        self.assertNotIn("вмію", said[0])
        for _ in range(30):  # the buffs fall off: nobody asks
            self.now += 10.0
            self.write(buffs=[])
            self.s.step(self.now)
        self.assertEqual(len(self.sent()), 1)
        for _ in range(60):  # ... for ten minutes
            self.now += 10.0
            self.write(buffs=[])
            self.s.step(self.now)
        self.assertEqual(len(self.sent()), 2)

    def test_not_asked_when_the_bar_is_empty(self):
        self.write(buffs=[{"id": 1251, "left": 100}])
        self.s.step(self.now)
        self.status["party"][0]["mp"] = 5
        for _ in range(20):
            self.now += 10.0
            self.write(buffs=[])
            self.s.step(self.now)
        self.assertEqual(self.sent(), [])

    def test_rest_and_buffs_beside_the_one_who_asks(self):
        self.write(play="fight")
        self.hears("реген та баф")
        self.assertEqual([c["kind"] for c in self.sent() if c["kind"] != "say"], ["go_to"])
        self.status["party"][0]["distance"] = 60
        self.write(play="")
        self.now += 5.0
        self.s.step(self.now)
        self.assertEqual([c["kind"] for c in self.sent() if c["kind"] != "say"], ["go_to", "rest"])

    def test_come(self):
        for text in ("підходьте до мене", "до мене"):
            self.hears(text)
            self.assertEqual([c["kind"] for c in self.sent() if c["kind"] != "say"][-1], "go_to", text)

    def test_ready_lets_a_held_one_go_on(self):
        self.hears("готовий")
        self.assertFalse([c for c in self.sent() if c["kind"] != "say"])
        self.write(directives=[{"id": "s1", "kind": "hold"}])
        self.hears("готовий")
        self.assertEqual([c["kind"] for c in self.sent() if c["kind"] != "say"], ["lead"])

    def test_a_member_in_the_open_chat_is_heard(self):
        self.hears("стоп", "all")
        self.assertIn("hold", [c["kind"] for c in self.sent()])


if __name__ == "__main__":
    unittest.main()

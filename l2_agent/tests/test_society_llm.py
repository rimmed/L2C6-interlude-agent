"""
The society's chat through a language model, without a model: :class:`tests.test_llm.FakeOllama` answers.

Run from ``l2_agent/``: ``python -m unittest tests.test_society_llm``.
"""

import json
import random
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent.llm import prompts
from l2_agent.llm.config import LLMConfig
from l2_agent.llm.log import LLMLog
from l2_agent.llm.prompts import plan_rules
from l2_agent.llm.scheduler import LLMScheduler
from l2_agent.llm.schema import PLAY_KINDS
from l2_agent.mind.port import append_line
from l2_agent.society.chat_filter import ChatFilter
from l2_agent.society.llm_backend import LLMTalkerBackend
from l2_agent.society.planner import LLMPlanner
from l2_agent.society.society import PARTY_TIES, SESSION_BUSINESS, Society
from tests.test_llm import STATUS, FakeOllama


def _config(url: str) -> LLMConfig:
    return LLMConfig(url=url, in_flight=2, timeout_s={"event": 2, "plan": 2, "chat": 2})


class ChatFilterTest(unittest.TestCase):
    """What a model wrote: one Ukrainian line a player could type, or the reason it cannot be said."""

    def test_lines_that_pass(self):
        f = ChatFilter(name="Bramwell")
        self.assertEqual(f.check("ага, йду").text, "ага, йду")
        self.assertEqual(f.check("Bramwell: ок, чекаю").text, "ок, чекаю")
        self.assertEqual(f.check('"привіт)"').text, "привіт)")
        self.assertEqual(f.check("-").text, "")
        self.assertEqual(f.check("сам ти бот)))").text, "сам ти бот)))")
        self.assertEqual(f.check("lfp 28 dd").text, "lfp 28 дд")
        self.assertEqual(f.check("gg 👍").text, "гг")
        self.assertEqual(f.check("mp є, йдемо в Hot Springs з Kavron").text, "мп є, йдемо в Hot Springs з Kavron")
        self.assertEqual(f.check("аде́на є").text, "адена є")

    def test_lines_turned_away(self):
        f = ChatFilter(name="Bramwell")
        for raw in ("", "привіт\nяк ти?", "привіт 😀😀", "привіт, [name]", "я ж бот, не знаю", "як мовна модель я не можу",
                    "я лише штучний інтелект", "а" * 101, "privet kak dela", "привет, как дела", "це всё", "нєт, я людина", "та я ж жива людина)",
                    "йдемо quickly before they respawn", "треба потели", "24 дд, пм. Йдемо в Ruins of Agony? why: відповів на оголошення"):
            checked = f.check(raw)
            self.assertFalse(checked.ok, raw)
            self.assertTrue(checked.problem, raw)


class BackendTest(unittest.TestCase):
    """A chat ticket, the filter, one try more with the reason, the log; and giving up."""

    def setUp(self):
        self.fake = FakeOllama()
        self.dir = tempfile.TemporaryDirectory()
        self.scheduler = LLMScheduler(_config(self.fake.url))
        self.log = LLMLog(Path(self.dir.name), "fake")
        self.backend = LLMTalkerBackend("Bramwell", self.scheduler, {"extraversion": 0.9}, log=self.log)
        self.request = {"kind": "question", "key": "", "args": {}, "text": "як справи?", "speaker": "Seliora",
                        "channel": "whisper", "agent": "Bramwell", "state": STATUS, "history": []}

    def tearDown(self):
        self.scheduler.close()
        self.fake.close()
        self.dir.cleanup()

    def poll(self, rid, seconds=5.0):
        end = time.time() + seconds
        while time.time() < end:
            text = self.backend.answered(rid)
            if text is not None:
                return text, ""
            why = self.backend.gave_up(rid)
            if why:
                return None, why
            time.sleep(0.02)
        self.fail("no answer and no refusal")

    def logged(self):
        return [json.loads(x) for p in Path(self.dir.name).rglob("*.jsonl") for x in p.read_text().splitlines()]

    def test_retry_with_the_reason(self):
        answers = iter(["я ж бот)", "норм, качаюсь"])
        self.fake.answer = lambda payload: (next(answers), 0.0)
        text, _ = self.poll(self.backend.ask(self.request))
        self.assertEqual(text, "норм, качаюсь")
        self.assertIn("program", self.fake.calls[1]["messages"][-1]["content"])
        lines = self.logged()
        self.assertEqual([x["check"]["ok"] for x in lines], [False, True])
        self.assertEqual(lines[1]["retry_of"], lines[0]["id"])
        self.assertEqual(lines[1]["used"], "норм, качаюсь")
        self.assertIn("Seliora", self.fake.calls[0]["messages"][-1]["content"])

    def test_gives_up(self):
        self.fake.answer = lambda payload: ("привет", 0.0)
        text, why = self.poll(self.backend.ask(self.request))
        self.assertIsNone(text)
        self.assertIn("Russian", why)
        self.assertEqual(len(self.fake.calls), 2)
        self.fake.status = 500
        text, why = self.poll(self.backend.ask(self.request))
        self.assertIn("500", why)

    def test_a_question_looks_up_the_facts_first(self):
        from l2_agent.kb import KB, Rates
        from l2_agent.llm.tools import Tools
        from tests.test_kb import world

        world(Path(self.dir.name))
        tools = Tools(KB(self.dir.name, prefix="t_", rates=Rates()))
        backend = LLMTalkerBackend("Bramwell", self.scheduler, {}, log=self.log, tools=tools)
        call = [{"function": {"name": "who_drops", "arguments": {"item": "magic ring"}}}]
        self.fake.answer = lambda p: ("", 0.0, call) if "tools" in p else ("гоблін лорд, 50%", 0.0)
        self.backend = backend
        text, _ = self.poll(backend.ask({**self.request, "text": "хто дропає magic ring?"}))
        self.assertEqual(text, "гоблін лорд, 50%")
        self.assertIn("Goblin Lord", self.fake.calls[1]["messages"][0]["content"])  # the facts in the chat prompt
        self.assertNotIn("tools", self.fake.calls[1])
        lines = self.logged()
        self.assertEqual(lines[0]["tools_used"][0]["name"], "who_drops")
        self.assertEqual(lines[0]["meta"]["kind"], "lookup")
        backend.ask({**self.request, "kind": "smalltalk", "text": "ну шо"})  # small talk: no lookup
        time.sleep(0.3)
        self.assertNotIn("tools", self.fake.calls[-1])

    def test_silence(self):
        self.fake.answer = lambda payload: ("-", 0.0)
        self.assertEqual(self.poll(self.backend.ask(self.request)), ("", ""))


class SocietyLLMTest(unittest.TestCase):
    """The society with ``llm``: a whisper is answered by the model; a request still by rules; a failure by templates."""

    def setUp(self):
        self.fake = FakeOllama()
        self.dir = tempfile.TemporaryDirectory()
        root = Path(self.dir.name)
        self.mind = root / "mind"
        folder = self.mind / "kn"
        folder.mkdir(parents=True)
        (folder / "status.json").write_text(json.dumps(
            {"name": "Bramwell", "class_id": 4, "level": 29, "area": "Gludin", "step": ["mind", "hold"],
             "party_leader": "me", "party": [{"name": "Seliora", "class_id": 15}],
             "items": {"soulshot_d": 3000}, "players": [{"name": "Seliora"}]}))
        (folder / "events.jsonl").write_text("")
        self.scheduler = LLMScheduler(_config(self.fake.url))
        self.society = Society(["kn"], rng=random.Random(2), root=self.mind, social_dir=root / "social",
                               persona_dir=root / "persona", llm=self.scheduler, llm_log=LLMLog(root / "llm", "fake"))
        self.society.step(now=time.time())

    def tearDown(self):
        self.scheduler.close()
        self.fake.close()
        self.dir.cleanup()

    def chat(self, name, channel, text):
        append_line(self.mind / "kn" / "events.jsonl", {"id": 1, "time": time.time(), "kind": "chat",
                                                         "channel": channel, "name": name, "text": text, "own": False})

    def says(self):
        path = self.mind / "kn" / "commands.jsonl"
        lines = [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
        return [c for c in lines if c["kind"] == "say"]

    def run_until_said(self, seconds=5.0):
        start = time.time()
        while time.time() - start < seconds:
            self.society.step(time.time() + 10)  # past the reaction time
            if self.says():
                return self.says()
            time.sleep(0.02)
        return []

    def dialogs(self):
        return [json.loads(x) for p in (Path(self.dir.name) / "social" / "dialogs").glob("*.jsonl")
                for x in p.read_text().splitlines()]

    def test_the_model_answers_a_whisper(self):
        self.fake.answer = lambda payload: ("ок", 0.0)
        self.chat("Seliora", "whisper", "привіт, як справи?")
        says = self.run_until_said()
        self.assertEqual(len(says), 1)
        self.assertIn("ок", says[0]["args"]["text"])
        self.assertEqual(says[0]["args"]["to"], "Seliora")
        self.assertEqual(self.dialogs()[-1]["backend"], "llm")
        self.assertEqual(len(self.fake.calls), 1)

    def test_a_request_is_answered_by_rules(self):
        self.chat("Seliora", "party", "сідай")
        self.run_until_said()
        self.assertEqual(self.fake.calls, [])

    def test_templates_when_the_model_fails(self):
        self.fake.status = 500
        self.chat("Seliora", "whisper", "привіт, як справи?")
        self.run_until_said()
        backends = [d.get("backend") for d in self.dialogs()]
        self.assertTrue(backends and backends[-1].startswith("template (llm: http 500"), backends)


def _plan(*commands) -> str:
    return json.dumps({"commands": list(commands)}, ensure_ascii=False)


SIT = {"kind": "sit", "args": {}, "why": "відпочину"}


class PlannerTest(unittest.TestCase):
    """The model steers an agent: on an event and on the plan tick; checked, retried once, logged, or nothing."""

    def setUp(self):
        self.fake = FakeOllama()
        self.dir = tempfile.TemporaryDirectory()
        root = Path(self.dir.name)
        self.mind = root / "mind"
        folder = self.mind / "kn"
        folder.mkdir(parents=True)
        (folder / "status.json").write_text(json.dumps(STATUS))
        (folder / "events.jsonl").write_text("")
        self.scheduler = LLMScheduler(_config(self.fake.url))
        self.planner = LLMPlanner(self.scheduler, LLMLog(root / "llm", "fake"), every_s=100.0, rng=random.Random(1),
                                  dataset_root=root / "dataset")
        self.society = Society(["kn"], rng=random.Random(2), root=self.mind, social_dir=root / "social",
                               persona_dir=root / "persona", planner=self.planner)
        self.start = time.time()
        self.society.step(self.start)

    def tearDown(self):
        self.scheduler.close()
        self.fake.close()
        self.dir.cleanup()

    def event(self, kind, **data):
        append_line(self.mind / "kn" / "events.jsonl", {"id": 5, "time": time.time(), "kind": kind, **data})

    def commands(self):
        path = self.mind / "kn" / "commands.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def run_for(self, at, seconds=3.0, until=None):
        end = time.time() + seconds
        while time.time() < end:
            self.society.step(at)
            if until and until():
                return
            time.sleep(0.02)

    def logged(self):
        return [json.loads(x) for p in (Path(self.dir.name) / "llm").rglob("*.jsonl") for x in p.read_text().splitlines()]

    def test_an_event_asks_and_the_commands_go(self):
        self.fake.answer = lambda payload: (_plan(SIT), 0.0)
        self.event("member_died", name="Seliora")
        self.run_for(self.start + 1, until=lambda: self.commands())
        self.assertEqual([c["kind"] for c in self.commands()], ["sit"])
        self.assertEqual(self.commands()[0]["why"], "відпочину")
        call = self.fake.calls[0]
        self.assertIn("member_died", call["messages"][-1]["content"])
        self.assertEqual(call["format"]["properties"]["commands"]["minItems"], 0)
        self.assertEqual(self.logged()[0]["role"], "event")
        decisions = list((Path(self.dir.name) / "dataset").rglob("decisions.jsonl"))
        self.assertTrue(decisions and "llm" in decisions[0].read_text())
        self.event("member_died", name="Mirena")  # the same kind again soon: no question
        self.run_for(self.start + 2, seconds=0.5)
        self.assertEqual(len(self.fake.calls), 1)

    def test_errors_are_retried_once(self):
        answers = iter([_plan({"kind": "say", "args": {"channel": "party", "text": "привет всем"}, "why": "x"}, SIT),
                        _plan({"kind": "say", "args": {"channel": "party", "text": "сідаю на хвилинку"}, "why": "x"},
                              SIT)])
        self.fake.answer = lambda payload: (next(answers), 0.0)
        self.event("low_supplies", what="soulshot_d", count=50)
        self.run_for(self.start + 1, until=lambda: len(self.commands()) >= 2)
        self.assertEqual([c["kind"] for c in self.commands()], ["say", "sit"])
        self.assertIn("Russian", self.fake.calls[1]["messages"][-1]["content"])
        self.assertEqual([x["check"]["ok"] for x in self.logged()], [False, True])

    def test_nobody_is_called_to_a_place_for_others(self):
        status = {**STATUS, "places": [{"place": "Cruma Marshlands"}]}
        (self.mind / "kn" / "status.json").write_text(json.dumps(status))
        there = [{"kind": "say", "args": {"channel": "shout", "text": "го в Plains of the Lizardmen!"}, "why": "x"},
                 {"kind": "travel", "args": {"place": "Plains of the Lizardmen"}, "why": "x"}]
        self.fake.answer = lambda payload: (_plan(*there, SIT), 0.0)
        self.event("trade_request", player="Kavron")
        self.run_for(self.start + 1, until=lambda: self.commands())
        self.assertEqual([c["kind"] for c in self.commands()], ["sit"])
        self.assertIn("no hunting place", self.fake.calls[1]["messages"][-1]["content"])

    def test_another_character_does_not_go_on_with_the_events_of_the_last(self):
        self.fake.answer = lambda payload: (_plan(SIT), 0.0)
        self.event("agent_started", account="kn")
        self.event("chat", channel="shout", name="Nevo", text="хтось в Dion?")
        self.run_for(self.start + 1, until=lambda: self.commands())
        mind = self.planner.minds["kn"]
        self.assertIn("chat", [e["kind"] for e in mind.events])
        self.event("agent_started", account="kn")  # the same one again: it remembers
        self.run_for(self.start + 2, seconds=0.2)
        self.assertIn("chat", [e["kind"] for e in mind.events])
        self.event("agent_started", account="kn_2")
        self.run_for(self.start + 3, seconds=0.2)
        self.assertEqual([e["kind"] for e in mind.events], ["agent_started"])

    def test_a_line_about_mp_once_in_a_while(self):
        """2026-12-28: 825 of 2949 lines told the party what it sees on the bars."""
        self.fake.answer = lambda payload: (_plan({"kind": "say", "args": {"channel": "party", "text": "мп мало"}, "why": "x"}, SIT), 0.0)
        self.event("agent_started")
        self.run_for(self.start + 1, until=lambda: len(self.commands()) >= 2)
        self.event("trade_request", player="Kavron")
        self.run_for(self.start + 2, until=lambda: len(self.commands()) >= 3)
        self.assertEqual([c["kind"] for c in self.commands()], ["say", "sit", "sit"])
        self.assertEqual([x["check"]["ok"] for x in self.logged()], [True, True], "left out without a second try")

    def test_who_has_no_party_cannot_speak_in_it(self):
        def channels(**status):
            branches = self.planner.schema(False, prompts.channels_of(status))["properties"]["commands"]["items"]["oneOf"]
            say = next(b for b in branches if b["properties"]["kind"]["const"] == "say")
            return say["properties"]["args"]["properties"]["channel"]["enum"]
        everybodys = {"all", "whisper", "shout", "trade"}
        self.assertEqual(set(channels(party=[], clan=None)), everybodys)
        self.assertEqual(set(channels(party=[{"name": "Seliora"}])), everybodys | {"party"})
        self.assertEqual(set(channels(clan={"name": "DawnRiders", "ally": ""})), everybodys | {"clan"})
        self.assertEqual(set(channels(clan={"name": "DawnRiders", "ally": "Dawn"})), everybodys | {"clan", "alliance"})

    def test_a_line_to_an_alliance_it_has_not_goes_elsewhere_or_nowhere(self):
        """2026-12-29: 70 of 329 lines went to the chat of an alliance nobody had."""
        line = {"kind": "say", "args": {"channel": "alliance", "text": "го, де паті?"}, "why": "x"}
        answers = iter([_plan(line), _plan({**line, "args": {**line["args"], "channel": "shout"}}), _plan(line), _plan(line, SIT)])
        self.fake.answer = lambda payload: (next(answers), 0.0)
        self.event("agent_started")
        self.run_for(self.start + 1, until=lambda: self.commands())
        self.assertEqual(self.commands()[0]["args"], {"channel": "shout", "text": "го, де паті?"})
        self.assertIn("you have no alliance", self.fake.calls[1]["messages"][-1]["content"])
        self.assertIn("Channels you can speak in: all, party, whisper, shout, trade.", self.fake.calls[0]["messages"][0]["content"])
        self.event("member_died", name="Seliora")
        self.run_for(self.start + 2, until=lambda: len(self.commands()) >= 2)
        self.assertEqual([c["kind"] for c in self.commands()], ["say", "sit"], "said to nobody twice: left out")

    def test_a_party_line_without_a_party_is_a_whisper(self):
        self.society.links[0].status["party"] = []
        (self.mind / "kn" / "status.json").write_text(json.dumps({**STATUS, "party": []}))
        self.fake.answer = lambda payload: (_plan({"kind": "say", "args": {"channel": "party", "text": "го в паті",
                                                                            "to": "Kavron"}, "why": "x"}), 0.0)
        self.event("agent_started")
        self.run_for(self.start + 1, until=lambda: self.commands())
        self.assertEqual(self.commands()[0]["args"], {"channel": "whisper", "text": "го в паті", "to": "Kavron"})

    def test_the_review_is_skipped_after_an_event_and_comes_on_a_new_level(self):
        self.fake.answer = lambda payload: (_plan(), 0.0)
        self.event("member_died", name="Seliora")
        self.run_for(self.start + 1, until=lambda: self.logged())
        self.planner.minds["kn"].next_plan = self.start + 50
        self.run_for(self.start + 60, seconds=0.3)  # 59 s after the event: skipped
        self.assertEqual(len(self.fake.calls), 1)
        self.assertGreater(self.planner.minds["kn"].next_plan, self.start + 60)
        self.event("level_up", level=29)
        self.run_for(self.start + 61, until=lambda: len(self.logged()) >= 2)
        self.assertEqual(self.logged()[-1]["role"], "plan")
        self.assertEqual(self.logged()[-1]["meta"]["trigger"], "level_up")
        self.assertIn("Now because: level_up", self.fake.calls[-1]["messages"][-1]["content"])

    def test_nothing_is_planned_for_who_logged_out(self):
        """22:30 on 2026-12-25: 17 minutes after its logout the model had an agent shout that it was tired of waiting."""
        self.fake.answer = lambda payload: (_plan(SIT), 0.0)
        path, status = self.mind / "kn" / "status.json", {**STATUS, "time": self.start - 300.0}
        path.write_text(json.dumps(status))
        self.planner.minds["kn"].next_plan = self.start
        self.run_for(self.start + 5, seconds=0.5)
        self.assertEqual((self.fake.calls, self.commands()), ([], []))
        path.write_text(json.dumps({**status, "time": self.start + 6}))
        self.run_for(self.start + 6, until=lambda: self.commands())
        self.assertEqual([c["kind"] for c in self.commands()], ["sit"])

    def test_the_plan_tick_and_nothing_to_change(self):
        self.fake.answer = lambda payload: (_plan(), 0.0)
        self.assertLessEqual(self.planner.minds["kn"].next_plan, self.start + 100)  # the first: spread in 20-100 s
        self.planner.minds["kn"].next_plan = self.start + 100
        self.run_for(self.start + 99, seconds=0.3)
        self.assertEqual(self.fake.calls, [])
        self.run_for(self.start + 101, until=lambda: self.logged())
        self.assertEqual(self.logged()[0]["role"], "plan")
        self.assertEqual(self.commands(), [])

    def test_the_ends_of_a_session_and_the_parties_are_not_the_models(self):
        """21:12 on 2026-12-25: a healer 24 s in the game was logged out by the plan, others stood in ``hold`` alone."""
        kinds = tuple(k for k in PLAY_KINDS if k not in PARTY_TIES | SESSION_BUSINESS)
        rules = plan_rules(kinds)
        self.assertNotIn("\nlog_out {", rules)
        self.assertNotIn("\noffline_shop {", rules)
        self.assertNotIn("\nhold {", rules)
        self.assertIn("\nlog_out {", plan_rules())
        link = self.society.links[0]
        self.society.parties, link.session = True, SimpleNamespace(ending=False)
        self.society._planned(link, [{"kind": k, "args": {}, "why": "x"} for k in ("log_out", "hold", "lead", "sit")],
                              self.start + 1)
        self.assertEqual([c["kind"] for c in self.commands()], ["sit"])

    def test_its_lines_do_not_stop_the_party(self):
        """2026-12-25 21:27: «mp мало, почекай» of a plan, and the leader stood until somebody would say «веди»."""
        say = [{"kind": "say", "args": {"channel": "party", "text": text}, "why": "x"}
               for text in ("mp мало, почекай", "шоти є, баф є", "почекай?")]
        for i, command in enumerate(say):
            self.society._planned(self.society.links[0], [command], self.start + 10 * (i + 1))
        self.assertEqual([c["args"]["text"] for c in self.commands()], ["шоти є, баф є", "почекай?"])

    def test_a_failed_model_sends_nothing(self):
        self.fake.status = 500
        self.event("directive_failed", error="no such player")
        self.run_for(self.start + 1, until=lambda: self.logged())
        self.assertEqual(self.commands(), [])
        self.assertIn("500", self.logged()[0]["check"]["problem"])


if __name__ == "__main__":
    unittest.main()

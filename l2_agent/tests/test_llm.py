"""
The language model's layer without a model: a fake Ollama on a local port answers as a script says.

Run from ``l2_agent/``: ``python -m unittest tests.test_llm``.
"""

import json
import re
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from l2_agent.llm import prompts, schema, words
from l2_agent.llm.client import OllamaClient
from l2_agent.llm.config import LLMConfig
from l2_agent.llm.log import LLMLog
from l2_agent.llm.scheduler import LLMScheduler
from l2_agent.mind import directives as D
from l2_agent.mind import tuning


class FakeOllama:
    """``/api/chat`` answered by ``self.answer(payload)`` (content, delay[, tool_calls]) or an error; records calls."""

    def __init__(self):
        self.calls: list[dict] = []
        self.order: list[str] = []
        self.active = 0
        self.most_active = 0
        self.lock = threading.Lock()
        self.answer = lambda payload: ('{"commands": []}', 0.0)
        self.status = 200
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self._send(200, {"version": "fake"})

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                with fake.lock:
                    fake.calls.append(payload)
                    fake.order.append(payload["messages"][-1]["content"])
                    fake.active += 1
                    fake.most_active = max(fake.most_active, fake.active)
                try:
                    answer = fake.answer(payload)
                    content, delay = answer[0], answer[1]
                    calls = answer[2] if len(answer) > 2 else None
                    time.sleep(delay)
                    if fake.status != 200:
                        self._send(fake.status, {"error": "boom"})
                        return
                    self._send(200, {"message": {"role": "assistant", "content": content,
                                                 **({"tool_calls": calls} if calls else {})}, "done_reason": "stop",
                                     "prompt_eval_count": 100, "eval_count": 20, "load_duration": 1_000_000,
                                     "prompt_eval_duration": 50_000_000, "eval_duration": 200_000_000})
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    with fake.lock:
                        fake.active -= 1

            def _send(self, code, body):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


STATUS = {"time": 0, "name": "Bramwell", "class_id": 4, "level": 28, "hp": [800, 1000], "mp": [150, 300],
          "cp": [500, 500], "dead": False, "sitting": False, "target": None, "adena": 245000,
          "items": dict.fromkeys(("healing_potions", "soulshot_d", "spiritshot_d", "blessed_spiritshot_d",
                                  "mana_potions", "scroll_of_escape"), 3),
          "position": [-49120, 216890, -5080], "area": "Necropolis of Sacrifice", "party_leader": "Bramwell",
          "party": [{"name": "Seliora", "class_id": 15, "level": 25, "hp": 90, "mp": 60, "distance": 180,
                     "leader": False, "sits": False, "target": None}],
          "players": [], "monsters": [], "step": ["mind", "lead"], "play": "rest", "options": [],
          "directives": [{"id": "c1", "kind": "lead", "args": {"healer": "Seliora"}, "why": "w", "age_s": 30}],
          "closed": [], "chat": [], "persona": {"extraversion": 0.8, "risk": 0.85, "honesty": 0.5},
          "mood": {"tilt": 0}}


class ConfigTest(unittest.TestCase):
    """The file over the defaults, the environment over the file."""

    def test_file_then_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "llm.json"
            path.write_text(json.dumps({"model": "m1", "in_flight": 4, "timeout_s": {"chat": 3}, "nonsense": 1}))
            cfg = LLMConfig.load(path, env={"L2_LLM_URL": "http://x:1"})
        self.assertEqual((cfg.model, cfg.in_flight, cfg.url), ("m1", 4, "http://x:1"))
        self.assertEqual(cfg.timeout("chat"), 3)
        self.assertEqual(cfg.timeout("plan"), 20)  # the other roles keep their defaults
        self.assertFalse(cfg.think)

    def test_defaults_without_file(self):
        cfg = LLMConfig.load(Path("/nonexistent/llm.json"), env={})
        self.assertEqual((cfg.model, cfg.in_flight, cfg.keep_alive), ("qwen3.5:9b", 8, -1))


class ClientTest(unittest.TestCase):
    """One call: the payload, the reply, errors as values."""

    def setUp(self):
        self.fake = FakeOllama()
        self.client = OllamaClient(self.fake.url)

    def tearDown(self):
        self.fake.close()

    def test_reply_and_payload(self):
        self.fake.answer = lambda p: ("привіт", 0.0)
        r = self.client.chat("m", [{"role": "user", "content": "x"}], fmt="json", options={"num_ctx": 8192},
                             think=False, keep_alive=-1)
        self.assertTrue(r.ok)
        self.assertEqual(r.text, "привіт")
        self.assertEqual((r.prompt_tokens, r.gen_tokens), (100, 20))
        self.assertAlmostEqual(r.gen_s, 0.2)
        sent = self.fake.calls[0]
        self.assertEqual((sent["think"], sent["keep_alive"], sent["format"], sent["stream"]), (False, -1, "json", False))
        self.assertEqual(self.client.version(), "fake")

    def test_errors_do_not_raise(self):
        self.fake.status = 500
        self.assertTrue(self.client.chat("m", [{"role": "user", "content": "x"}]).error.startswith("http 500"))
        self.fake.status = 200
        self.fake.answer = lambda p: ("late", 1.0)
        self.assertEqual(self.client.chat("m", [{"role": "user", "content": "x"}], timeout=0.2).error, "timeout")
        self.assertIsNotNone(OllamaClient("http://127.0.0.1:9").chat("m", [], timeout=1).error)


class SchedulerTest(unittest.TestCase):
    """Priority, the number in flight, deadlines in the queue and in flight."""

    def setUp(self):
        self.fake = FakeOllama()

    def tearDown(self):
        self.fake.close()

    def scheduler(self, **kw):
        cfg = LLMConfig(url=self.fake.url, **kw)
        s = LLMScheduler(cfg)
        self.addCleanup(s.close)
        return s

    def test_priority_chat_event_plan(self):
        self.fake.answer = lambda p: ("ok", 0.3 if p["messages"][-1]["content"] == "first" else 0.0)
        s = self.scheduler(in_flight=1)
        first = s.submit("chat", [{"role": "user", "content": "first"}])
        time.sleep(0.1)  # the only worker is busy with it
        chat = s.submit("chat", [{"role": "user", "content": "chat"}])
        plan = s.submit("plan", [{"role": "user", "content": "plan"}])
        event = s.submit("event", [{"role": "user", "content": "event"}])
        for t in (first, chat, plan, event):
            self.assertTrue(t.wait(5))
        self.assertEqual(self.fake.order, ["first", "chat", "event", "plan"])
        self.assertEqual(event.reply.text, "ok")
        self.assertGreater(plan.queue_s, 0.2)

    def test_slots_kept_for_chat(self):
        self.fake.answer = lambda p: ("ok", 0.4 if p["messages"][-1]["content"].startswith("plan") else 0.0)
        s = self.scheduler(in_flight=3, chat_slots=1)
        plans = [s.submit("plan", [{"role": "user", "content": f"plan{i}"}]) for i in range(4)]
        time.sleep(0.1)
        chat = s.submit("chat", [{"role": "user", "content": "chat"}])
        self.assertTrue(chat.wait(5))
        self.assertLess(chat.queue_s, 0.2)  # not behind the plans
        self.assertEqual(sum(p.done for p in plans), 0)
        for p in plans:
            self.assertTrue(p.wait(5))
        self.assertEqual(self.fake.most_active, 3)  # two plans and the chat line

    def test_in_flight_limit(self):
        self.fake.answer = lambda p: ("ok", 0.2)
        s = self.scheduler(in_flight=3, chat_slots=0)
        tickets = [s.submit("plan", [{"role": "user", "content": str(i)}]) for i in range(9)]
        for t in tickets:
            self.assertTrue(t.wait(5))
        self.assertEqual(self.fake.most_active, 3)
        self.assertTrue(all(t.state == "done" and t.reply.ok for t in tickets))

    def test_expired_in_queue_is_never_sent(self):
        self.fake.answer = lambda p: ("ok", 0.4)
        s = self.scheduler(in_flight=1)
        busy = s.submit("plan", [{"role": "user", "content": "busy"}])
        time.sleep(0.05)
        late = s.submit("chat", [{"role": "user", "content": "late"}], timeout_s=0.1)
        self.assertTrue(late.wait(5) and busy.wait(5))
        self.assertEqual(late.state, "expired")
        self.assertIsNone(late.reply)
        self.assertNotIn("late", self.fake.order)

    def test_in_flight_cut_by_its_deadline(self):
        self.fake.answer = lambda p: ("slow", 1.5)
        s = self.scheduler(in_flight=1)
        t = s.submit("chat", [{"role": "user", "content": "x"}], timeout_s=0.3)
        self.assertTrue(t.wait(5))
        self.assertEqual((t.state, t.reply.error), ("done", "timeout"))

    def test_options_from_config(self):
        self.fake.answer = lambda p: ("ok", 0.0)
        s = self.scheduler(in_flight=1, model="qwen3.5:9b")
        t = s.submit("chat", [{"role": "user", "content": "x"}], fmt={"type": "object"})
        t.wait(5)
        sent = self.fake.calls[0]
        self.assertEqual(sent["model"], "qwen3.5:9b")
        self.assertEqual(sent["options"]["num_predict"], 60)
        self.assertEqual(sent["options"]["num_ctx"], 8192)
        self.assertEqual(sent["format"], {"type": "object"})
        with self.assertRaises(ValueError):
            s.submit("gossip", [])


class SchemaTest(unittest.TestCase):
    """One branch per kind with exactly the arguments the mind takes."""

    def test_every_kind_has_its_arguments(self):
        for kind in (*D.MODES, *D.BIASES, *D.ACTIONS):
            spec = D.MODE_ARGS.get(kind) or (D.BIAS_ARGS if kind in D.BIASES else D.ACTIONS.get(kind, {}))
            args = schema.args_schema(kind)
            self.assertEqual(set(args["properties"]), {n for n in spec if (kind, n) not in D.INTERNAL}, kind)
            self.assertEqual(set(args["required"]), {n for n, (_, req) in spec.items() if req}, kind)
            self.assertFalse(args["additionalProperties"])
        self.assertEqual(set(schema.args_schema("tune")["properties"]), set(tuning.DEFAULTS))

    def test_commands_schema_branches(self):
        s = schema.commands_schema(["say", "lead"])
        branches = s["properties"]["commands"]["items"]["oneOf"]
        self.assertEqual([b["properties"]["kind"]["const"] for b in branches], ["say", "lead"])
        say = branches[0]["properties"]["args"]["properties"]
        self.assertEqual(say["channel"]["enum"], list(D.CHANNELS))
        self.assertEqual(say["text"]["maxLength"], schema.SAY_MAX)
        self.assertEqual(branches[1]["properties"]["args"]["properties"]["radius"], {"type": "number"})
        self.assertEqual(branches[0]["required"], ["kind", "args", "why"])
        self.assertNotIn("shop_buy", schema.PLAY_KINDS)
        self.assertIn("party_play", schema.PLAY_KINDS)
        json.dumps(schema.commands_schema())  # serialisable for the request

    def test_describe(self):
        text = schema.describe(["party_play", "say", "tune"])
        self.assertIn("party_play {leader: string, role?: tank|dps|support|healer|spoiler, healer?: string}", text)
        self.assertIn("say {channel: all|party|whisper|shout|trade|clan|alliance, text: string, to?: string}", text)
        self.assertIn("pull_radius", text)


class PromptsTest(unittest.TestCase):
    """The state, the events, the persona's words and the rules in the messages."""

    def test_plan_messages(self):
        events = [{"time": 0, "kind": "member_died", "name": "Seliora"}]
        msgs = prompts.plan_messages(STATUS, events, "React to what just happened.", role="tank")
        system, user = msgs[0]["content"], msgs[1]["content"]
        self.assertIn("Bramwell, Knight, level 28, tank", system)
        self.assertIn("outgoing, talkative", system)
        self.assertIn("reckless gambler", system)
        self.assertNotIn("honest", system)  # 0.5 is not marked
        self.assertIn("pull_radius 1100", system)
        self.assertIn("Cyrillic", system)
        self.assertIn("Seliora Cleric L25 hp90%", user)
        self.assertIn('member_died {"name": "Seliora"}', user)
        self.assertTrue(user.endswith("React to what just happened."))

    def test_chat_messages(self):
        request = {"kind": "question", "key": "", "args": {}, "text": "de ty?", "speaker": "Seliora",
                   "channel": "party", "agent": "Bramwell", "state": STATUS,
                   "history": [{"who": "Seliora", "text": "skilky ss?", "time": 1000.0},
                               {"who": "Seliora", "text": "pryvit", "time": 9000.0},
                               {"who": "Bramwell", "text": "привіт", "time": 9001.0},
                               {"who": "Seliora", "text": "de ty?", "time": 9010.0}]}
        msgs = prompts.chat_messages(request, now=9011.0)
        self.assertIn("Necropolis of Sacrifice, HP 80%, adena", msgs[0]["content"])
        about = prompts.chat_messages({**request, "text": "skilky mp?"}, now=9011.0)
        self.assertIn("HP 80%, MP 50%, shots", about[0]["content"], "only when it is asked about them")
        self.assertEqual([m["role"] for m in msgs], ["system", "user", "assistant", "user"])
        self.assertEqual(msgs[1]["content"], "Seliora: pryvit")  # the old question is not a turn
        self.assertEqual(msgs[2]["content"], "привіт")
        self.assertEqual(msgs[3]["content"], "[party] Seliora: de ty?")
        again = prompts.retry_messages(msgs, "ты где", "Russian letters")
        self.assertEqual([m["role"] for m in again], ["system", "user", "assistant", "user", "assistant", "user"])
        self.assertIn("Russian letters", again[-1]["content"])


class WordsTest(unittest.TestCase):
    """The words of the game: 2026-12-28 a tenth of the model's lines had words no player says."""

    def test_the_prompt_shows_no_word_a_line_should_not_have(self):
        for text in (prompts.EXAMPLES.split("\n", 2)[2], prompts.LANGUAGE_FIX, prompts.LANGUAGE_FIRST):
            for word in ("ладно", "щас", "нет", "ss,", "lvl", "мп"):
                self.assertNotIn(word, text)
        for line in prompts.EXAMPLES.splitlines()[2:]:
            self.assertFalse(re.search("[A-Za-z]", line), line)
            self.assertFalse(words.on_supplies(line), line)
            self.assertEqual((words.mend(line), words.odd_word(line)), (line, ""))
        for word, _ in words.GLOSSARY:
            self.assertEqual((words.mend(word), words.odd_word(word)), (word, ""))

    def test_mend(self):
        for wrong, right in (("без сосків, хто тягне?", "без сосок, хто тягне?"), ("mp мало, хіпни", "мп мало, хільни"), ("йду в Hot Springs, pm", "йду в Hot Springs, пм"),
                             ("GG, рушні кончились", "гг, соски закінчились"), ("LFP 28 дд", "LFP 28 дд")):
            self.assertEqual(words.mend(wrong), right)

    def test_odd_words(self):
        self.assertIn("банки", words.odd_word("треба купити потели"))
        self.assertIn("swear", words.odd_word("та блять"))
        self.assertEqual(words.odd_word("застрахуй мене, худий хліб, лікоть"), "")


class SharedFirstTest(unittest.TestCase):
    """Two agents' prompts start with the same rules byte for byte (the server's prefix cache); their own lines after."""

    def test_same_start_own_end(self):
        other = {**STATUS, "name": "Mirena", "class_id": 15, "level": 41, "area": "Dion", "hp": [5, 10]}
        for build, rules in ((prompts.plan_system, prompts.plan_rules()), (prompts.chat_system, prompts.CHAT_RULES)):
            a = build(STATUS, {"extraversion": 0.9}, "tank", "Notes: a")
            b = build(other, {"extraversion": 0.1}, "healer", "")
            self.assertTrue(a.startswith(rules + "\n\nAbout you:\n"))
            self.assertTrue(b.startswith(rules + "\n\nAbout you:\n"))
            self.assertNotIn(STATUS["name"], rules)
            self.assertIn("Mirena", b[len(rules):])
            self.assertTrue(a.endswith(prompts.LANGUAGE_END))
            self.assertGreater(len(rules), 0.8 * len(a))


class LogTest(unittest.TestCase):
    """A line per request with what was shown, what came back and what was used."""

    def test_a_line_per_request(self):
        fake = FakeOllama()
        self.addCleanup(fake.close)
        fake.answer = lambda p: ('{"commands": []}', 0.0)
        s = LLMScheduler(LLMConfig(url=fake.url, in_flight=1))
        self.addCleanup(s.close)
        t = s.submit("plan", [{"role": "user", "content": "x"}], agent="Bramwell", fmt=schema.commands_schema(["sit"]),
                     meta={"tick": 1})
        t.wait(5)
        with tempfile.TemporaryDirectory() as tmp:
            log = LLMLog(Path(tmp), model="qwen3.5:9b")
            log.write(t, check={"valid": False}, used="fallback", now=0)
            log.write(t, check={"valid": True}, used={"commands": ["c1"]}, retry_of=t.id, now=0)
            path = log.path("Bramwell", 0)
            lines = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(lines), 2)
        first = lines[0]
        self.assertEqual((first["role"], first["format"], first["model"], first["meta"]), ("plan", "schema",
                                                                                         "qwen3.5:9b", {"tick": 1}))
        self.assertEqual(first["answer"], '{"commands": []}')
        self.assertEqual(first["reply"]["gen_tokens"], 20)
        self.assertEqual(lines[1]["retry_of"], t.id)


if __name__ == "__main__":
    unittest.main()

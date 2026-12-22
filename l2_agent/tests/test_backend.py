"""
The mind's backend interface: prompt, answer parsing, the CLI backend and the HTTP stub.

Run from ``l2_agent/``: ``python -m unittest tests.test_backend``.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

from l2_agent.mind import backend as b


class ParseTest(unittest.TestCase):
    def test_fenced_answer_with_text_before(self):
        text = 'Ok.\n```json\n{"commands": [{"kind": "lead", "args": {"healer": "Mirena"}, "why": "go"}]}\n```'
        parsed = b.parse_answer(text)
        self.assertEqual([c["kind"] for c in parsed.commands], ["lead"])
        self.assertEqual(parsed.errors, [])

    def test_wrong_commands_are_left_out_the_rest_go(self):
        text = json.dumps({"commands": [
            {"kind": "say", "args": {"channel": "party", "text": "ok"}, "why": "answer"},
            {"kind": "fly", "why": "?"},
            {"kind": "invite", "args": {}, "why": "no player"},
            {"kind": "tune", "args": {"mp_free": 0.6}, "why": "A/B"},
            {"kind": "tune", "args": {"nonsense": 1}, "why": "bad"},
        ]})
        parsed = b.parse_answer(text)
        self.assertEqual([c["kind"] for c in parsed.commands], ["say", "tune"])
        self.assertEqual(len(parsed.errors), 3)

    def test_no_json(self):
        self.assertTrue(b.parse_answer("I would attack.").errors)
        self.assertEqual(b.parse_answer('{"commands": []}').commands, [])


class PromptTest(unittest.TestCase):
    def test_prompt_has_rules_state_and_events_but_no_acks(self):
        events = [{"id": 1, "time": 0, "kind": "chat", "channel": "party", "name": "Mirena", "text": "mp", "own": False},
                  {"id": 2, "time": 0, "kind": "ack", "command_id": "x", "ok": True}]
        messages = b.build_prompt(None, events, persona="calm knight")
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        self.assertIn("calm knight", messages[0]["content"])
        self.assertIn("Mirena: mp", messages[1]["content"])
        self.assertNotIn("ack", messages[1]["content"])

    def test_schema_knows_every_kind(self):
        kinds = {s["properties"]["kind"]["const"] for s in b.command_schemas()}
        self.assertTrue({"lead", "party_play", "invite", "say", "tune", "prefer"} <= kinds)


class BackendTest(unittest.TestCase):
    def test_cli_backend_and_step_write_commands(self):
        answer = {"commands": [{"kind": "sit", "args": {}, "why": "rest"}]}
        script = f"import sys; sys.stdin.read(); print({json.dumps(json.dumps(answer))})"
        cli = b.from_config({"backend": "cli", "argv": [sys.executable, "-c", script]})
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            parsed = b.step(folder, cli, [])
            self.assertEqual(parsed.errors, [])
            line = json.loads((folder / "commands.jsonl").read_text())
            self.assertEqual(line["kind"], "sit")
            self.assertTrue(line["id"])

    def test_http_stub_builds_requests_and_reads_answers(self):
        ollama = b.from_config({"backend": "http", "url": "http://llm:11434/", "model": "qwen"})
        self.assertEqual(ollama.endpoint(), "http://llm:11434/api/chat")
        body = ollama.request([{"role": "user", "content": "hi"}])
        self.assertEqual(body["format"], b.ANSWER_SCHEMA)
        with self.assertRaises(NotImplementedError):
            ollama.decide([])
        sent = []
        openai = b.HttpChatBackend("http://llm:8000", "m", api="openai",
                                   transport=lambda url, body, t: sent.append(url) or
                                   {"choices": [{"message": {"content": '{"commands": []}'}}]})
        self.assertEqual(openai.decide([]), '{"commands": []}')
        self.assertEqual(sent, ["http://llm:8000/v1/chat/completions"])


if __name__ == "__main__":
    unittest.main()

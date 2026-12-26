"""
The OpenAI client (vLLM) without a model: a fake ``/v1/chat/completions`` on a local port.

Run from ``l2_agent/``: ``python -m unittest tests.test_llm_openai``.
"""

import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from l2_agent.llm.client import OllamaClient, OpenAIClient, make_client
from l2_agent.llm.config import VLLM_DEFAULTS, LLMConfig
from l2_agent.llm.scheduler import LLMScheduler


class FakeOpenAI:
    """``/v1/chat/completions`` answered by ``self.answer(payload)`` -> (content, delay[, tool_calls]); records calls."""

    def __init__(self):
        self.calls: list[dict] = []
        self.answer = lambda payload: ('{"commands": []}', 0.0)
        self.status = 200
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path == "/version":
                    self._send(200, {"version": "0.36.0"})
                else:
                    self._send(200, {"data": [{"id": "qwen"}]})

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.calls.append(payload)
                answer = fake.answer(payload)
                time.sleep(answer[1])
                if fake.status != 200:
                    self._send(fake.status, {"error": {"message": "boom"}})
                    return
                calls = answer[2] if len(answer) > 2 else None
                message = {"role": "assistant", "content": answer[0] if not calls else None}
                if calls:
                    message["tool_calls"] = calls
                try:
                    self._send(200, {"choices": [{"message": message,
                                                  "finish_reason": "tool_calls" if calls else "stop"}],
                                     "usage": {"prompt_tokens": 120, "completion_tokens": 15}})
                except (BrokenPipeError, ConnectionResetError):
                    pass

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


class OpenAIClientTest(unittest.TestCase):
    """Ollama's arguments in OpenAI's form, the answer back as an :class:`LLMReply`."""

    def setUp(self):
        self.fake = FakeOpenAI()
        self.addCleanup(self.fake.close)
        self.client = OpenAIClient(self.fake.url)

    def test_reply_and_payload(self):
        schema = {"type": "object"}
        reply = self.client.chat("qwen", [{"role": "user", "content": "план"}], fmt=schema,
                                 options={"temperature": 0.7, "num_ctx": 8192, "num_predict": 320}, think=False,
                                 keep_alive=-1)
        self.assertTrue(reply.ok)
        self.assertEqual((reply.text, reply.prompt_tokens, reply.gen_tokens, reply.done_reason),
                         ('{"commands": []}', 120, 15, "stop"))
        sent = self.fake.calls[0]
        self.assertEqual(sent["response_format"], {"type": "json_schema",
                                                   "json_schema": {"name": "answer", "schema": schema}})
        self.assertEqual(sent["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual((sent["max_tokens"], sent["temperature"], sent["stream"]), (320, 0.7, False))
        self.assertNotIn("keep_alive", sent)
        self.assertNotIn("options", sent)
        self.client.chat("qwen", [{"role": "user", "content": "чат"}])
        self.assertNotIn("response_format", self.fake.calls[1])

    def test_tool_calls_both_ways(self):
        calls = [{"id": "c1", "type": "function", "function": {"name": "find_mob", "arguments": '{"name": "goblin"}'}}]
        self.fake.answer = lambda p: ("", 0.0, calls)
        reply = self.client.chat("qwen", [{"role": "user", "content": "де гобліни?"}], tools=[{"type": "function"}])
        self.assertEqual(reply.tool_calls, [{"id": "c1", "function": {"name": "find_mob",
                                                                      "arguments": {"name": "goblin"}}}])
        self.assertEqual(self.fake.calls[0]["tools"], [{"type": "function"}])
        history = [{"role": "user", "content": "де гобліни?"},
                   {"role": "assistant", "content": "", "tool_calls": reply.tool_calls},
                   {"role": "tool", "content": '{"place": "Gludin"}', "tool_name": "find_mob"}]
        self.fake.answer = lambda p: ("біля глудіна", 0.0)
        self.client.chat("qwen", history)
        sent = self.fake.calls[1]["messages"]
        self.assertEqual(sent[1]["tool_calls"][0], {"id": "c1", "type": "function",
                                                    "function": {"name": "find_mob", "arguments": '{"name": "goblin"}'}})
        self.assertEqual(sent[2]["tool_call_id"], "c1")
        self.assertNotIn("tool_name", sent[2])

    def test_errors_do_not_raise(self):
        self.fake.status = 500
        reply = self.client.chat("qwen", [{"role": "user", "content": "x"}])
        self.assertFalse(reply.ok)
        self.assertIn("500", reply.error)
        self.fake.status = 200
        self.fake.answer = lambda p: ("пізно", 1.0)
        self.assertEqual(self.client.chat("qwen", [{"role": "user", "content": "x"}], timeout=0.2).error, "timeout")
        self.assertIsNone(OpenAIClient("http://127.0.0.1:9").chat("q", [], timeout=0.5).text or None)
        self.assertEqual(self.client.version(), "0.36.0")


class EngineTest(unittest.TestCase):
    """The engine picks the client; vLLM's server, model and concurrency unless the file gives them."""

    def test_config_and_client(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "llm.json"
            cfg = LLMConfig.load(path, env={"L2_LLM_ENGINE": "vllm"})
            self.assertEqual((cfg.url, cfg.model, cfg.in_flight), (VLLM_DEFAULTS["url"], "qwen", 24))
            self.assertIsInstance(make_client(cfg), OpenAIClient)
            path.write_text(json.dumps({"engine": "vllm", "url": "http://x:9000", "in_flight": 16}))
            cfg = LLMConfig.load(path, env={})
            self.assertEqual((cfg.url, cfg.model, cfg.in_flight), ("http://x:9000", "qwen", 16))
            cfg = LLMConfig.load(Path(tmp) / "none.json", env={})
            self.assertEqual(cfg.engine, "ollama")
            self.assertIsInstance(make_client(cfg), OllamaClient)

    def test_the_tool_loop_over_vllm(self):
        fake = FakeOpenAI()
        self.addCleanup(fake.close)
        call = [{"id": "c9", "type": "function", "function": {"name": "where_to_hunt", "arguments": "{}"}}]
        fake.answer = lambda p: ('{"commands": []}', 0.0) if "response_format" in p or p["messages"][-1]["role"] == "tool" \
            else ("", 0.0, call)
        s = LLMScheduler(LLMConfig(engine="vllm", url=fake.url, model="qwen", in_flight=1))
        self.addCleanup(s.close)
        seen = []
        t = s.submit("plan", [{"role": "user", "content": "plan"}], fmt={"type": "object"}, tools=[{"type": "function"}],
                     runner=lambda name, args: seen.append(name) or '{"place": "Cruma"}')
        self.assertTrue(t.wait(5))
        self.assertEqual(t.reply.text, '{"commands": []}')
        self.assertEqual(seen, ["where_to_hunt"])
        self.assertEqual(fake.calls[-1]["response_format"]["type"], "json_schema")
        self.assertNotIn("tools", fake.calls[-1])


if __name__ == "__main__":
    unittest.main()

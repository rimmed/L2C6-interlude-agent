"""
Where the model is and how long each kind of request may take.

The defaults are what the measurements of 2026-12-20 chose (``llm_bench`` on ``claude/llm-bench``): qwen3.5:9b on the
VM with the GPU, without thinking, 8 requests in flight (the server has 8 slots of 8192 tokens). They are overridden
by ``<STATE_DIR>/llm.json`` and then by ``L2_LLM_ENGINE`` / ``L2_LLM_URL`` / ``L2_LLM_MODEL``. With the engine
"vllm" the server, the model name and the concurrency are vLLM's (:data:`VLLM_DEFAULTS`) unless the file gives them.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from ..config import STATE_DIR

CONFIG_PATH = STATE_DIR / "llm.json"
#: the kinds of requests, the order is their priority (an event first)
ROLES = ("chat", "event", "plan")


#: the settings of the vLLM server (llm_bench/results/vllm_vs_ollama.md): ``--served-model-name qwen`` on port 8000;
#: it is best at 16-32 requests at once (the card full), so more go in flight than Ollama's 8 slots
VLLM_DEFAULTS = {"url": "http://192.168.1.131:8000", "model": "qwen", "in_flight": 24, "chat_slots": 4}


@dataclass
class LLMConfig:
    """The model, the server and the limits of each kind of request."""

    #: "ollama" (``/api/chat``) or "vllm" (the OpenAI API); measured 2026-12-25 on the same card: vLLM with the AWQ
    #: model 1.9 plans/s and 10 chat lines/s against Ollama's 0.8 and 2.9 (llm_bench/results/vllm_vs_ollama.md)
    engine: str = "ollama"
    url: str = "http://192.168.1.131:11434"
    model: str = "qwen3.5:9b"
    num_ctx: int = 8192
    temperature: float = 0.7
    #: thinking took 1 min per decision on qwen3.5:9b and cut 29 % of the answers: off
    think: bool = False
    #: the model stays loaded (a cold start is 5-60 s, the first read from the disk 140-180 s)
    keep_alive: int | str = -1
    #: requests in flight at once; more than the server's OLLAMA_NUM_PARALLEL only queue there
    in_flight: int = 8
    #: of them, kept for chat lines: events and plans take at most ``in_flight - chat_slots`` (measured 2026-12-20:
    #: 8 schema plans at once take 7.7 s p50 / 10.7 s p90, so a chat line behind them expired)
    chat_slots: int = 2
    #: seconds from the submit to the answer, by role: a request still queued then is dropped, one in flight is cut
    timeout_s: dict = field(default_factory=lambda: {"chat": 6.0, "event": 15.0, "plan": 20.0})
    #: the most tokens of an answer, by role
    num_predict: dict = field(default_factory=lambda: {"chat": 60, "event": 320, "plan": 320})

    def timeout(self, role: str) -> float:
        return float(self.timeout_s.get(role, 10.0))

    def max_tokens(self, role: str) -> int:
        return int(self.num_predict.get(role, 320))

    @classmethod
    def load(cls, path: Path | None = None, env: dict | None = None) -> "LLMConfig":
        """The defaults, the file on top (unknown keys ignored), the environment on top of that."""
        path = CONFIG_PATH if path is None else path
        env = os.environ if env is None else env
        cfg = cls()
        given: set[str] = set()
        if path.exists():
            known = {f.name for f in fields(cls)}
            for key, value in json.loads(path.read_text(encoding="utf-8")).items():
                if key not in known:
                    continue
                given.add(key)
                if isinstance(getattr(cfg, key), dict) and isinstance(value, dict):
                    value = {**getattr(cfg, key), **value}
                setattr(cfg, key, value)
        if env.get("L2_LLM_ENGINE"):
            cfg.engine = env["L2_LLM_ENGINE"]
        if cfg.engine == "vllm":  # its own server, model name and concurrency unless they are given
            for key, value in VLLM_DEFAULTS.items():
                if key not in given:
                    setattr(cfg, key, value)
        if env.get("L2_LLM_URL"):
            cfg.url = env["L2_LLM_URL"]
        if env.get("L2_LLM_MODEL"):
            cfg.model = env["L2_LLM_MODEL"]
        return cfg

    def as_dict(self) -> dict:
        return asdict(self)

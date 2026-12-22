"""
The model's data set: every call with what it was shown, what came back and what the game got.

``dataset/llm/<YYYY-MM-DD>/<agent>.jsonl`` (beside ``dataset/mind``, run from ``l2_agent/``), one line per request:
the role (event / plan / chat), the full messages, the format (``schema``, ``json`` or none), the raw answer and the
server's timings, how long it waited in the queue, the check of the answer, whether it is a second try (``retry_of``)
and what was used (``used``: the commands with their directive ids, the chat line, or ``fallback`` and why).
About 8 KB a line: a plan's prompt is ~1.8k tokens.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from .scheduler import Ticket

DATASET_DIR = Path("dataset/llm")


class LLMLog:
    """Appends one line per request to the agent's file of the day."""

    def __init__(self, root: Path = DATASET_DIR, model: str = ""):
        self.root = root
        self.model = model
        self._lock = threading.Lock()

    def path(self, agent: str, now: float | None = None) -> Path:
        return self.root / time.strftime("%Y-%m-%d", time.localtime(now)) / f"{agent or 'unknown'}.jsonl"

    def write(self, ticket: Ticket, check: dict | None = None, used=None, retry_of: str | None = None,
              now: float | None = None) -> dict:
        reply = ticket.reply
        fmt = None if ticket.fmt is None else "json" if ticket.fmt == "json" else "schema"
        line = {"time": ticket.submitted, "id": ticket.id, "agent": ticket.agent, "role": ticket.role,
                "model": self.model, "state": ticket.state, "queue_s": ticket.queue_s, "format": fmt,
                "retry_of": retry_of, "meta": ticket.meta, "messages": ticket.messages,
                "tools": [t.get("function", {}).get("name") for t in ticket.tools or []],
                "answer": reply.text if reply else None, "thinking": reply.thinking if reply and reply.thinking else None,
                "tool_calls": reply.tool_calls if reply and reply.tool_calls else None,
                "tools_used": ticket.trace or None,
                "reply": reply.brief() if reply else None, "check": check, "used": used}
        path = self.path(ticket.agent, now)
        raw = json.dumps(line, ensure_ascii=False, default=str) + "\n"
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(raw)
        return line

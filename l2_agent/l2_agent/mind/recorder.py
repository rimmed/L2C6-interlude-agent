"""
The mind's data set: what it was shown and what it decided, for training a planner later.

``dataset/mind/<YYYY-MM-DD>/<account>/obs.jsonl``: one line per look (``status`` or ``wait``): the status the mind
read and the events it got. ``decisions.jsonl``: one line per command with its reason, how long after the last look it
came, and which backend and model decided (given by the caller: ``--backend`` / ``--model`` or ``L2_MIND_BACKEND`` /
``L2_MIND_MODEL``). The agent's journal lines carry the id of the directive in force, so a decision and what came of it
can be joined.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

DATASET_DIR = Path("dataset/mind")


class MindRecorder:
    """Appends the mind's looks and decisions for one account."""

    def __init__(self, account: str, root: Path = DATASET_DIR, backend: str = "", model: str = ""):
        self.account = account
        self.root = root
        self.backend = backend or os.environ.get("L2_MIND_BACKEND", "unknown")
        self.model = model or os.environ.get("L2_MIND_MODEL", "unknown")

    def _dir(self) -> Path:
        path = self.root / time.strftime("%Y-%m-%d") / self.account
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _append(self, name: str, line: dict) -> None:
        with open(self._dir() / name, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")

    def observation(self, kind: str, status: dict | None, events: list[dict] | None = None) -> None:
        now = time.time()
        self._append("obs.jsonl", {"time": round(now, 3), "kind": kind, "status": status, "events": events or []})
        (self._dir() / ".last_obs").write_text(str(now))

    def decision(self, command: dict, ack: dict | None) -> None:
        now = time.time()
        last = self._dir() / ".last_obs"
        since = round(now - float(last.read_text()), 3) if last.exists() else None
        self._append("decisions.jsonl", {"time": round(now, 3), "command": command, "why": command.get("why"),
                                         "ack": ack, "after_obs_s": since, "backend": self.backend,
                                         "model": self.model})

"""
The files between the agent and its mind, in ``<STATE_DIR>/mind/<account>/``:

* ``events.jsonl`` - the agent appends what happened (:mod:`events`) and its answers to commands (``ack``);
* ``status.json`` - the agent's state, rewritten every few seconds (atomically: written aside, then renamed);
* ``commands.jsonl`` - the mind appends commands (``{"id", "kind", "args", "why", "ttl"}``), the agent reads them
  from where it stopped; what was there before the agent started is old and skipped;
* ``agent.json`` - which process runs the agent and since when.

Only the agent writes the first two and only the mind the third, so no file is written from two sides. The two of lines
are put away once a day (:mod:`l2_agent.store.logkeeper`).
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

from ..config import STATE_DIR
from ..store.eventlog import EventLog
from ..store.rawjournal import Follower

log = logging.getLogger(__name__)

MIND_DIR = STATE_DIR / "mind"
STATUS_EVERY_S = 3.0
#: the end of ``events.jsonl`` that is read for the chat before this login
PAST_BYTES = 200_000


def mind_dir(account: str, root: Path | None = None) -> Path:
    return (root or MIND_DIR) / account


def write_json(path: Path, data: dict) -> None:
    """Write a JSON file so a reader never sees half of it."""
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, default=str))
    tmp.replace(path)


def append_line(path: Path, line: dict) -> None:
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")


class MindPort:
    """The agent's end of the files."""

    def __init__(self, account: str, root: Path | None = None):
        self.dir = mind_dir(account, root)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.events = self.dir / "events.jsonl"
        self.log = EventLog("mind", self.events)
        self.status = self.dir / "status.json"
        self.commands = self.dir / "commands.jsonl"
        self.commands.touch()
        self._commands = Follower.at_end(self.commands)  # older commands were for an agent that is gone
        self._status_at = 0.0
        write_json(self.dir / "agent.json", {"account": account, "pid": os.getpid(), "started": time.time()})

    def write_events(self, lines: list[dict]) -> None:
        self.log.write(*lines)

    def past_chat(self) -> list[dict]:
        """The chat lines among the last events of the logins before."""
        return [line for line in self.log.raw.tail(PAST_BYTES) if line.get("kind") == "chat"]

    def status_due(self, now: float) -> bool:
        return now - self._status_at >= STATUS_EVERY_S

    def write_status(self, status: dict, now: float | None = None) -> None:
        self._status_at = time.time() if now is None else now
        write_json(self.status, status)

    def read_commands(self) -> list[dict | str]:
        """The new whole lines of ``commands.jsonl``: each a command, or the text of a line that is no JSON."""
        out: list[dict | str] = []
        for raw in self._commands.read().decode("utf-8", "replace").splitlines():
            if not raw.strip():
                continue
            try:
                out.append(json.loads(raw))
            except json.JSONDecodeError:
                out.append(raw)
        return out

    def close(self) -> None:
        try:
            write_json(self.dir / "agent.json", {"pid": None, "stopped": time.time()})
        except OSError as exc:
            log.warning("Mind port: %s", exc)

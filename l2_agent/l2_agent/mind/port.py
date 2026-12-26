"""
The files between the agent and its mind, in ``<STATE_DIR>/mind/<account>/``:

* ``events.jsonl`` - the agent appends what happened (:mod:`events`) and its answers to commands (``ack``);
* ``status.json`` - the agent's state, rewritten every few seconds (atomically: written aside, then renamed);
* ``commands.jsonl`` - the mind appends commands (``{"id", "kind", "args", "why", "ttl"}``), the agent reads them
  from where it stopped; what was there before the agent started is old and skipped;
* ``agent.json`` - which process runs the agent and since when.

Only the agent writes the first two and only the mind the third, so no file is written from two sides.
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

from ..config import STATE_DIR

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
        self.status = self.dir / "status.json"
        self.commands = self.dir / "commands.jsonl"
        self.commands.touch()
        self._offset = self.commands.stat().st_size  # older commands were for an agent that is gone
        self._status_at = 0.0
        write_json(self.dir / "agent.json", {"account": account, "pid": os.getpid(), "started": time.time()})

    def write_events(self, lines: list[dict]) -> None:
        if not lines:
            return
        with open(self.events, "a", encoding="utf-8") as f:
            for line in lines:
                f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")

    def past_chat(self) -> list[dict]:
        """The chat lines among the last events of the logins before."""
        try:
            with open(self.events, "rb") as f:
                f.seek(max(0, self.events.stat().st_size - PAST_BYTES))
                raw = f.read().decode("utf-8", errors="ignore").splitlines()
        except OSError:
            return []
        out = []
        for text in raw:
            try:
                line = json.loads(text)
            except ValueError:
                continue  # the first one is cut
            if isinstance(line, dict) and line.get("kind") == "chat":
                out.append(line)
        return out

    def status_due(self, now: float) -> bool:
        return now - self._status_at >= STATUS_EVERY_S

    def write_status(self, status: dict, now: float | None = None) -> None:
        self._status_at = time.time() if now is None else now
        write_json(self.status, status)

    def read_commands(self) -> list[dict | str]:
        """The new whole lines of ``commands.jsonl``: each a command, or the text of a line that is no JSON."""
        size = self.commands.stat().st_size
        if size < self._offset:  # the file was started anew
            self._offset = 0
        if size == self._offset:
            return []
        with open(self.commands, "rb") as f:
            f.seek(self._offset)
            data = f.read(size - self._offset)
        end = data.rfind(b"\n")
        if end < 0:
            return []  # a line still being written
        self._offset += end + 1
        out: list[dict | str] = []
        for raw in data[:end].decode("utf-8", "replace").splitlines():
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

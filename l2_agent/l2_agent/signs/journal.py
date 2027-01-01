"""The Seven Signs lines of an agent: ``checkpoints/agent/signs/<agent>.jsonl`` (joining, stones, dives, Mammon)."""

from __future__ import annotations

import time
from pathlib import Path

from ..store.eventlog import EventLog

SIGNS_DIR = Path("checkpoints/agent/signs")


class SignsLog:
    """Appends the Seven Signs events of one agent."""

    def __init__(self, agent: str, root: Path | None = None):
        self.agent = agent
        self.path = (root or SIGNS_DIR) / f"{agent}.jsonl"
        self.events = EventLog("signs", self.path)

    def write(self, kind: str, **fields) -> dict:
        line = {"time": round(time.time(), 2), "agent": self.agent, "kind": kind, **fields}
        self.events.write(line)
        return line

    def read(self, since: float = 0.0) -> list[dict]:
        """What is kept of it, a week at most (:mod:`l2_agent.store.logkeeper`)."""
        return list(self.events.raw.lines(since))

"""The market data set: ``<dir>/<agent>.jsonl``, one line per decision, store, deal and price seen."""

from __future__ import annotations

import time
from pathlib import Path

from ..store.eventlog import EventLog

#: where the market lines of the agents go
MARKET_DIR = Path("checkpoints/agent/market")


class MarketLog:
    """Appends the market events of one agent."""

    def __init__(self, agent: str, root: Path | None = None):
        self.agent = agent
        #: called with every line (``l2_agent.aims.watch``)
        self.listener = None
        self.path = (root or MARKET_DIR) / f"{agent}.jsonl"
        self.events = EventLog("market", self.path)

    def write(self, kind: str, **fields) -> dict:
        line = {"time": round(time.time(), 2), "agent": self.agent, "kind": kind, **fields}
        self.events.write(line)
        if self.listener is not None:
            self.listener(line)
        return line

    def read(self, since: float = 0.0) -> list[dict]:
        """What is kept of it, a week at most (:mod:`l2_agent.store.logkeeper`)."""
        return list(self.events.raw.lines(since))

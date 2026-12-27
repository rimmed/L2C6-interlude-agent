"""The market data set: ``<dir>/<agent>.jsonl``, one line per decision, store, deal and price seen."""

from __future__ import annotations

import json
import time
from pathlib import Path

#: where the market lines of the agents go
MARKET_DIR = Path("checkpoints/agent/market")


class MarketLog:
    """Appends the market events of one agent."""

    def __init__(self, agent: str, root: Path | None = None):
        self.agent = agent
        #: called with every line (``l2_agent.aims.watch``)
        self.listener = None
        self.path = (root or MARKET_DIR) / f"{agent}.jsonl"

    def write(self, kind: str, **fields) -> dict:
        line = {"time": round(time.time(), 2), "agent": self.agent, "kind": kind, **fields}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
        if self.listener is not None:
            self.listener(line)
        return line

    def read(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]

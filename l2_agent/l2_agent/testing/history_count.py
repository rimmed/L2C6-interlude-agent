"""
How many rows of the history real logs would make (:mod:`l2_agent.store.eventlog`), and of which kinds. Only reads.

``python -m l2_agent.testing.history_count [--state DIR] [--hours 3] [--agents 60]``: the last hours of so many agents,
taken at random among those who played then. A day is a day of play, 24 hours.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from collections import Counter
from pathlib import Path

from ..config import STATE_DIR
from ..store.eventlog import EventLog
from ..store.rawjournal import RawJournal

#: a beat of the heart every 90 s: longer without one it did not play
GAP_S = 300.0


class Counted:
    """Stands for the store behind a :class:`CharacterStore`, and for that too: it only counts."""

    history = True

    def __init__(self):
        self.store = self
        self.rows: Counter = Counter()
        self.bytes: Counter = Counter()

    def append(self, rows: list) -> None:
        for table, row in rows:
            kind = row.get("kind") or row.get("channel") or row.get("state") or ""
            failed = " failed" if row.get("status") == "failed" else ""
            self.rows[table, kind + failed] += 1
            self.bytes[table] += len(json.dumps(row, ensure_ascii=False).encode())


class Counting(EventLog):
    """Of an :class:`EventLog` only the choice: the line is in the raw log already."""

    def read(self, since: float, until: float) -> float:
        """Counts what the lines make; the seconds of play by the heartbeats."""
        played, before, raw = 0.0, None, self.raw
        self.raw = _Nowhere()
        for line in raw.lines(since, until):
            if "time" not in line:
                continue
            self.write(line)
            if line.get("kind") == "heartbeat":
                if before is not None and line["time"] - before <= GAP_S:
                    played += line["time"] - before
                before = line["time"]
        return played


class _Nowhere:
    def append(self, *lines: dict) -> None:
        pass


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--state", type=Path, default=STATE_DIR)
    p.add_argument("--hours", type=float, default=3.0)
    p.add_argument("--agents", type=int, default=60)
    args = p.parse_args()
    until = time.time()
    since, counted, seconds = until - args.hours * 3600.0, Counted(), 0.0
    folders = [f for f in (args.state / "mind").glob("*/events.jsonl") if f.stat().st_mtime > since]
    for events in random.Random(0).sample(folders, min(args.agents, len(folders))):
        account = events.parent.name
        seconds += Counting("mind", events, counted).read(since, until)
        name = next((line["name"] for line in RawJournal(events).lines() if line.get("kind") == "agent_started" and "name" in line),
                    account)
        for source, path in (("journal", args.state / "journal" / f"{account}.jsonl"),
                             ("market", args.state / "market" / f"{name}.jsonl"), ("signs", args.state / "signs" / f"{name}.jsonl")):
            Counting(source, path, counted).read(since, until)
    days = seconds / 86400.0
    if not days:
        raise SystemExit("nobody played")
    print(f"{min(args.agents, len(folders))} agents, {24 * days:.0f} hours of play; rows for a day of play:")
    tables = Counter()
    for (table, _), n in counted.rows.items():
        tables[table] += n
    for table, n in tables.most_common():
        print(f"{table}: {n / days:.0f} ({counted.bytes[table] / n:.0f} bytes of JSON each)")
        for (of, kind), m in counted.rows.most_common():
            if of == table and m / days >= 1:
                print(f"    {kind}: {m / days:.0f}")


if __name__ == "__main__":
    main()

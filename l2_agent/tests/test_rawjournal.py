"""
The raw logs and their keeper (:mod:`l2_agent.store.rawjournal`, :mod:`l2_agent.store.logkeeper`): a file put away at
midnight is missed by nobody who writes or reads it.

Run from ``l2_agent/``: ``python -m unittest tests.test_rawjournal``.
"""

import fcntl
import gzip
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from l2_agent.longrun.report import RunReport
from l2_agent.market.journal import MarketLog
from l2_agent.mind import cli
from l2_agent.mind.port import MindPort, append_line
from l2_agent.store.logkeeper import LogKeeper
from l2_agent.store.rawjournal import DAY_S, Follower, RawJournal, day_of, journals
from l2_agent.watcher import Watcher

NOON = time.mktime((2027, 1, 2, 12, 0, 0, 0, 0, -1))


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.now = Path(tmp.name), NOON
        self.keeper = LogKeeper(self.root, keep_days=7, clock=lambda: self.now)

    def raw(self, name="journal/a.jsonl") -> RawJournal:
        return RawJournal(self.root / name)

    def write(self, raw, *numbers, at=None):
        at = self.now if at is None else at
        raw.append(*({"time": at, "n": n} for n in numbers))
        os.utime(raw.path, (at, at))

    def midnight(self):
        self.now += DAY_S
        return self.keeper.tidy()


class KeeperTest(Case):
    def test_a_day_is_put_away_and_read_as_before(self):
        raw = self.raw()
        self.write(raw, 1, 2)
        done = self.midnight()
        self.assertEqual((done.moved, done.packed), (1, 1))
        self.assertFalse(raw.path.exists())
        self.assertEqual([p.name for p in (raw.path.parent / "old" / day_of(NOON)).iterdir()], ["a.jsonl.gz"])
        self.write(raw, 3)
        self.assertEqual([line["n"] for line in raw.lines()], [1, 2, 3])
        self.assertEqual([line["n"] for line in raw.lines(since=self.now - 1)], [3])
        self.assertEqual([line["n"] for line in raw.lines(until=NOON)], [1, 2])

    def test_once_a_day(self):
        raw = self.raw()
        self.write(raw, 1)
        self.midnight()
        self.write(raw, 2)
        self.assertEqual(self.keeper.tidy().moved, 0)
        self.assertTrue(raw.path.exists())

    def test_a_week_is_kept(self):
        raw = self.raw()
        for n in range(10):
            self.write(raw, n)
            self.midnight()
        self.assertEqual([line["n"] for line in raw.lines()], [3, 4, 5, 6, 7, 8, 9])

    def test_only_the_logs_are_touched(self):
        for name in ("accounts/a.json", "market/prices/a.json", "mind/a/status.json", "state_a.json"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{}")
        before = sorted(p for p in self.root.rglob("*.json"))
        for _ in range(10):
            self.midnight()
        self.assertEqual(sorted(p for p in self.root.rglob("*.json")), before)

    def test_a_broken_off_round_is_finished_by_the_next(self):
        raw = self.raw()
        folder = raw.path.parent / "old" / day_of(NOON)
        folder.mkdir(parents=True)
        (folder / "a.jsonl").write_text('{"time": 1, "n": 1}\n')  # moved, not compressed
        (folder / "b.jsonl.gz.tmp").write_bytes(b"half")
        self.write(raw, 2)
        self.midnight()
        self.assertEqual([line["n"] for line in raw.lines()], [1, 2])
        self.assertEqual([p.name for p in folder.iterdir()], ["a.jsonl.gz"])

    def test_two_keepers_do_not_meet(self):
        self.keeper.tidy()
        with open(self.keeper.mark.with_suffix(".lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertIsNone(self.keeper.tidy())

    def test_the_output_of_a_process_goes_on_through_its_handle(self):
        path = self.root / "logs" / "a.log"
        path.parent.mkdir()
        with open(path, "ab", buffering=0) as out:
            out.write(b"before\n")
            os.utime(path, (NOON, NOON))
            self.midnight()
            out.write(b"after\n")
        self.assertEqual(path.read_bytes(), b"after\n")
        with gzip.open(path.parent / "old" / day_of(NOON) / "a.log.gz") as f:
            self.assertEqual(f.read(), b"before\n")


class ReadersTest(Case):
    def test_the_follower_misses_nothing(self):
        raw = self.raw()
        self.write(raw, 1)
        follower = Follower(raw.path)
        self.assertEqual(follower.read().count(b"\n"), 1)
        self.write(raw, 2)
        self.midnight()
        self.assertEqual(follower.read(), b"")  # nothing written since: later
        self.write(raw, 3, 4, 5)
        self.assertEqual([json.loads(x)["n"] for x in follower.read().splitlines()], [2, 3, 4, 5])
        self.assertEqual(follower.read(), b"")

    def test_half_a_line_waits(self):
        raw = self.raw()
        self.write(raw, 1)
        with open(raw.path, "a") as f:
            f.write('{"n"')
        follower = Follower(raw.path)
        self.assertEqual(follower.read().count(b"n"), 1)
        with open(raw.path, "a") as f:
            f.write(": 2}\n")
        self.assertEqual(json.loads(follower.read()), {"n": 2})

    def test_the_tail_reaches_into_the_day_before(self):
        raw = self.raw()
        self.write(raw, 1, 2, 3)
        size = raw.path.stat().st_size // 3
        self.midnight()
        self.write(raw, 4)
        self.assertEqual([line["n"] for line in raw.tail(2 * size + 5)], [3, 4])
        self.assertEqual([line["n"] for line in raw.tail(10_000)], [1, 2, 3, 4])

    def test_a_command_given_at_midnight_arrives(self):
        port = MindPort("a", self.root / "mind")
        append_line(port.commands, {"id": "0"})
        self.assertEqual(len(port.read_commands()), 1)
        append_line(port.commands, {"id": "1"})
        os.utime(port.commands, (NOON, NOON))
        self.midnight()
        self.assertEqual(port.read_commands(), [])
        append_line(port.commands, {"id": "2"})
        self.assertEqual([c["id"] for c in port.read_commands()], ["1", "2"])

    def test_the_cursor_goes_on_after_a_restart(self):
        folder = self.root / "mind" / "a"
        raw = RawJournal(folder / "events.jsonl")
        self.write(raw, 1)
        self.assertEqual(len(cli.Cursor(folder, "t").read()), 1)
        self.write(raw, 2)
        self.midnight()
        self.write(raw, 3)
        self.assertEqual([e["n"] for e in cli.Cursor(folder, "t").read()], [2, 3])
        (folder / "cursor.t").write_text("0")  # as it was written before there were keepers
        self.assertEqual([e["n"] for e in cli.Cursor(folder, "t").read()], [3])

    def test_the_watcher_reads_over_midnight(self):
        raw = self.raw("journal/ag1.jsonl")
        self.write(raw, 1)
        watcher, seen = Watcher("ag", self.root / "journal", self.root / "known"), []
        watcher.take = lambda _account, _char, line: seen.append(line["n"]) or []
        watcher.poll()
        self.write(raw, 2)
        self.midnight()
        watcher.poll()
        self.write(raw, 3)
        watcher.poll()
        self.assertEqual(seen, [2, 3])

    def test_the_report_of_a_run_over_midnight(self):
        run = RawJournal(self.root / "run" / "run.jsonl")
        run.append({"time": NOON - 10, "kind": "run", "online": 1, "pool": 1, "players": [["a", "Ann"]]},
                   {"time": NOON - 5, "kind": "started", "account": "a", "name": "Ann"},
                   {"time": NOON + 2 * DAY_S, "kind": "run_over"})
        market = MarketLog("a", self.root / "market")
        market.events.raw.append({"time": NOON, "kind": "store_open", "store": "sell"})
        os.utime(market.path, (NOON, NOON))
        self.midnight()
        report = RunReport.read(self.root / "run", self.root / "mind", self.root / "market")
        self.assertEqual(report.stores["sell"], 1)
        self.assertEqual([j.path.name for j in journals(self.root / "market")], ["a.jsonl"])


if __name__ == "__main__":
    unittest.main()

"""
What of an agent's logs goes into the history, and the history in the tables (the second part is skipped where there is no
MariaDB).

Run from ``l2_agent/``: ``python -m unittest tests.test_eventlog``.
"""

import json
import logging
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from l2_agent.journal import Journal
from l2_agent.market.journal import MarketLog
from l2_agent.store import CharacterStore, FileStore
from l2_agent.store import client as client_module
from l2_agent.store.client import StoreClient
from l2_agent.store.database import Database
from l2_agent.store.eventlog import ADENA, REPEAT_S, STATE_S, EventLog, chosen
from l2_agent.store.lease import LeaseDesk
from l2_agent.store.migrations import Migrations
from l2_agent.store.server import StoreServer
from l2_agent.store.spool import BAD, Spool
from l2_agent.store.vault import PasswordVault
from l2_agent.store.writequeue import WriteQueue
from tests.mariadb_server import TestServer

T = 1_798_800_000.0
SERVER = TestServer()


class Kept:
    """A store that only keeps what it is told."""

    history = True

    def __init__(self):
        self.rows = []

    def same(self, name, account):
        pass

    def append(self, account, rows):
        self.rows += [(account, *row) for row in rows]


def rows(source, **line):
    return chosen(source, {"time": T, **line})


def tables(source, **line):
    return [table for table, _ in rows(source, **line)]


class ChoiceTest(unittest.TestCase):
    def test_what_is_too_much_stays_in_the_raw_log(self):
        for kind in ("hunt", "walk", "step", "buy", "link"):
            self.assertEqual(tables("journal", kind=kind, status="ok"), [], kind)
        self.assertEqual(tables("journal", kind="tactic", status="note"), [])
        self.assertEqual(tables("journal", kind="quest_log", status="note", has={1: 2}), [])
        for kind in ("chat", "player_near", "step_started"):
            self.assertEqual(tables("mind", kind=kind, name="A"), [], kind)
        for kind in ("store_seen", "decision", "craft_wish", "craft"):  # the journal tells what it crafted
            self.assertEqual(tables("market", kind=kind), [], kind)

    def test_a_failure_with_its_reason_and_without_its_packets(self):
        (_, e), = rows("journal", kind="walk", status="failed", reason="no way", seconds=3.5, level=21, account="a", at=[1, 2, 3],
                       packets=[[0, ">", "0x1", 2, "00"]], within=["step"])
        self.assertEqual((e["kind"], e["status"], e["reason"], e["seconds"], e["level"]), ("walk", "failed", "no way", 3.5, 21))
        self.assertEqual(e["data"], {"at": [1, 2, 3], "within": ["step"]})

    def test_death_names_who_did_it(self):
        mob = rows("journal", kind="death", status="note", level=30, by="Turak Orc", by_player=False, attackers=["Turak Orc"])
        self.assertEqual([t for t, _ in mob], ["event", "milestone"])
        self.assertNotIn("person", mob[1][1])
        self.assertEqual(mob[1][1]["data"]["by"], "Turak Orc")
        player = rows("journal", kind="death", status="note", level=30, by="Vexara", by_player=True)
        self.assertEqual([r["person"] for _, r in player], ["Vexara", "Vexara"])

    def test_milestones(self):
        self.assertEqual(rows("mind", kind="level_up", level=20), [("milestone", {"at": T, "kind": "level", "value": 20})])
        change = dict(kind="class_change", to="Knight", class_id=4, level=20)
        self.assertEqual(rows("journal", status="ok", **change)[1][1]["value"], 4)
        self.assertEqual(tables("journal", status="failed", **change), ["event"])
        self.assertEqual(tables("journal", kind="raid", status="note", boss=25001, phase="loot"), ["event", "milestone"])
        self.assertEqual(tables("journal", kind="raid", status="note", boss=25001, phase="fight"), ["event"])

    def test_deals_in_stores_and_with_merchants(self):
        (table, d), = rows("market", kind="deal", side="bought", item_id=1864, count=5, price=300, **{"with": "Vexara"})
        self.assertEqual((table, d["side"], d["price"], d["person"], d["channel"]), ("deal", "bought", 300, "Vexara", "store"))
        back = rows("market", kind="offline_back", store="sell", deals=[{"item_id": 1, "count": 2, "price": 3}])
        self.assertEqual([(t, r.get("channel")) for t, r in back], [("event", None), ("deal", "offline")])
        npc = rows("journal", kind="sell", status="ok", npc=30001, sold=[[1864, 5, 100], [1865, 1, 50]])
        self.assertEqual([(t, r["item_id"], r["count"], r["price"], r["channel"]) for t, r in npc],
                         [("deal", 1864, 5, 100, "npc"), ("deal", 1865, 1, 50, "npc")])

    def test_a_trade_has_a_price_only_when_it_is_known(self):
        def prices(give, take, status="done"):
            return [(r["side"], r["item_id"], r["price"]) for t, r in
                    rows("market", kind="deal", player="Vexara", give=give, take=take, status=status) if t == "deal"]
        self.assertEqual(prices({"1864": 10}, {str(ADENA): 5000}), [("sold", 1864, 500)])
        self.assertEqual(prices({str(ADENA): 600}, {"1864": 2}), [("bought", 1864, 300)])
        self.assertEqual(prices({"1864": 10}, {"1865": 1}), [("sold", 1864, None), ("bought", 1865, None)])
        self.assertEqual(prices({"1": 1, "2": 1}, {str(ADENA): 5000}), [("sold", 1, None), ("sold", 2, None)])
        self.assertEqual(prices({"1864": 10}, {str(ADENA): 5000}, "cancelled"), [])

    def test_long_things_are_cut(self):
        (_, e), = rows("market", kind="store_open", title="x" * 999, items=list(range(99)))
        self.assertLess(len(json.dumps(e["data"])), 400)


class EventLogTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.kept = Path(tmp.name), Kept()
        self.store = CharacterStore(self.kept, "aden401")

    def log(self, source):
        return EventLog(source, self.root / "x.jsonl", self.store)

    def test_the_raw_log_has_it_all(self):
        log = self.log("journal")
        log.write({"time": T, "kind": "hunt", "status": "ok"}, {"time": T, "kind": "death", "status": "note"})
        self.assertEqual([line["kind"] for line in log.raw.lines()], ["hunt", "death"])
        self.assertEqual([(a, t) for a, t, _ in self.kept.rows], [("aden401", "event"), ("aden401", "milestone")])

    def test_files_have_no_history(self):
        log = EventLog("journal", self.root / "x.jsonl", CharacterStore(FileStore(self.root), "aden401"))
        with mock.patch("l2_agent.store.eventlog.chosen", side_effect=AssertionError):
            log.write({"time": T, "kind": "death", "status": "note"})
        self.assertEqual(len(list(log.raw.lines())), 1)

    def test_a_strange_line_does_not_end_the_play(self):
        with self.assertLogs("l2_agent.store.eventlog"):
            self.log("market").write({"time": T, "kind": "deal", "side": "sold"})
        self.assertEqual(self.kept.rows, [])

    def test_the_same_failure_is_counted(self):
        log = self.log("journal")
        for t in (0, 5, 10, REPEAT_S + 1):
            log.write({"time": T + t, "kind": "walk", "status": "failed", "reason": "no way"})
        log.write({"time": T, "kind": "walk", "status": "failed", "reason": "dead end"})
        self.assertEqual([r["data"]["times"] if "data" in r else 1 for _, _, r in self.kept.rows], [1, 3, 1])

    def test_a_session_tells_now_and_then(self):
        log = self.log("mind")
        log.write({"time": T, "kind": "agent_started"})
        for n in range(8):
            log.write({"time": T + 90 * n, "kind": "heartbeat", "level": 20 + n, "exp": n, "adena": 5})
        log.write({"time": T + 700, "kind": "agent_stopped"})
        self.assertEqual([(r["state"], r["at"] - T, r.get("level")) for _, _, r in self.kept.rows],
                         [("start", 0, None), ("on", 0, 20), ("on", 360, 24), ("stop", 700, 27)])
        self.assertGreater(360, STATE_S)

    def test_the_logs_of_the_play_write_through_it(self):
        journal = Journal(self.root / "j.jsonl")
        market = MarketLog("Borvik", self.root)
        journal.events.store = market.events.store = self.store
        with journal.action("sell", npc=1):
            journal.tell(sold=[[1864, 5, 100]])
        market.write("store_deal", store="sell", side="sold", item_id=1, count=1, price=9, **{"with": "A"})
        self.assertEqual([r["channel"] for _, _, r in self.kept.rows], ["npc", "store"])

    def test_who_killed_it(self):
        journal = Journal()
        journal.messages += [(T, 36, ["Turak Orc", 50]), (T + 5, 37, ["Vexara", 80]), (T + 6, 35, [12])]
        self.assertEqual(journal.killer(T + 7), "Vexara")
        self.assertIsNone(journal.killer(T + 100))


class TablesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        SERVER.start()
        cls.addClassCleanup(SERVER.stop)
        logging.disable(logging.WARNING)
        cls.addClassCleanup(logging.disable, logging.NOTSET)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        SERVER.fresh()
        self.db = Database(unix_socket=SERVER.socket, user="root", size=6)
        self.addCleanup(self.db.close)
        Migrations(self.db).apply()

    def queue(self):
        return WriteQueue(self.db, Spool(self.root / "spool"), host="here")

    def rows(self, sql, *args):
        with self.db.transaction() as t:
            return t.rows(sql, args)

    def tell(self, q, *lines, source="mind", account="aden401"):
        q.append(account, "Borvik", [[t, r] for line in lines for t, r in chosen(source, line)])

    def test_every_kind_of_row(self):
        q = self.queue()
        self.tell(q, {"time": T, "kind": "agent_started"}, {"time": T + 1, "kind": "heartbeat", "level": 20, "exp": 7, "adena": 1})
        self.tell(q, {"time": T + 2, "kind": "death", "status": "note", "level": 20, "by": "Vexara", "by_player": True}, source="journal")
        self.tell(q, {"time": T + 3, "kind": "deal", "player": "Vexara", "give": {"5": 1}, "take": {"6": 1}, "status": "done"},
                  source="market")
        self.tell(q, {"time": T + 4, "kind": "heartbeat", "level": 21, "exp": 9, "adena": 3}, {"time": T + 5, "kind": "agent_stopped"})
        self.assertTrue(q.flush())
        s, = self.rows("SELECT * FROM play_session")
        self.assertEqual([s[c] for c in ("host", "level_from", "level_to", "exp_from", "exp_to", "adena_to", "end_reason")],
                         ["here", 20, 21, 7, 9, 3, "stop"])
        self.assertEqual((s["ended_at"] - s["started_at"]).total_seconds(), 5)
        events = self.rows("SELECT e.*, p.name FROM event e JOIN person p USING (person_id) ORDER BY at")
        self.assertEqual([(e["kind"], e["source"], e["name"], e["session_id"]) for e in events],
                         [("death", "journal", "Vexara", s["session_id"]), ("deal", "market", "Vexara", s["session_id"])])
        self.assertEqual([(d["side"], d["price"]) for d in self.rows("SELECT * FROM deal ORDER BY deal_id")],
                         [("sold", None), ("bought", None)])
        self.assertEqual([m["kind"] for m in self.rows("SELECT * FROM milestone")], ["death"])

    def test_a_session_that_was_cut_off(self):
        q = self.queue()
        self.tell(q, {"time": T, "kind": "agent_started"}, {"time": T + 60, "kind": "heartbeat", "level": 20})
        q.flush()
        q = self.queue()  # the service began anew, the session goes on
        self.tell(q, {"time": T + 400, "kind": "heartbeat", "level": 21})
        q.flush()
        self.tell(q, {"time": T + 900, "kind": "agent_started"})
        q.flush()
        got = self.rows("SELECT *, TIMESTAMPDIFF(SECOND, started_at, ended_at) AS s FROM play_session ORDER BY session_id")
        self.assertEqual([(r["s"], r["end_reason"], r["level_to"]) for r in got], [(400, "lost", 21), (0, None, None)])

    def test_the_same_clan_at_each_login(self):
        q = self.queue()
        for n, (kind, clan) in enumerate((("joined", "Wolves"), ("joined", "Wolves"), ("left", "Wolves"), ("joined", "Wolves"),
                                          ("joined", "Foxes"))):
            self.tell(q, {"time": T + n, "kind": f"clan_{kind}", "name" if kind == "joined" else "clan": clan})
            if n % 2:
                q.flush()
        q.flush()
        told = self.rows("SELECT m.kind, c.name FROM milestone m JOIN known_clan c USING (clan_id) ORDER BY at")
        self.assertEqual([(r["kind"][5:], r["name"]) for r in told],
                         [("joined", "Wolves"), ("left", "Wolves"), ("joined", "Wolves"), ("joined", "Foxes")])

    def test_it_waits_on_the_disk_for_the_database(self):
        q = self.queue()
        SERVER.down()
        try:
            for n in range(2):
                self.tell(q, {"time": T + n, "kind": "level_up", "level": 20 + n})
                self.assertFalse(q.flush())
        finally:
            SERVER.up()
        q = self.queue()
        self.tell(q, {"time": T + 2, "kind": "level_up", "level": 22})
        self.assertTrue(q.flush())
        self.assertEqual([m["value"] for m in self.rows("SELECT value FROM milestone ORDER BY milestone_id")], [20, 21, 22])
        self.assertEqual(Spool(self.root / "spool").history(), [])

    def test_a_bad_row_does_not_stop_the_others(self):
        q = self.queue()
        q.append("aden402", "Mirena", [["nonsense", {"at": T}]])
        self.tell(q, {"time": T, "kind": "level_up", "level": 20})
        self.assertTrue(q.flush())
        self.assertEqual(self.rows("SELECT COUNT(*) n FROM milestone")[0]["n"], 1)
        self.assertEqual(len(list((self.root / "spool" / BAD).glob("history-*"))), 1)

    def test_through_the_service_and_never_twice(self):
        server = StoreServer(self.queue(), PasswordVault.add_key(self.root / "key"), LeaseDesk(self.db, "here"), self.root / "s").start()
        self.addCleanup(server.stop)
        for target in ("AGAIN_S", "AGAIN_MOST_S"):
            patch = mock.patch.object(client_module, target, 0.05)
            patch.start()
            self.addCleanup(patch.stop)
        client = StoreClient(f"unix://{self.root / 's'}", "Borvik")
        self.addCleanup(client.close, 0.1)
        ask, lost = client._ask, []

        def answer_lost(method, *args, **fields):
            out = ask(method, *args, **fields)
            if method == "append" and not lost:
                lost.append(1)
                raise ConnectionError("the answer did not come")
            return out

        client._ask = answer_lost
        log = EventLog("mind", self.root / "e.jsonl", CharacterStore(client, "aden401", "Borvik"))
        for n in range(20):
            log.write({"time": T + n, "kind": "level_up", "level": n})
        end = time.monotonic() + 10
        while server.queue.counts["history"] < 20 and time.monotonic() < end:
            time.sleep(0.05)
        self.assertTrue(client.close(5.0))
        self.assertTrue(lost)
        self.assertEqual([m["value"] for m in self.rows("SELECT value FROM milestone ORDER BY at")], list(range(20)))

    def test_too_much_waits(self):
        with mock.patch.object(client_module, "HISTORY", 10):
            client = StoreClient(f"unix://{self.root / 'nobody'}", "Borvik")
            client.append("aden401", [["deal", {"n": n}] for n in range(5)] + [["event", {"n": n}] for n in range(9)])
            with client._lock:
                told = [row for _, row in client._told] + [row for row in (client._telling or (0, "", []))[2]]
            client.close(0.0)
        self.assertEqual(sum(t == "deal" for t, _ in told), 5)
        self.assertEqual([r["n"] for t, r in told if t == "event"][-1], 8)
        self.assertLessEqual(len(told), 10)


if __name__ == "__main__":
    unittest.main()

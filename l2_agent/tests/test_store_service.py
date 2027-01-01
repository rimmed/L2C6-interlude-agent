"""
The memory of an agent in the database: every piece there and back, and the service between the agents and the tables
(skipped where there is no MariaDB).

Run from ``l2_agent/``: ``python -m unittest tests.test_store_service``.
"""

import copy
import json
import logging
import tempfile
import threading
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from l2_agent.store import AgentStore, CharacterStore
from l2_agent.store import client as client_module
from l2_agent.store.client import AgentTaken, Refused, StoreClient
from l2_agent.store.database import Database
from l2_agent.store.files import FILES
from l2_agent.store.lease import LASTS_S, LeaseDesk
from l2_agent.store.migrations import Migrations
from l2_agent.store.server import StoreServer
from l2_agent.store.spool import BAD, Spool
from l2_agent.store.tablekinds import OF_CHARACTER
from l2_agent.store.tablemap import PIECES, TABLES
from l2_agent.store.vault import PasswordVault
from l2_agent.store.writequeue import WriteQueue
from tests.mariadb_server import TestServer
from tests.store_samples import T, samples

SERVER = TestServer()
AGENT, ACCOUNT, SECOND = "Borvik", "aden401", "aden401_2"


def setUpModule():
    SERVER.start()
    logging.disable(logging.WARNING)


def tearDownModule():
    logging.disable(logging.NOTSET)
    SERVER.stop()


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        SERVER.fresh()
        self.db = Database(unix_socket=SERVER.socket, user="root", size=6)
        self.addCleanup(self.db.close)
        Migrations(self.db).apply()
        self.pieces = samples(self.root / "files", AGENT, ACCOUNT, SECOND)
        # as the server gives the account on: the password is the vault's affair
        self.hidden = {**self.pieces, "account": {**self.pieces["account"], "password": ["ab" * 30, 1]}}

    def queue(self):
        return WriteQueue(self.db, Spool(self.root / "spool"))

    @staticmethod
    def key(kind):
        return ACCOUNT if kind in OF_CHARACTER else AGENT

    def save_all(self, q):
        for kind, data in self.hidden.items():
            q.save(kind, self.key(kind), AGENT, data)

    def rows(self, sql, *args):
        with self.db.transaction() as t:
            return t.rows(sql, args)

    def count(self, table):
        return self.rows(f"SELECT COUNT(*) n FROM {table}")[0]["n"]


class PiecesTest(Case):
    def test_every_piece_has_its_tables(self):
        self.assertEqual(set(PIECES), set(FILES))
        self.assertEqual(set(PIECES), set(self.pieces))
        self.assertEqual({k for k, p in PIECES.items() if p.of == "character"}, OF_CHARACTER)
        self.assertEqual({t for p in PIECES.values() for t in p.tables}, set(TABLES))

    def test_there_and_back(self):
        q = self.queue()
        with self.assertNoLogs("l2_agent.store.tablemap", logging.ERROR):
            self.save_all(q)
            self.assertTrue(q.flush())
        self.assertEqual(q.counts["refused"], 0)
        # another service, which knows nothing yet
        again = self.queue()
        for kind, data in self.hidden.items():
            got = json.loads(json.dumps(again.load(kind, self.key(kind))))
            if kind == "clan_heard":  # when it may join comes with every status of the agent
                data = {k: v for k, v in data.items() if k not in ("join_after", "create_after")}
            if kind in ("clan", "clan_heard"):  # one opinion of a clan for the player, whoever heard of it
                self.assertLessEqual(data.pop("clans").items(), got.pop("clans").items(), kind)
            self.assertEqual(got, data, kind)

    def test_nothing_changed_nothing_written(self):
        q = self.queue()
        self.save_all(q)
        q.flush()
        for other in (q, self.queue()):  # also by one that has read it first
            for kind in self.hidden:
                other.load(kind, self.key(kind))
            self.save_all(other)
            with mock.patch("l2_agent.store.database.Transaction.insert_all") as insert, \
                    mock.patch("l2_agent.store.database.Transaction.insert_numbered") as numbered, \
                    mock.patch("l2_agent.store.database.Transaction.delete") as delete, \
                    mock.patch("l2_agent.store.database.Transaction.execute") as execute:
                self.assertTrue(other.flush())
            self.assertEqual([c.call_args_list for c in (insert, numbered, delete, execute)], [[]] * 4)

    def test_only_what_changed(self):
        q = self.queue()
        self.save_all(q)
        q.flush()
        prices, state = copy.deepcopy(self.pieces["prices"]), copy.deepcopy(self.pieces["state"])
        numbers = {r["seen_id"] for r in self.rows("SELECT seen_id FROM price_seen")}
        del prices["57"][0], prices["shelf"]["57"]
        prices["57"].append({"price": 8, "kind": "bid", "who": "New One", "time": T + 2, "count": 1})
        state["quest_slow"].clear()
        state["done_quests"].append(6)
        for queue in (q, self.queue()):  # the second has not written it itself
            queue.save("prices", AGENT, AGENT, prices)
            queue.save("state", ACCOUNT, AGENT, state)
            queue.flush()
            self.assertEqual(queue.load("prices", AGENT), {k: v for k, v in prices.items() if v})
            self.assertEqual(queue.load("state", ACCOUNT), state)
        self.assertEqual(len(numbers & {r["seen_id"] for r in self.rows("SELECT seen_id FROM price_seen")}), 2)

    def test_talk_is_kept_when_the_agent_forgets_it(self):
        q, social = self.queue(), copy.deepcopy(self.pieces["social"])
        social["people"]["Crier"] = {"attitude": 0.0, "facts": [], "met": T, "seen": T, "lines": [
            {"time": T, "who": "Crier", "channel": "shout", "text": "WTS"}]}
        q.save("social", AGENT, AGENT, social)
        q.flush()
        self.assertEqual(self.count("relation"), 2)  # a crier is nobody it knows
        social["people"]["Ann"]["lines"] = [{"time": T + 9, "who": "Ann", "channel": "party", "text": "go"}]
        q.save("social", AGENT, AGENT, social)
        q.flush()
        self.assertEqual(self.count("chat_line"), 4)
        self.assertEqual([x["text"] for x in q.load("social", AGENT)["people"]["Ann"]["lines"]], ["привіт", "hi", "hi", "go"])

    def test_two_minds_about_one_clan(self):
        """The agent and its talk both move the opinion: neither undoes what the other felt."""
        agent, talk = self.hidden["clan"], copy.deepcopy(self.hidden["clan_heard"])
        talk["clans"] = copy.deepcopy(agent["clans"])
        q = self.queue()
        q.save("clan", ACCOUNT, AGENT, agent)
        q.flush()
        talk, agent = q.load("clan_heard", AGENT) or {**talk, "clans": {}}, q.load("clan", ACCOUNT)
        before = agent["clans"]["Iron Oath"]["opinion"]
        talk["clans"]["Iron Oath"] = copy.deepcopy(agent["clans"]["Iron Oath"])
        q.save("clan_heard", AGENT, AGENT, {**talk, "clans": {}})
        q.flush()
        talk = q.load("clan_heard", AGENT)
        talk["clans"]["Iron Oath"]["opinion"] = round(before + 0.3, 3)
        agent["clans"]["Iron Oath"].update(opinion=round(before - 0.1, 3), asked=T + 50)
        q.save("clan_heard", AGENT, AGENT, talk)
        q.save("clan", ACCOUNT, AGENT, agent)
        q.flush()
        after = q.load("clan", ACCOUNT)["clans"]["Iron Oath"]
        self.assertEqual((after["opinion"], after["asked"]), (round(before + 0.2, 3), T + 50))

    def test_who_is_whose(self):
        q = self.queue()
        q.save("roster", AGENT, AGENT, self.pieces["roster"])
        q.save("state", SECOND, AGENT, self.pieces["state"])
        q.flush()
        rows = self.rows("SELECT g.code, a.key_name, c.kind FROM game_character c JOIN account a USING (account_id) "
                         "JOIN agent g USING (agent_id) ORDER BY a.key_name")
        self.assertEqual([tuple(r.values()) for r in rows], [(AGENT, ACCOUNT, "first"), (AGENT, SECOND, "healer")])
        self.assertIsNone(q.load("state", "nobody"))
        self.assertEqual(self.count("agent"), 1)  # asking makes nobody

    def test_a_piece_removed(self):
        q = self.queue()
        q.save("offline", ACCOUNT, AGENT, self.pieces["offline"])
        q.flush()
        q.save("offline", ACCOUNT, AGENT, None)
        q.flush()
        self.assertIsNone(q.load("offline", ACCOUNT))
        with self.assertRaises(ValueError):
            q.save("state", ACCOUNT, AGENT, None)

    def test_one_bad_piece_does_not_stop_the_others(self):
        q = self.queue()
        q.save("commissions", ACCOUNT, AGENT, [{"item_id": 1, "buyer": "x" * 99, "price": 1, "town": "", "at": T}])
        q.save("stowed", ACCOUNT, AGENT, [1])
        q.save("state", "whose", "", self.pieces["state"])
        failed = q.commit("tuning", ACCOUNT, AGENT, {"x": float("inf")})
        self.assertTrue(q.flush())
        self.assertEqual((q.counts["refused"], q.load("stowed", ACCOUNT)), (3, [1]))
        self.assertIsInstance(failed.exception(1), ValueError)
        self.assertEqual(len(list((self.root / "spool" / BAD).iterdir())), 3)
        q.save("tuning", ACCOUNT, AGENT, {"x": 1})  # a good one later is taken
        q.flush()
        self.assertEqual(q.load("tuning", ACCOUNT), {"x": 1})


class LeaseTest(Case):
    def test_one_at_a_time(self):
        now = [datetime(2027, 1, 1, tzinfo=UTC)]
        here, there = (LeaseDesk(self.db, h, lambda: now[0]) for h in ("here", "there"))
        self.assertEqual(here.take(AGENT, 1), "")
        self.assertEqual(here.take(AGENT, 1), "")
        self.assertIn("here", here.take(AGENT, 2))
        self.assertIn("here", there.take(AGENT, 5))
        now[0] += timedelta(seconds=LASTS_S - 1)
        here.renew()
        now[0] += timedelta(seconds=LASTS_S - 1)
        self.assertNotEqual(there.take(AGENT, 5), "")
        here.give_back(AGENT, 1)
        self.assertEqual(there.take(AGENT, 5), "")
        now[0] += timedelta(seconds=LASTS_S + 1)  # that machine is gone
        self.assertEqual(here.take(AGENT, 2), "")


class ServiceTest(Case):
    def setUp(self):
        super().setUp()
        self.vault = PasswordVault.add_key(self.root / "key")
        self.socket = self.root / "s"
        self.server = self.serve()
        self.addCleanup(lambda: self.server.stop())
        for target, value in (("AGAIN_S", 0.05), ("AGAIN_MOST_S", 0.2), ("COMMIT_S", 0.5)):
            patch = mock.patch.object(client_module, target, value)
            patch.start()
            self.addCleanup(patch.stop)

    def serve(self, host="here"):
        return StoreServer(self.queue(), self.vault, LeaseDesk(self.db, host), self.socket).start()

    def client(self, agent=AGENT):
        c = StoreClient(f"unix://{self.socket}", agent)
        self.addCleanup(c.close, 0.1)
        return c

    def until(self, what, seconds=10.0):
        end = time.monotonic() + seconds
        while not what():
            self.assertLess(time.monotonic(), end, "it does not happen")
            time.sleep(0.02)

    def test_an_agent_and_its_characters(self):
        c = self.client()
        player = AgentStore(c, AGENT)
        first, second = player.character(ACCOUNT, home=ACCOUNT), player.character(SECOND, home=ACCOUNT)
        self.assertIsNone(first.login.load())
        first.login.commit(self.pieces["account"])
        second.state.save(self.pieces["state"])
        first.offline.commit(self.pieces["offline"])  # kept under the name of the player
        player.persona.save(self.pieces["persona"])
        self.assertEqual(first.login.load(), self.pieces["account"])
        self.assertEqual(CharacterStore(c, ACCOUNT).offline.load(), self.pieces["offline"])
        first.offline.remove()
        self.assertEqual((first.offline.load(), first.offline.version(), second.state.load()),
                         (None, None, self.pieces["state"]))
        secret = self.rows("SELECT password_enc FROM account WHERE key_name = %s", ACCOUNT)[0]["password_enc"]
        self.assertNotIn(self.pieces["account"]["password"].encode(), secret)

    def test_what_is_saved_is_what_was_meant(self):
        c, data = self.client(), {"x": 1}
        tuning = CharacterStore(c, ACCOUNT).tuning
        tuning.save(data)
        data["x"] = 2
        self.assertEqual(tuning.load(), {"x": 1})
        version = tuning.version()
        self.assertEqual(tuning.version(), version)
        tuning.save(data)
        self.assertNotEqual(tuning.version(), version)

    def test_the_database_goes_and_comes_back(self):
        c = self.client()
        store = CharacterStore(c, ACCOUNT)
        store.tuning.commit({"x": 1})
        version = store.tuning.version()
        SERVER.down()
        try:
            store.stowed.save([1])
            started = time.monotonic()
            store.offline.commit(self.pieces["offline"])  # safe in the spool
            store.login.commit(self.pieces["account"])
            self.assertLess(time.monotonic() - started, 8.0)
            self.assertEqual(store.tuning.version(), version)
            left = list((self.root / "spool").glob("*.json"))
            self.assertGreaterEqual(len(left), 2)
            self.assertFalse([p for p in left if "пароль" in p.read_text()])
            self.server.stop()  # and the service as well
        finally:
            SERVER.up()
        self.server = self.serve()
        self.until(lambda: not list((self.root / "spool").glob("*.json")))
        self.assertEqual(store.stowed.load(), [1])
        self.assertEqual(store.offline.load(), self.pieces["offline"])
        self.assertEqual(store.login.load(), self.pieces["account"])

    def test_the_play_goes_on_without_the_service(self):
        c = self.client()
        store = CharacterStore(c, ACCOUNT)
        store.tuning.commit({"x": 1})
        version = store.tuning.version()
        self.server.stop()
        started = time.monotonic()
        for i in range(100):
            store.stowed.save([i])
        self.assertEqual(store.tuning.version(), version)
        store.offline.commit(self.pieces["offline"])
        self.assertLess(time.monotonic() - started, 3.0)
        got = []
        asks = threading.Thread(target=lambda: got.append(store.stowed.load()), daemon=True)
        asks.start()  # who wants to remember waits
        time.sleep(0.3)
        self.assertEqual(got, [])
        self.server = self.serve()
        asks.join(10.0)
        self.assertEqual(got, [[99]])
        self.until(lambda: self.count("offline_store") == 1)

    def test_the_last_changes_go_at_the_end(self):
        c = self.client()
        CharacterStore(c, ACCOUNT).stowed.save([7])
        self.assertTrue(c.close())
        self.server.stop()
        self.assertEqual(self.queue().load("stowed", ACCOUNT), [7])

    def test_nobody_plays_it_twice(self):
        c = self.client()
        AgentStore(c, AGENT).persona.load()
        with mock.patch("l2_agent.store.client.os.getpid", lambda: 1):
            with self.assertRaises(AgentTaken):
                AgentStore(self.client(), AGENT).persona.load()
            AgentStore(self.client(""), AGENT).persona.load()  # the society only looks after it
            c.close()
            self.until(lambda: AGENT not in self.server.leases.mine)
            AgentStore(self.client(), AGENT).persona.load()

    def test_nonsense_is_refused_and_the_service_goes_on(self):
        c = self.client()
        with self.assertRaises(Refused):
            c.load("nonsense", "x")
        with self.assertRaises(Refused):
            c.commit("commissions", ACCOUNT, [{"item_id": "x"}])
        self.assertIsNone(c.load("stowed", ACCOUNT))


if __name__ == "__main__":
    unittest.main()

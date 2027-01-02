"""
The agents' schema on a real MariaDB (skipped where none is installed): the SQL files, the pool, the days of the history;
and the vault of the passwords, which needs no server.

Run from ``l2_agent/``: ``python -m unittest tests.test_store_db``.
"""

import tempfile
import threading
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pymysql

from l2_agent.store import StoreUnavailable
from l2_agent.store.database import Database, may_repeat, name
from l2_agent.store.keeper import TABLES, Keeper
from l2_agent.store.migrations import FOLDER, MigrationError, Migrations
from l2_agent.store.vault import PasswordVault, VaultError
from tests.mariadb_server import TestServer

SERVER = TestServer()
NOW = datetime(2027, 1, 20, 9, tzinfo=UTC)


def setUpModule():
    SERVER.start()


def tearDownModule():
    SERVER.stop()


class Case(unittest.TestCase):
    migrated = True

    def setUp(self):
        SERVER.fresh()
        self.db = self.open()
        if self.migrated:
            Migrations(self.db).apply()

    def open(self, **more):
        db = Database(**{"unix_socket": SERVER.socket, "user": "root", "size": 2, **more})
        self.addCleanup(db.close)
        return db

    def agent(self, t, code="aden401"):
        """An agent with an account and a character: their numbers."""
        a = t.insert("agent", {"code": code, "created_at": NOW})
        acc = t.insert("account", {"agent_id": a, "key_name": code, "login": code, "password_enc": b"x",
                                   "key_version": 1, "created_at": NOW})
        return a, acc, t.insert("game_character", {"account_id": acc, "name": code.title()})


class MigrationsTest(Case):
    migrated = False

    def folder(self, **files):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for k, text in files.items():
            (Path(tmp.name) / f"{k.strip('_')}.sql").write_text(text)
        return Path(tmp.name)

    def test_the_schema_is_made_once(self):
        m = Migrations(self.db)
        self.assertEqual(m.version(), 0)
        self.assertEqual(len(m.apply()), len(list(FOLDER.glob("*.sql"))))
        self.assertEqual((m.apply(), m.version()), ([], len(m.files)))
        with self.db.transaction() as t:
            tables = {next(iter(r.values())) for r in t.rows("SHOW TABLES")}
        self.assertEqual(len(tables), 38)  # 37 of the agents and schema_version
        self.assertLessEqual(set(TABLES), tables)

    def test_it_goes_on_where_it_broke_off(self):
        folder = self.folder(_001_a="CREATE TABLE a (i INT);\nCREATE TABLE b (i NONSENSE);\n")
        with self.assertRaises(pymysql.err.Error):
            Migrations(self.db, folder).apply()
        self.assertEqual(Migrations(self.db, folder).version(), 0)
        (folder / "001_a.sql").write_text("CREATE TABLE a (i INT);\nCREATE TABLE b (i INT);\n")
        m = Migrations(self.db, folder)
        self.assertEqual((m.apply(), m.version()), (["001_a"], 1))

    def test_what_does_not_fit_is_refused(self):
        folder = self.folder(_001_a="CREATE TABLE a (i INT);\n", _002_b="CREATE TABLE b (i INT);\n")
        Migrations(self.db, folder).apply()
        (folder / "001_a.sql").write_text("CREATE TABLE a (i BIGINT);\n")
        with self.assertRaises(MigrationError):
            Migrations(self.db, folder).apply()
        (folder / "001_a.sql").write_text("CREATE TABLE a (i INT);\n")
        (folder / "002_b.sql").rename(folder / "003_b.sql")
        with self.assertRaises(MigrationError):
            Migrations(self.db, folder)
        (folder / "003_b.sql").unlink()
        with self.assertRaises(MigrationError):  # the code is older than the schema
            Migrations(self.db, folder).apply()

    def test_the_reader_sees_no_password(self):
        m = Migrations(self.db)
        m.apply()
        SERVER.sql("DROP USER IF EXISTS reader@localhost", "CREATE USER reader@localhost IDENTIFIED BY 'r'")
        m.let_read("reader", "localhost")
        reader = self.open(user="reader", password="r")
        with reader.transaction() as t:
            self.assertEqual(t.rows("SELECT login FROM account") + t.rows("SELECT * FROM event"), [])
        for sql in ("SELECT password_enc FROM account", "DELETE FROM event"):
            with self.assertRaises(pymysql.err.OperationalError), reader.transaction() as t:
                t.rows(sql)


class DatabaseTest(Case):
    def test_all_or_nothing(self):
        with self.assertRaises(KeyError), self.db.transaction() as t:
            self.agent(t)
            raise KeyError
        with self.db.transaction() as t:
            self.assertIsNone(t.row("SELECT * FROM agent"))
            self.agent(t)
        with self.db.transaction() as t:
            self.assertEqual(t.row("SELECT code, created_at FROM agent"),
                             {"code": "aden401", "created_at": NOW.replace(tzinfo=None)})

    def test_many_rows_and_those_there_already(self):
        with self.db.transaction() as t:
            _, _, c = self.agent(t)
            t.insert_all("stock_item", ("character_id", "item_id", "count"), [(c, i, 1) for i in range(1200)], ("count",))
            t.insert_all("stock_item", ("character_id", "item_id", "count"), [(c, 5, 7), (c, 2000, 9)], ("count",))
            self.assertEqual(t.row("SELECT COUNT(*) n, SUM(count) s FROM stock_item"), {"n": 1201, "s": 1199 + 7 + 9})
            self.assertEqual(t.insert_all("stock_item", ("character_id",), []), 0)

    def test_names_keep_their_letters(self):
        with self.db.transaction() as t:
            for who in ("Ann", "ann", "Ánn", "Борвік"):
                t.insert("person", {"name": who})
            self.assertEqual(t.row("SELECT COUNT(*) n FROM person WHERE name = 'ann'")["n"], 1)

    def test_with_the_agent_goes_what_is_its_own(self):
        with self.db.transaction() as t:
            a, _, c = self.agent(t)
            t.execute("UPDATE agent SET main_character_id = %s", [c])
            p = t.insert("person", {"name": "Ann"})
            t.insert("relation", {"agent_id": a, "person_id": p})
            t.insert("milestone", {"at": NOW, "character_id": c, "kind": "level"})
            t.execute("DELETE FROM agent WHERE agent_id = %s", [a])
            for table, left in (("account", 0), ("game_character", 0), ("relation", 0), ("milestone", 0), ("person", 1)):
                self.assertEqual(t.row(f"SELECT COUNT(*) n FROM {table}")["n"], left, table)

    def test_the_server_goes_and_comes_back(self):
        with self.db.transaction() as t:
            self.agent(t)
        SERVER.down()
        try:
            for _ in range(3):  # more often than there are connections
                with self.assertRaises(StoreUnavailable), self.db.transaction() as t:
                    t.rows("SELECT 1")
        finally:
            SERVER.up()
        with self.db.transaction() as t:
            self.assertEqual(t.row("SELECT COUNT(*) n FROM agent")["n"], 1)

    def test_two_that_wait_for_each_other(self):
        with self.db.transaction() as t:
            for i in (1, 2):
                t.insert("person", {"name": f"p{i}"})
        met, failed = threading.Barrier(2), []

        def write(first, second):
            try:
                with self.db.transaction() as t:
                    t.execute("UPDATE person SET game_char_id = 1 WHERE name = %s", [first])
                    met.wait(10)
                    t.execute("UPDATE person SET game_char_id = 2 WHERE name = %s", [second])
            except pymysql.err.OperationalError as exc:
                failed.append(may_repeat(exc))

        threads = [threading.Thread(target=write, args=a) for a in (("p1", "p2"), ("p2", "p1"))]
        for th in threads:
            th.start()
        for th in threads:
            th.join(20)
        self.assertEqual(failed, [True])

    def test_only_names_are_names(self):
        for bad in ("a b", "a`", "", "A;"):
            with self.assertRaises(ValueError):
                name(bad)


class KeeperTest(Case):
    def event(self, t, at, kind="x"):
        t.insert("event", {"at": at, "agent_id": 1, "source": "mind", "kind": kind})

    def kinds(self):
        with self.db.transaction() as t:
            return [r["kind"] for r in t.rows("SELECT kind FROM event ORDER BY at")]

    def test_two_weeks_and_no_more(self):
        clock = [NOW]
        keeper = Keeper(self.db, clock=lambda: clock[0])
        done = keeper.round()
        self.assertEqual({t: len(d) for t, d in done.made.items()}, dict.fromkeys(TABLES, 8))
        self.assertEqual(keeper.round().made["event"], [])
        with self.db.transaction() as t:
            self.event(t, NOW, "first day")
            self.event(t, NOW + timedelta(days=1), "second day")
        for _ in range(14):
            clock[0] += timedelta(days=1)
            done = keeper.round()
            self.assertEqual((len(done.made["event"]), done.dropped["event"]), (1, []))
        clock[0] += timedelta(days=1)
        self.assertEqual(keeper.round().dropped["event"], [date(2027, 1, 20)])
        self.assertEqual(self.kinds(), ["second day"])

    def test_nothing_is_lost_when_it_did_not_run(self):
        with self.db.transaction() as t:
            self.event(t, NOW - timedelta(days=1), "before the first round")
        Keeper(self.db, clock=lambda: NOW).round()
        with self.db.transaction() as t:
            self.event(t, NOW + timedelta(days=12), "no day was made for it")
        done = Keeper(self.db, clock=lambda: NOW + timedelta(days=13)).round()
        self.assertEqual((done.dropped["event"], len(done.made["event"])), ([], 13))
        self.assertEqual(self.kinds(), ["before the first round", "no day was made for it"])
        with self.db.transaction() as t:
            rows = t.rows("SELECT partition_name p, table_rows n FROM information_schema.partitions "
                          "WHERE table_schema = DATABASE() AND table_name = 'event' AND partition_name = 'p20270201'")
        self.assertEqual(len(rows), 1)


class VaultTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "keys" / "passwords.key"

    def test_there_and_back(self):
        vault = PasswordVault.add_key(self.path)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        secret, version = vault.encrypt("пароль 1", "aden401")
        self.assertNotIn("пароль".encode(), secret)
        self.assertNotEqual(secret, vault.encrypt("пароль 1", "aden401")[0])
        self.assertEqual(PasswordVault.read(self.path).decrypt(secret, version, "aden401"), "пароль 1")

    def test_a_new_key_beside_the_old_one(self):
        old = PasswordVault.add_key(self.path).encrypt("one", "a")
        vault = PasswordVault.add_key(self.path)
        self.assertEqual((old[1], vault.encrypt("two", "a")[1], vault.decrypt(*old, "a")), (1, 2, "one"))

    def test_what_was_touched_is_refused(self):
        vault = PasswordVault.add_key(self.path)
        secret, version = vault.encrypt("hunter22", "a")
        for args in ((secret, version, "b"), (secret[:-1] + bytes([secret[-1] ^ 1]), version, "a"), (b"", version, "a"),
                     (secret, 9, "a")):
            with self.assertRaises(VaultError) as caught:
                vault.decrypt(*args)
            self.assertNotIn("hunter22", str(caught.exception))

    def test_a_file_that_will_not_do(self):
        with self.assertRaises(VaultError):
            PasswordVault.read(self.path)
        PasswordVault.add_key(self.path)
        self.path.chmod(0o644)
        with self.assertRaises(VaultError):
            PasswordVault.read(self.path)
        self.path.chmod(0o600)
        self.path.write_text("1 abc\n")
        with self.assertRaises(VaultError):
            PasswordVault.read(self.path)


if __name__ == "__main__":
    unittest.main()

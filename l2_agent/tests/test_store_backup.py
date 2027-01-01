"""
The copies of the agents' tables and the way back (skipped where there is no MariaDB).

Run from ``l2_agent/``: ``python -m unittest tests.test_store_backup``.
"""

import gzip
import logging
import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from l2_agent.store.backup import LEFT_OUT, Backup, BackupError
from l2_agent.store.database import Database
from l2_agent.store.migrations import Migrations
from l2_agent.store.spool import Spool
from l2_agent.store.tablekinds import OF_CHARACTER
from l2_agent.store.writequeue import WriteQueue
from tests.mariadb_server import TestServer
from tests.store_samples import T, samples

SERVER = TestServer()
NOW = datetime(2027, 1, 6, 4, 30, tzinfo=UTC)


class BackupTest(unittest.TestCase):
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
        self.db = self.fresh()
        self.backup = Backup(self.db, self.root / "copies", lambda: NOW)

    def fresh(self):
        SERVER.fresh()
        db = Database(unix_socket=SERVER.socket, user="root", size=2)
        self.addCleanup(db.close)
        Migrations(db).apply()
        return db

    def fill(self):
        q = WriteQueue(self.db, Spool(self.root / "spool"))
        pieces = samples(self.root / "files")
        pieces["account"]["password"] = ["00ff27" * 9, 1]
        for kind, data in pieces.items():
            q.save(kind, "aden401" if kind in OF_CHARACTER else "Borvik", "Borvik", data)
        q.save("tuning", "aden401", "Borvik", {"x": "a 'quote'\n\\ %s й \u2028 ;"})
        q.append("aden401", "Borvik", [["event", {"at": T, "source": "journal", "kind": "death"}],
                                       ["deal", {"at": T, "side": "sold", "item_id": 57, "count": 1, "price": None, "channel": "npc"}]])
        self.assertTrue(q.flush())
        self.assertEqual(q.counts["refused"], 0)

    def everything(self, db):
        with db.transaction() as t:
            return {x: sorted(map(repr, t.rows(f"SELECT * FROM {x}"))) for x in Backup._tables(t)
                    if x not in (*LEFT_OUT, "schema_version")}

    def test_there_and_back(self):
        self.fill()
        before = self.everything(self.db)
        path, rows = self.backup.make()
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("event", rows)
        self.assertGreater(sum(rows.values()), 40)
        db = self.fresh()
        Backup(db).restore(path)
        self.assertEqual(self.everything(db), before)
        with self.assertRaisesRegex(BackupError, "not empty"):
            Backup(db).restore(path)

    def test_a_damaged_copy_is_not_used(self):
        self.fill()
        path, _ = self.backup.make()
        whole = path.read_bytes()
        path.write_bytes(whole[:-200])
        with self.assertRaises(BackupError):
            self.backup.restore(path)
        with gzip.open(path, "wt") as f:
            f.write("INSERT INTO `agent` (`agent_id`) VALUES (1);\n")
        with self.assertRaisesRegex(BackupError, "no end"):
            self.backup.restore(path)

    def test_other_tables_or_missing_rows_bring_nothing_back(self):
        self.fill()
        path, rows = self.backup.make()
        whole, db = path.read_bytes(), self.fresh()
        text = gzip.decompress(whole).decode()
        path.write_bytes(gzip.compress(text.replace(f'"deal": {rows["deal"]}', '"deal": 99').encode()))
        with self.assertRaisesRegex(BackupError, "not all rows"):
            Backup(db).restore(path)
        self.assertFalse(any(self.everything(db).values()))
        path.write_bytes(whole)
        with db.transaction() as t:
            t.execute("UPDATE schema_version SET checksum = 'another'")
        with self.assertRaisesRegex(BackupError, "other tables"):
            Backup(db).restore(path)
        self.assertFalse(any(self.everything(db).values()))

    def test_which_are_kept(self):
        self.backup.folder.mkdir()
        days = [date(2027, 1, 31) - timedelta(days=n) for n in range(60)]  # a Sunday
        for day in days:
            self.backup.path(day).touch()
        self.backup.tidy()
        kept = sorted(self.backup.files())
        self.assertEqual(kept, [date(2027, 1, d) for d in (4, 11, 18, *range(25, 32))])


if __name__ == "__main__":
    unittest.main()

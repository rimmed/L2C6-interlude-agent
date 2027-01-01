"""
The agents' memory from the files into the tables and back (skipped where there is no MariaDB), and which store a process
uses.

Run from ``l2_agent/``: ``python -m unittest tests.test_store_moving``.
"""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from l2_agent.config import STATE_DIR
from l2_agent.store import AgentStore, FileStore, opened
from l2_agent.store.database import Database
from l2_agent.store.files import FILES
from l2_agent.store.migrations import Migrations
from l2_agent.store.moving import OWN, Mover, players
from l2_agent.store.spool import Spool
from l2_agent.store.vault import PasswordVault
from tests.mariadb_server import TestServer
from tests.store_samples import samples

SERVER = TestServer()
AGENT, ACCOUNT, SECOND = "Borvik", "aden401", "aden401_2"


class OpenedTest(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(opened._clients, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def test_files_unless_told_otherwise(self):
        with mock.patch.dict(os.environ):
            os.environ.pop(opened.ADDRESS, None)
            self.assertEqual(opened.open_store(), FileStore())

    def test_one_connection_for_the_process(self):
        with mock.patch.dict(os.environ, {opened.ADDRESS: "unix:///nowhere"}), \
                mock.patch.object(opened, "StoreClient") as client, mock.patch.object(opened.atexit, "register"):
            first = opened.open_store(agent="Borvik")
            self.assertIs(opened.open_store(mind=STATE_DIR / "mind", social=None), first)
            client.assert_called_once_with("unix:///nowhere", "Borvik")
            self.assertIsInstance(opened.open_store(Path("/tmp/x")), FileStore)  # a test keeps to its folder
            self.assertIsInstance(opened.open_store(market=Path("/tmp/x")), FileStore)


class MovingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        SERVER.start()
        cls.addClassCleanup(SERVER.stop)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / "state"
        self.files = FileStore(self.root)
        SERVER.fresh()
        self.db = Database(unix_socket=SERVER.socket, user="root", size=2)
        self.addCleanup(self.db.close)
        Migrations(self.db).apply()
        self.vault = PasswordVault.add_key(self.tmp / "key")
        # as the play writes them: what is a first character's own goes by the player's name
        self.pieces = samples(self.tmp / "made", AGENT, ACCOUNT, SECOND)
        player = AgentStore(self.files, AGENT)
        of = player.character(ACCOUNT, ACCOUNT)
        for kind, data in self.pieces.items():
            record = getattr(of, "login" if kind == "account" else kind, None) or getattr(player, kind)
            record.save(data)
        self.files.save("status", SECOND, {**self.pieces["status"], "account": SECOND, "name": "Mirena"})
        self.files.save("state", SECOND, self.pieces["state"])
        (self.root / "mind" / ACCOUNT / "status.json").write_text(json.dumps({"agent": AGENT, "account": SECOND}))

    def mover(self, root=None):
        return Mover(root or self.root, self.db, self.vault, Spool(self.tmp / "spool"))

    def test_who_is_whose(self):
        self.files.save("status", "other1", {"account": "other1", "agent": "other1"})
        self.files.save("status", "aden401s", {"account": "aden401s", "pilot": ACCOUNT})
        p, = players(self.root, "aden")
        self.assertEqual((p.name, p.home, p.accounts), (AGENT, ACCOUNT, [ACCOUNT, SECOND, "aden401s"]))

    def test_there_and_back(self):
        self.assertTrue(self.mover().look().good)
        done = self.mover().bring("aden")
        self.assertEqual((done.refused, done.damaged, sum(done.pieces.values())), ([], [], len(FILES) + 2))
        same = self.mover().compare()
        self.assertTrue(same.good, list(same.lines()))
        back = self.tmp / "back"
        self.mover(back).give()
        # what was told of the second one comes from its own files
        names = {str(p.relative_to(self.root)) for p in self.root.rglob("*.json")} - {f"mind/{ACCOUNT}/status.json"}
        self.assertLessEqual(names, {str(p.relative_to(back)) for p in back.rglob("*.json")})
        for kind in ("persona", "account", "roster", "state", "offline"):
            name = AGENT if kind in (*OWN, "persona", "roster") else ACCOUNT
            self.assertEqual(FileStore(back).load(kind, name), self.files.load(kind, name), kind)
        shutil.copytree(self.root / "mind" / ACCOUNT, back / "mind" / ACCOUNT, dirs_exist_ok=True)
        again = self.mover(back).compare()
        self.assertTrue(again.good, list(again.lines()))

    def test_what_lives_in_the_tables_is_not_overwritten(self):
        self.mover().bring()
        self.files.save("tuning", ACCOUNT, {"other": 1})
        self.assertEqual(self.mover().bring().left_out, [AGENT])
        self.assertEqual(list(self.mover().compare().different), ["tuning (character_control)"])
        self.assertEqual(self.mover().bring(again=True).left_out, [])
        self.assertTrue(self.mover().compare().good)

    def test_what_is_gone_from_the_files_goes_from_the_tables(self):
        self.mover().bring()
        self.files.remove("offline", AGENT)
        self.assertEqual(dict(self.mover().compare().different), {"offline (only in the tables)": [ACCOUNT]})
        self.mover().bring(again=True)
        self.assertTrue(self.mover().compare().good)

    def test_what_is_wrong_is_told(self):
        self.files.path("aims", AGENT).write_text("{")
        self.files.save("commissions", AGENT, [{"item_id": 1}])
        for done in (self.mover().look(), self.mover().bring()):
            self.assertEqual(done.damaged, [f"aims of {AGENT}"])
            self.assertEqual([r.split(" (")[0] for r in done.refused], [f"commissions of {ACCOUNT}"])
        self.assertEqual(self.mover().compare().refused, [f"commissions of {ACCOUNT} (KeyError)"])


if __name__ == "__main__":
    unittest.main()

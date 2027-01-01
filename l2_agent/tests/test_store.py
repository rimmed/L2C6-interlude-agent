"""
The store the agents keep their memory in, in files.

Run from ``l2_agent/``: ``python -m unittest tests.test_store``.
"""

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from l2_agent.config import State
from l2_agent.persona import Persona
from l2_agent.store import AgentStore, FileStore, file_record
from l2_agent.store.files import FILES


class FileStoreTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.store = FileStore(self.dir)

    def test_every_kind_has_a_file_of_its_own(self):
        for kind in FILES:
            self.store.save(kind, "a", {"kind": kind})
        self.assertEqual([self.store.load(kind, "a") for kind in FILES], [{"kind": kind} for kind in FILES])

    def test_nothing_kept(self):
        r = self.store.record("prices", "a")
        self.assertEqual((r.load(), r.version(), r.exists()), (None, None, False))
        r.remove()

    def test_written_and_removed(self):
        r = self.store.record("offline", "a")
        r.save({"Ціна": [1, 2]})
        self.assertEqual((r.load(), r.exists()), ({"Ціна": [1, 2]}, True))
        self.assertEqual([p.name for p in (self.dir / "market" / "offline").iterdir()], ["a.json"])  # no half-written one
        r.remove()
        self.assertIsNone(r.load())

    def test_data_that_json_cannot_hold_leave_the_old_ones(self):
        r = self.store.record("aims", "a")
        r.save([1])
        with self.assertRaises(TypeError):
            r.save({"bad": object()})
        self.assertEqual(r.load(), [1])

    def test_damaged_data_are_told_from_none(self):
        (self.dir / "state_a.json").write_text("{")
        with self.assertRaises(ValueError):
            self.store.load("state", "a")

    def test_only_the_owner_reads_a_password(self):
        r = self.store.record("account", "a")
        for _ in range(2):
            r.commit({"password": "x"})
            self.assertEqual(stat.S_IMODE((self.dir / "accounts" / "a.json").stat().st_mode), 0o600)

    def test_a_folder_elsewhere(self):
        store = FileStore(self.dir / "state", market=self.dir / "shop")
        store.save("prices", "a", 1)
        store.save("state", "a", 2)
        self.assertTrue((self.dir / "shop" / "prices" / "a.json").exists())
        self.assertTrue((self.dir / "state" / "state_a.json").exists())

    def test_the_version_tells_of_a_change(self):
        path = self.dir / "x.json"
        a, b = file_record(path), file_record(path)
        a.save(1)
        seen = b.version()
        self.assertEqual(seen, a.version())
        path.write_text("2")
        os.utime(path, ns=(seen + 1, seen + 1))
        self.assertNotEqual(b.version(), seen)


class AgentStoreTest(unittest.TestCase):
    def files(self, character):
        return [character.store.path(r.kind, r.key).as_posix() for r in (character.state, character.clan, character.orders)]

    def test_the_first_character_keeps_the_names_of_the_player(self):
        mine = AgentStore(FileStore(Path("s")), "Borvik")
        self.assertEqual(self.files(mine.character("aden001")),
                         ["s/state_aden001.json", "s/clan/Borvik.json", "s/market/orders/Borvik.json"])
        self.assertEqual(self.files(mine.character("aden001", "aden001")), self.files(mine.character("aden001")))

    def test_the_second_has_its_own(self):
        second = AgentStore(FileStore(Path("s")), "Borvik").character("aden001_2", "aden001")
        self.assertEqual(self.files(second),
                         ["s/state_aden001_2.json", "s/clan/aden001_2.json", "s/market/orders/aden001_2.json"])

    def test_files_of_before_are_read(self):
        """Written with an indent, and with a field nobody knows any more."""
        with tempfile.TemporaryDirectory() as d:
            store = FileStore(Path(d))
            persona = Persona.load(store.record("persona", "a"), "a")
            file = Path(d) / "persona" / "a.json"
            file.write_text(json.dumps({**json.loads(file.read_text()), "gone": 1}, indent=1))
            self.assertEqual(Persona.load(store.record("persona", "a"), "b"), persona)
            (Path(d) / "state_a.json").write_text(json.dumps({"deaths": 3, "gone": 1}, indent=1))
            self.assertEqual(State.load(store.record("state", "a")).deaths, 3)


if __name__ == "__main__":
    unittest.main()

"""The reference pack: what goes in comes out, one file for all, and a heap that is given back."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from l2_agent.heap import HeapKeeper
from l2_client.tools.data import refpack
from l2_client.tools.data.refpack import Column, RefPack, RefPackBuilder

RECORDS = {5: ["Гоблін", 3, None], -2: ["Wolf", None, [1.5, 0.1]], 70000: ["", 0, {"a": True}]}


class RefPackTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)

    def _builder(self) -> RefPackBuilder:
        return RefPackBuilder({"version": "v1"}).table("mobs", RECORDS).table("none", {}) \
            .array("f", np.array([[1.5, np.nan], [3, 4]], np.float32)).array("no", np.empty((0, 3), np.int64))

    def test_file_and_memory_give_the_records(self):
        for pack in (RefPack(self._builder().write(self.dir / "a" / "x.pack")), RefPack(self._builder().to_bytes())):
            mobs = pack.table("mobs")
            self.assertEqual(dict(mobs), RECORDS)
            self.assertEqual((list(mobs), len(mobs), pack.meta), ([-2, 5, 70000], 3, {"version": "v1"}))
            self.assertIs(mobs[5], mobs.get(5))
            for missing in (6, 10**12, None, "5", (1, 2)):
                self.assertIsNone(mobs.get(missing))
                self.assertNotIn(missing, mobs)
            with self.assertRaises(KeyError):
                mobs[6]
            self.assertEqual((dict(pack.table("none")), pack.array("no").shape), ({}, (0, 3)))
            np.testing.assert_array_equal(pack.array("f"), np.array([[1.5, np.nan], [3, 4]], np.float32))
            self.assertFalse(pack.array("f").flags.writeable)

    def test_column_leaves_out_what_is_not_set(self):
        level = Column(RefPack(self._builder().to_bytes()).table("mobs"), 1)
        self.assertEqual((dict(level), len(level), level.get(-2, 7), level.get(9)), ({5: 3, 70000: 0}, 2, 7, None))
        self.assertNotIn(-2, level)
        with self.assertRaises(KeyError):
            level[-2]

    def test_keeps_only_the_last_records(self):
        table = RefPack(RefPackBuilder().table("t", {i: [i] for i in range(50)}).to_bytes()).table("t", lambda r: r[0] + 1)
        with mock.patch.object(refpack, "KEPT", 10):
            self.assertEqual([table[i] for i in range(50)], list(range(1, 51)))
            self.assertLessEqual(len(table._kept), 10)

    def test_other_formats_are_refused(self):
        with mock.patch.object(refpack, "FORMAT", refpack.FORMAT + 1):
            newer = self._builder().to_bytes()
        for bad in (newer, b"", b"something else"):
            with self.assertRaises(ValueError):
                RefPack(bad)

    def test_cached_is_built_once_and_anew_for_a_changed_source(self):
        source = self.dir / "menders.json"
        source.write_text('{"1": {"heals": 5}}')
        builder = "l2_agent.tactics.menders:pack"
        with mock.patch.object(refpack, "PACK_DIR", self.dir / "packs"):
            self.assertEqual(refpack.cached(source, builder).table("menders")[1], {"heals": 5})
            with mock.patch.object(subprocess, "run", side_effect=AssertionError("built again")):
                refpack.cached(source, builder)
            source.write_text('{"1": {"heals": 555}}')
            self.assertEqual(refpack.cached(source, builder).table("menders")[1], {"heals": 555})
        with mock.patch.object(refpack, "PACK_DIR", source / "not_a_folder"), self.assertLogs(refpack.log, "WARNING"):
            self.assertEqual(refpack.cached(source, builder).table("menders")[1], {"heals": 555})


class HeapKeeperTest(unittest.TestCase):
    def _keeper(self, *free: int) -> HeapKeeper:
        keeper = HeapKeeper(look_s=100, enough=10)
        keeper.free, keeper._trim = mock.Mock(side_effect=free), mock.Mock()
        return keeper

    def test_gives_back_what_came_since(self):
        keeper = self._keeper(30, 28, 33, 20, 31, 31)
        self.assertEqual([keeper.keep() for _ in range(4)], [True, False, False, True])

    def test_looks_now_and_then(self):
        keeper = self._keeper(0, 0)
        for now in (1000, 1001, 1099, 1100, 1150):
            keeper.tick(now)
        self.assertEqual(keeper.free.call_count, 2)

    def test_other_c_library(self):
        with mock.patch("ctypes.CDLL", return_value=object()):
            HeapKeeper().tick(0.0)

    @unittest.skipUnless(sys.platform == "linux" and HeapKeeper().free(), "glibc 2.33 or newer")
    def test_the_process_shrinks(self):
        code = """
import re
from l2_agent.heap import HeapKeeper
rss = lambda: int(re.search(r"VmRSS:\\s+(\\d+)", open("/proc/self/status").read())[1]) // 1024
blobs = [bytes(60_000) + bytes([i % 7]) for i in range(1000)]
last, before = blobs[-1], rss()
del blobs
HeapKeeper().tick(0.0)
print(before - rss())
"""
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                             cwd=Path(__file__).resolve().parents[1])
        self.assertGreater(int(out.stdout), 40)


if __name__ == "__main__":
    unittest.main()

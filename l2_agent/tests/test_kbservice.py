"""
The knowledge service on the tiny world of :mod:`tests.test_kb`: the wire format, every method through a Unix socket
and TCP against the same store in the process, and the agent's side while the service is down and back.

Run from ``l2_agent/``: ``python -m unittest tests.test_kbservice``.
"""

import math
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from l2_agent.kbservice import codec
from l2_agent.kbservice.client import KbClient, KbError, KbUnavailable
from l2_agent.kbservice.localref import LocalRef
from l2_agent.kbservice.server import KbServer
from l2_agent.kbservice.store import METHODS, KbStore
from l2_agent.kbservice.tables import KbTables
from l2_agent.knowledge import UNAVAILABLE, Area, Knowledge, Point
from l2_agent.raid.book import boss
from l2_agent.rooms.table import dungeon_at, dungeons, mob
from l2_agent.travel import Hop
from tests.test_kb import world

AREA = Area("test", -10000, 60000, -10000, 60000)

#: one call (or more) of every method of the API: (method, arguments)
CALLS = [
    ("npc_name", {"npc_id": 1}), ("npc_name", {"npc_id": 999}), ("item_name", {"item_id": 12}),
    ("item_price", {"item_id": 11}), ("item_price", {"item_id": 999}),
    ("spawn_points", {"npc_id": 1, "area": None}), ("spawn_points", {"npc_id": 1, "area": Area("a", 0, 2000, 0, 2000)}),
    ("nearest_spawn", {"npc_id": 1, "x": 49000.0, "y": 49000.0, "area": None}),
    ("nearest_spawn", {"npc_id": 999, "x": 0.0, "y": 0.0, "area": None}),
    ("threats", {"a": Point(0, 0, 0), "b": Point(2000, 2000, 0), "level": 10, "margin": 4000.0}),
    ("dangerous", {"x": 1000.0, "y": 1000.0, "level": 5, "radius": 1200.0}),
    ("dangerous", {"x": 50000.0, "y": 50000.0, "level": 5, "radius": 1200.0}),
    ("dangerous_at", {"points": [(1000, 1000), (50000, 50000)], "level": 5, "radius": None}),
    ("harsh_ways", {"ways": [((0, 0, -3000), (2000, 2000, -3000)), ((9e4, 9e4, 0), (9e4, 9e4, 0))], "level": 5}),
    ("fierce_at", {"points": [(1000, 1000, -3000), (50000, 50000, -3000)], "level": 30}),
    ("tough_at", {"points": [(1000, 1000, -3000), (50000, 50000, -3000)], "level": 30}),
    ("packs_at", {"points": [(1000, 1000, -3000), (50000, 50000, -3000)], "level": 30}),
    ("way_to", {"points": [(1000, 1000, -3000)], "level": 30}),
    ("npcs_in", {"area": AREA, "types": None}), ("npcs_in", {"area": AREA, "types": ["Merchant"]}),
    ("hunting_grounds", {"area": AREA, "level": 5, "spread": 2, "below": None, "above": None, "passive_only": False}),
    ("hunting_grounds", {"area": AREA, "level": 29, "spread": 2, "below": None, "above": None, "passive_only": True}),
    ("hunting_places", {"level": 30, "limit": 5}), ("hunting_places", {"level": 60, "limit": 5}),
    ("spawns_of", {"npc_ids": [1, 3]}), ("spot_items", {"x": 1000.0, "y": 1000.0}),
    ("givers", {"item_ids": [12, 11], "level_min": 1, "level_max": 80}), ("givers", {"item_ids": [999]}),
    ("buylists_of", {"npc_id": 4}), ("buylist_rows", {"item_ids": [1463], "npc_ids": [4]}),
    ("buylist_rows", {"item_ids": None, "npc_ids": [5]}),
    ("sellers_of", {"item_id": 1463, "area": None}), ("sellers_of", {"item_id": 1463, "area": Area("far", 9e4, 1e5, 0, 1)}),
    ("cost_prices", {"unsold": []}), ("recipes", {"ids": None, "item_ids": None, "products": None}), ("recipes", {"products": [1463]}),
    ("recipes", {"ids": [20], "item_ids": [1804]}), ("recipes", {"item_ids": [1]}),
    ("quests_starting_in", {"area": AREA, "level": 30}), ("quests_starting_in", {"area": AREA, "level": 10}),
    ("quest", {"quest_id": 7}), ("quest", {"quest_id": 8}),
    ("skill_tree", {"class_id": 54}), ("teleports_of", {"npc_id": 5}), ("gatekeepers", {}),
    ("dungeon_places", {}), ("dungeon_spawns", {"name": "CatacombOfTheBranded"}), ("dungeon_spawns", {"name": "Nowhere"}),
    ("dungeon_kind", {"npc_id": 21139}), ("dungeon_kind", {"npc_id": 1}), ("raid_kind", {"npc_id": 25001}),
    ("raid_boss", {"npc_id": 25001}), ("raid_boss", {"npc_id": 1}), ("raid_bosses", {"least": 20, "most": 29}),
    ("rift", {}), ("rift_rooms", {"tier": 1}), ("rift_rooms", {"tier": 7}), ("rift_loot", {"tier": 2}), ("rift_loot", {"tier": 7}),
    ("gear_exchanges", {}), ("pets", {}), ("pet_levels", {"npc_id": 12077}), ("pet_levels", {"npc_id": 1}),
    ("scroll_sources", {}), ("chests", {}), ("soul_book", {}), ("soul_variants", {"item_id": 72}), ("soul_variants", {"item_id": 1}),
]


def _same(a, b) -> bool:
    """Equal, NaN equal to NaN."""
    if isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b):
        return True
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return type(a) is type(b) and len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and a == b


class CodecTest(unittest.TestCase):
    """An answer decodes to the value the store gave."""

    def test_roundtrip(self):
        value = {"p": Point(1, 2, 3), "a": AREA, "hop": Hop(5, "Gludin", 0, Point(0, 0, 0), None),
                 "t": (1, (2.5, "x")), "s": {3, 4}, "nan": math.nan, "ints": {7: "seven"}, "marker": {"__tuple": 1},
                 "np": [np.int64(3), np.float64(1.5), np.bool_(True)], "arr": np.array([1, 2]), "none": None}
        back = codec.loads(codec.dumps(value))
        self.assertEqual(back["p"], Point(1, 2, 3))
        self.assertEqual(back["a"], AREA)
        self.assertEqual(back["hop"], value["hop"])
        self.assertEqual(back["t"], (1, (2.5, "x")))
        self.assertEqual(back["s"], {3, 4})
        self.assertTrue(math.isnan(back["nan"]))
        self.assertEqual(back["ints"], {7: "seven"})
        self.assertEqual(back["marker"], {"__tuple": 1})
        self.assertEqual(back["np"], [3, 1.5, True])
        self.assertIs(type(back["np"][0]), int)
        self.assertEqual(back["arr"], [1, 2])
        self.assertIsNone(back["none"])

    def test_one_line(self):
        line = codec.dumps({"text": "a\nb", "name": "Ґрунт"})
        self.assertEqual(line.count(b"\n"), 1)
        self.assertEqual(codec.loads(line)["name"], "Ґрунт")


class PlacesTest(unittest.TestCase):
    """The hunting places are found before the first agent asks."""

    def test_every_level_once(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch("l2_agent.kbservice.places.hunting_places") as find:
            store = KbStore(KbTables(folder, prefix="t_"))
            store.find_all_places()
            asked = find.call_count
            for level in (1, 57, 80):
                store.hunting_places(level)
            self.assertEqual((asked, find.call_count), (80, 80))


class ServiceTest(unittest.TestCase):
    """Every method through the socket gives what the store gives in the process."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        world(Path(cls.dir.name))
        cls.store = KbStore(KbTables(cls.dir.name, prefix="t_"))
        cls.sock = Path(cls.dir.name) / "kb.sock"
        cls.server = KbServer(cls.store, unix=cls.sock, tcp=("127.0.0.1", 0))
        cls.server.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        cls.dir.cleanup()

    def test_every_method_listed(self):
        tried = {m for m, _ in CALLS} | {"localref", "trainers", "signs_dungeons", "tool", "quest_html"}  # no such tables in the tiny world
        self.assertEqual(tried, set(METHODS))

    def test_a_merchant_who_stands_nowhere_sells_nothing(self):
        t = self.store.t
        sellers = t.sellers_of(1463)
        self.assertTrue(sellers)
        with mock.patch.object(KbTables, "spawn_points", lambda _t, npc_id, _area=None: [] if npc_id == sellers[0] else [1]):
            self.assertEqual(t.sellers_of(1463), sellers[1:])

    def test_facade_has_every_method(self):
        self.assertEqual({m for m in METHODS if not hasattr(Knowledge, m)}, {"localref", "cost_prices"})  # .ref and .cost_price

    def test_parity_unix_and_tcp(self):
        for addr in (f"unix://{self.sock}", "tcp://%s:%d" % self.server.tcp):
            client = KbClient(addr)
            for method, args in CALLS:
                with self.subTest(addr=addr[:4], method=method, args=args):
                    local = getattr(self.store, method)(**args)
                    remote = client.call(method, **args)
                    self.assertTrue(_same(local, remote), f"{local!r} != {remote!r}")
                    self.assertTrue(_same(local, client.call(method, **args)))  # the cached one
            self.assertGreater(client.hits, 0)
            client.close()

    def test_the_bestiary_is_kept_until_the_reference_changes(self):
        k = Knowledge(client=KbClient(f"unix://{self.sock}"))
        with mock.patch.object(Knowledge, "_shared", k):
            kutus = boss(25001)
            self.assertEqual((kutus.name, kutus.level, kutus.guards[0][0].npc_id in kutus.ids), ("Greyclaw Kutus", 23, True))
            self.assertIsNone(mob(1))
            calls = k.kb.calls
            self.assertIs(boss(25001), kutus)
            self.assertIsNone(mob(1))
            self.assertEqual(k.kb.calls, calls, "nothing is asked twice, not even what there is not")
            k.kb.version = "kb-new"
            self.assertIsNot(boss(25001), kutus)
        k.kb.close()

    def test_no_bestiary_no_harm(self):
        """The service down, or older than the agent."""
        down = Knowledge("unix:///nonexistent/kb.sock")
        old = Knowledge(client=mock.Mock(version="kb-old", call=mock.Mock(side_effect=KbError("unknown method"))))
        for k in (down, old):
            with mock.patch.object(Knowledge, "_shared", k):
                self.assertEqual((boss(25001), mob(21139), dungeons(), dungeon_at(0, 0, 0)), (None, None, {}, None))
        self.assertEqual(old.kb.call.call_count, 3, "an old service is asked once for each")

    def test_facade_through_service_equals_in_process(self):
        remote = Knowledge(client=KbClient(f"unix://{self.sock}"))
        local = Knowledge(store=self.store)
        with mock.patch("l2_agent.kbservice.localref.CACHE_DIR", Path(self.dir.name)):
            for k in (remote, local):
                k.ref  # noqa: B018
        for item_id in (57, 10, 11, 12, 1463, 999):
            self.assertTrue(_same(remote.item(item_id), local.item(item_id)), item_id)
        self.assertEqual(remote.item(1463)["crystal_type"], "D")
        self.assertIsNone(remote.item(57)["crystal_type"])
        self.assertTrue(math.isnan(remote.item(12)["stats"]["pAtk"]) if remote.item(12)["stats"] else True)
        self.assertEqual(remote.npc(2)["is_aggressive"], True)
        self.assertEqual(remote.npc_name(4), "Katerina")
        self.assertEqual(remote.item_price(11), 768)
        self.assertEqual(remote.spawn_points(1), local.spawn_points(1))
        self.assertEqual([g["npc_id"] for g in remote.hunting_grounds(AREA, 5)],
                         [g["npc_id"] for g in local.hunting_grounds(AREA, 5)])
        self.assertEqual(remote.quests_starting_in(AREA, 30), [7])
        gk = remote.gatekeepers()
        self.assertEqual([(n, p) for n, p, _ in gk], [(5, Point(100, 100, -3000))])
        self.assertIsInstance(gk[0][2][0], Hop)

    def test_localref_kept_on_disk(self):
        folder = Path(self.dir.name) / "kept"
        client = KbClient(f"unix://{self.sock}")
        ref = LocalRef.fetch(client, folder)
        again = LocalRef.load(folder)
        whole = LocalRef.of(self.store.localref())
        self.assertEqual((ref.version, again.version), (client.version, client.version))
        self.assertTrue(ref.item_ids())
        for item_id in ref.item_ids():
            self.assertTrue(_same(ref.item(item_id), again.item(item_id)))
            self.assertTrue(_same(ref.item(item_id), whole.item(item_id)))
        self.assertEqual(ref.npc(1), again.npc(1))
        self.assertEqual(ref.gear_names(), whole.gear_names())
        self.assertFalse(client.cache, "the columns are not kept a second time in the client")

    def test_localref_of_the_service_is_not_asked_for(self):
        """The service on this machine has written it."""
        folder = Path(self.dir.name) / "written"
        LocalRef.keep(self.store.localref(), folder)
        client = KbClient(f"unix://{self.sock}")
        with mock.patch.object(client, "call", side_effect=AssertionError("asked")):
            self.assertEqual(LocalRef.fetch(client, folder).npc(1)["name"], "Goblin")

    def test_localref_broken_file_or_disk(self):
        folder = Path(self.dir.name) / "broken"
        client = KbClient(f"unix://{self.sock}")
        LocalRef.fetch(client, folder)
        [file] = folder.glob("*.pack")
        file.write_bytes(b"torn")
        self.assertIsNone(LocalRef.load(folder))
        self.assertEqual(LocalRef.fetch(client, folder).npc(1)["name"], "Goblin")
        self.assertEqual(LocalRef.load(folder).npc(1)["name"], "Goblin", "written anew")
        plain = Path(self.dir.name) / "a_file"
        plain.write_text("")
        self.assertEqual(LocalRef.fetch(client, plain / "sub").npc(1)["name"], "Goblin", "nowhere to write: from memory")

    def test_bad_requests(self):
        client = KbClient(f"unix://{self.sock}")
        with self.assertRaises(KbError):
            client.call("no_such_method")
        with self.assertRaises(KbError):
            client.call("npc_name", wrong=1)
        self.assertEqual(client.call("npc_name", npc_id=1), "Goblin")  # the connection goes on

    def test_tool(self):
        answer = Knowledge(client=KbClient(f"unix://{self.sock}")).tool("item_info", {"name": "Mithril Ore"})
        self.assertIn("Mithril Ore", answer)


class OutageTest(unittest.TestCase):
    """While the service is down every answer is "do not know" at once; it is asked again later; then it answers."""

    def test_down_then_up(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch("l2_agent.kbservice.localref.CACHE_DIR", Path(d)):
            world(Path(d))
            sock = Path(d) / "kb.sock"
            client = KbClient(f"unix://{sock}", timeout=0.5)
            k = Knowledge(client=client)
            started = time.perf_counter()
            self.assertEqual(k.spawn_points(1), [])
            self.assertIsNone(k.nearest_spawn(1, 0, 0))
            self.assertIsNone(k.nearest_spawn(None, 0, 0))  # what a search during the outage came to
            self.assertFalse(k.dangerous(0, 0, 1))
            self.assertEqual(k.gatekeepers(), [])
            self.assertEqual(k.tool("item_info", {"name": "x"}), UNAVAILABLE)
            self.assertIsNone(k.item(57))
            self.assertEqual(k.npc_name(1), "npc 1")
            self.assertLess(time.perf_counter() - started, 0.5)
            self.assertEqual(client.failures, 1)  # tried once, the rest waited for the next try
            self.assertFalse(k.available)
            server = KbServer(KbStore(KbTables(d, prefix="t_")), unix=sock)
            server.start()
            try:
                self.assertEqual(k.spawn_points(1), [])  # not yet: the next try is due later
                client._retry_at = 0.0
                k._ref_at = -1e9
                self.assertEqual(len(k.spawn_points(1)), 2)
                self.assertEqual(k.npc_name(1), "Goblin")
                self.assertTrue(k.available)
            finally:
                server.stop()
            # a cached answer still comes; a new question does not
            self.assertEqual(len(k.spawn_points(1)), 2)
            self.assertEqual(k.spawn_points(3), [])
            self.assertEqual(k.npc_name(1), "Goblin")  # the local reference stays


class ClientTest(unittest.TestCase):
    def test_bad_address(self):
        with self.assertRaises(KbUnavailable):
            KbClient("http://x").call("npc_name", npc_id=1)


if __name__ == "__main__":
    unittest.main()

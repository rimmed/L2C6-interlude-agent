"""The parts that need no database."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_site.atlas import Track
from l2_site.config import load
from l2_site.db import Cache
from l2_site.feed import ServerFeed
from l2_site.names import rank
from l2_site.players import Watch

from .servers import GIRAN, names


class NamesTest(unittest.TestCase):
    def test_places(self):
        n = names()
        self.assertEqual(n.place(*GIRAN), {"name": "Giran", "near": False, "town": "Giran", "peace": True})
        self.assertEqual(n.place(-42000, 122100, -3000)["name"], "Ruins of Agony")
        self.assertEqual(n.place(0, 0, 0), {"name": "Giran", "near": True, "town": "Giran", "peace": False})

    def test_what_is_not_known_has_a_name_all_the_same(self):
        n = names()
        self.assertEqual((n.item(999)["name"], n.skill(999)["name"], n.class_name(None)), ("Предмет 999", "Скіл 999", ""))

    def test_level_share(self):
        n = names()
        self.assertEqual((n.level_share(1, 34), n.level_share(2, 10 ** 9), n.level_share(80, 5)), (50.0, 100.0, None))

    def test_ranks_as_the_server_counts_them(self):
        """``ClanMember.calculatePledgeClass``"""
        for level, leader, unit, leads, want in ((3, True, 0, 0, 0), (4, True, 0, 0, 3), (5, False, 0, 0, 2), (6, True, 0, 0, 5), (6, False, -1, 0, 1),
                                                 (7, False, 1001, 0, 2), (8, True, 0, 0, 8), (8, False, 100, 0, 4)):
            self.assertEqual(rank(level, leader, unit, leads), want, (level, leader, unit, leads))


class FeedTest(unittest.TestCase):
    def test_an_old_picture_is_not_live(self):
        now = [100.0]
        feed = ServerFeed("http://x", clock=lambda: now[0])
        self.assertEqual((feed.state, feed.live), ("away", None))
        feed.take({"time": 1000, "players": [{"objectId": 5}]})
        self.assertEqual((feed.state, set(feed.live)), ("live", {5}))
        now[0] += 60
        self.assertEqual((feed.state, feed.live), ("stale", None))
        self.assertEqual(ServerFeed("").state, "off")

    def test_a_server_that_is_away_is_no_crash(self):
        feed = ServerFeed("http://127.0.0.1:9/")
        self.assertFalse(feed.ask())
        self.assertTrue(feed.error)


class CacheTest(unittest.TestCase):
    def test_it_asks_again_after_its_time(self):
        now, asked = [0.0], []
        cache = Cache(lambda: now[0])
        for at in (0, 4, 6):
            now[0] = at
            cache.get("k", 5, lambda: asked.append(1))
        self.assertEqual(len(asked), 2)


class ConfigTest(unittest.TestCase):
    def test_the_example_is_read_and_a_token_for_all_is_refused(self):
        example = (Path(__file__).parents[1] / "deploy/site.example.toml").read_text()
        with tempfile.TemporaryDirectory() as folder:
            path, token = Path(folder, "site.toml"), Path(folder, "token")
            path.write_text(example)
            config = load(path)
            self.assertEqual((config.agents_server, config.servers[0].probes[1].port, config.data), ("interlude", 7778, path.resolve().parent / "data"))
            token.write_text("t\n")
            path.write_text('[[server]]\nid = "a"\nfeed_token_file = "token"\n')
            token.chmod(0o644)
            self.assertRaises(PermissionError, load, path)
            token.chmod(0o600)
            self.assertEqual(load(path).servers[0].feed_token, "t")


class TrackTest(unittest.TestCase):
    def test_it_keeps_the_last_hour_and_no_more(self):
        track = Track()
        for n in range(Track.SIZE + 50):
            track.add(1000 + n * 10, n * 100, 0)
        points = track.points(0)
        self.assertEqual((len(points), points[0], points[-1]), (Track.SIZE, (1500, 5000, 0), (1000 + (Track.SIZE + 49) * 10, (Track.SIZE + 49) * 100, 0)))
        self.assertEqual(len(track.points(points[-1][0] - 20)), 3)


class WatchTest(unittest.TestCase):
    def setUp(self):
        self.now, self.agent = 1000.0, {"agent": "a", "character": 1, "runs": True, "at": (0, 0, 0), "exp": 5, "step": ["hunt", "x"], "result": "", "seen": 0}
        world = SimpleNamespace(roster=lambda: {"Bor": {**self.agent, "seen": self.now}}, names=names())
        self.watch = Watch(world, lambda: self.now)

    def after(self, minutes, **change):
        for _ in range(minutes):
            self.now += 60
            self.watch.look()
        self.agent.update(change)
        return [r["character"] for r in self.watch.still()]

    def test_who_neither_moves_nor_gains_is_stuck(self):
        self.assertEqual(self.after(25), [])
        self.assertEqual(self.after(10), [1])

    def test_who_gains_moves_or_rests_is_not(self):
        for change in ({"exp": 6}, {"at": (900, 0, 0)}, {"step": ["rest"]}):
            with self.subTest(change=change):
                self.agent.update(exp=5, at=(0, 0, 0), step=["hunt", "x"])
                self.after(40, **change)
                self.assertEqual(self.after(5), [])


if __name__ == "__main__":
    unittest.main()

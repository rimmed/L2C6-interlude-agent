"""
What the page of :mod:`l2_agent.sight` is told: the verdicts of the code that chooses, the files, the server.

Run from ``l2_agent/``: ``python -m unittest tests.test_sight``.
"""

import gzip
import json
import os
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from threading import Thread
from types import SimpleNamespace

import numpy as np

from l2_agent.combat import Fighter
from l2_agent.knowledge import Point
from l2_agent.sight.files import WATCHED_S, sight_file, watch_file
from l2_agent.sight.ground import NOTHING, SIDE, Ground
from l2_agent.sight.server import SightServer, Watched, events_between
from l2_agent.sight.snapshot import snapshot
from l2_agent.sight.verdict import CANDIDATE, REFUSED, TAKEN, Verdicts
from l2_agent.sight.writer import SightWriter
from tests.test_party_play import HEALER, make


def picture(at: float, target: int = 0, note: str = "") -> dict:
    return {"time": at, "me": {"target": target}, "mobs": [{"id": 7, "name": "Orc", "level": 40}],
            "choice": {"by": "pull", "target": target, "why": "nearest"}, "play": {"note": note}}


class VerdictTest(unittest.TestCase):
    """The latest word on each monster, only while somebody watches."""

    def test_nothing_is_kept_unwatched(self):
        v = Verdicts()
        v.refuse(1, "far", "pull", 0.0)
        v.choose("pull", 2, "nearest", 0.0, [(2, 100.0)], "way")
        self.assertEqual((v.of_mob, v.choice), ({}, None))

    def test_a_choice_judges_all_it_weighed(self):
        v = Verdicts()
        v.switch(True)
        v.choose("pull", 2, "nearest", 5.0, [(2, 100.0), (3, 250.0)], "way")
        self.assertEqual((v.of_mob[2].state, v.of_mob[3].state, v.of_mob[3].numbers), (TAKEN, CANDIDATE, {"way": 250.0}))
        v.switch(False)
        self.assertEqual(v.of_mob, {})


class PullTest(unittest.TestCase):
    """The leader's choice in a field, told monster by monster."""

    def chosen(self, watched: bool = True):
        s, p = make(way="lead")
        Verdicts.of(s).switch(watched)
        s.mob(10, 400, 0)
        s.mob(11, 700, 0)
        s.mob(12, 500, 100, z=-5600)
        s.mob(13, 9000, 0)
        s.mob(14, 300, 0)
        s.unnoticed.add(14)
        p._choose_pull(time.time())
        return s, p

    def test_every_monster_has_its_reason(self):
        s, p = self.chosen()
        told = {m: (v.state, v.why) for m, v in Verdicts.of(s).of_mob.items()}
        self.assertEqual(p.pull, 10)
        self.assertEqual(told, {10: (TAKEN, "nearest"), 11: (CANDIDATE, ""), 12: (REFUSED, "floor"), 13: (REFUSED, told[13][1]),
                                14: (REFUSED, "unnoticed")})
        self.assertIn(told[13][1], ("far", "field"))
        self.assertEqual(Verdicts.of(s).of_mob[12].numbers["dz"], -600)

    def test_to_be_watched_changes_nothing(self):
        (_, seen), (_, unseen) = self.chosen(True), self.chosen(False)
        self.assertEqual((seen.pull, seen.refused), (unseen.pull, unseen.refused))


class SnapshotTest(unittest.TestCase):
    """The whole picture of a leader with its healer, ready for JSON."""

    def test_picture(self):
        s, p = make(way="lead")
        Verdicts.of(s).switch(True)
        s.conn = SimpleNamespace(character_name="Gardric")
        s.char.class_id, s.char.level = 5, 45
        s.party.leader_id, s.chat, s.listeners = 1, [], [p.listen]
        s.mob(10, 400, 0)
        s.mob(12, 500, 100, z=-5600, hidden=True)
        for mob in (10, 12):
            vars(s.npcs[mob]).update(npc_id=20001, x=0, y=0, z=0)
        now = time.time()
        p._choose_pull(now)
        s.world.target_id = p.pull
        s.motion = SimpleNamespace(destination=(400, 0, -5000), arrived=lambda now: False)
        nav = SimpleNamespace(going=[Point(-200, 0, -5000), Point(400, 0, -5000)])
        character = SimpleNamespace(session=s, mind=SimpleNamespace(play=p), _step=("lead",),
                                    fighter=SimpleNamespace(nav=nav, rooms=SimpleNamespace(brief=lambda: None)))
        got = json.loads(json.dumps(snapshot(character, now)))
        mobs = {m["id"]: m for m in got["mobs"]}
        self.assertEqual((mobs[10]["state"], mobs[12]["why"], mobs[12]["hidden"]), ("taken", "floor", True))
        self.assertEqual((got["choice"]["target"], got["choice"]["ranked"][0][0], got["going"]), (10, 10, [[400, 0]]))
        self.assertEqual((got["party"][0]["id"], got["party"][0]["x"], got["play"]["way"]), (HEALER, 200, "lead"))
        self.assertIn("reach", got["play"])
        self.assertIsNone(got["pull"], "it is the last choice itself")
        Verdicts.of(s).choose("fight", 10, "leads", now, [(10, 1.5)], "loss")
        got = snapshot(character, now)
        self.assertEqual((got["choice"]["by"], got["pull"]["by"], got["pull"]["why"]), ("fight", "pull", "nearest"))
        s.world.target_id = 11  # another one: the pull does not tell why
        self.assertIsNone(snapshot(character, now)["pull"])
        s.listeners.clear()  # the play is over: what it did last is not shown as going on
        self.assertIsNone(snapshot(character, now)["play"])


class WriterTest(unittest.TestCase):
    """The picture is written while the mark is fresh, and a fault in it never reaches the game."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        self.mark = watch_file(self.root, "acc")
        self.mark.parent.mkdir()
        # a character with no session to speak of: every picture of it fails
        self.character = SimpleNamespace(session=SimpleNamespace(), cfg=SimpleNamespace(state_dir=self.root), account="acc")

    def test_only_with_a_fresh_mark(self):
        w, now = SightWriter(self.character), time.time()
        w.tick(now)
        self.assertFalse(w.verdicts.on)
        self.mark.touch()
        with self.assertLogs("l2_agent.sight.writer", "ERROR") as logs:
            w.tick(now + 1.1)
            w.tick(now + 1.7)
        self.assertTrue(w.verdicts.on)
        self.assertEqual(len(logs.records), 1, "the same fault is told of once")
        os.utime(self.mark, (now - WATCHED_S - 1,) * 2)
        w.tick(now + 3.0)
        self.assertFalse(w.verdicts.on)


class ServerTest(unittest.TestCase):
    """What the browser asks for."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        for name in ("status", "sight"):
            (self.root / name).mkdir()
        (self.root / "status" / "acc.json").write_text(json.dumps({"name": "Gardric", "level": 45}))
        self.sight = SightServer([self.root])
        self.http = self.sight.serve("127.0.0.1", 0)
        Thread(target=self.http.serve_forever, daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.addCleanup(self.sight.close)

    def get(self, path: str):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.http.server_port}{path}", timeout=5) as r:
            return r.status, r.read()

    def test_the_picture_of_a_running_agent(self):
        self.assertEqual([a["name"] for a in json.loads(self.get("/api/agents")[1])], ["Gardric"])
        self.assertEqual(self.get("/api/sight?account=acc")[0], 204)
        sight_file(self.root, "acc").write_text(json.dumps(picture(time.time(), 7)))
        deadline = time.time() + 5
        while (answer := self.get("/api/sight?account=acc"))[0] == 204 and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(json.loads(answer[1])["me"]["target"], 7)
        self.assertTrue(watch_file(self.root, "acc").exists(), "the agent is told that somebody watches")
        self.assertIn(b"<canvas", self.get("/")[1])

    def test_no_file_but_those_of_agents(self):
        for account in ("..%2Fstatus%2Facc", "nobody", ""):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.get(f"/api/sight?account={account}")
            self.assertEqual(caught.exception.code, 404)
            caught.exception.close()

    def test_a_moment_of_the_past(self):
        w, now = Watched(self.root, "acc"), time.time()
        for i, target in enumerate((0, 7, 0)):
            sight_file(self.root, "acc").write_text(json.dumps(picture(now + i, target, "loot" if i == 2 else "")))
            os.utime(sight_file(self.root, "acc"), (now + i,) * 2)
            w.look(now + i)
        self.assertEqual(json.loads(gzip.decompress(w.picture(now + 1.5)))["me"]["target"], 7)
        self.assertEqual([(e["kind"], e.get("why")) for e in w.events], [("target", "nearest"), ("no_target", None), ("note", None)])

    def test_the_page_is_closed_and_opened_again(self):
        w, now = Watched(self.root, "acc"), time.time()
        sight_file(self.root, "acc").write_text(json.dumps(picture(now, 7)))
        w.look(now)
        self.assertIsNotNone(w.picture())
        w.mark.unlink()
        w.look(now + 10.0)
        self.assertFalse(w.mark.exists(), "nobody looks: the agent is not told so")
        w.ask(now + 60.0)
        w.look(now + 60.0)
        self.assertTrue(w.mark.exists())
        self.assertIsNone(w.picture(), "a picture of a minute ago is not the present")
        self.assertIsNotNone(w.picture(now), "but the past is kept")

    def test_events(self):
        self.assertEqual(events_between(picture(1.0, 7), picture(2.0, 7)), [])


class ModelTest(unittest.TestCase):
    """What the model was not shown is told apart from what it was not let choose."""

    def test_attackers_first(self):
        far = {"z": -4000}
        s = SimpleNamespace(char=SimpleNamespace(radar=SimpleNamespace(entries={1: {}, 2: {}, 3: {}, 4: far})),
                            position=(0, 0, 0), world=SimpleNamespace(target_id=1))
        verdicts = Verdicts.of(s)
        verdicts.switch(True)
        decision = SimpleNamespace(action="attacked", mob_object_id=1, pointers=((1,), np.array([0.0])))
        Fighter._tell_choice(SimpleNamespace(session=s, verdicts=verdicts), SimpleNamespace(mob_ids=(1, 2)), decision, 1.0)
        self.assertEqual({m: v.why for m, v in verdicts.of_mob.items()}, {1: "model", 2: "attackers_first", 3: "unseen", 4: "floor"})


class GroundTest(unittest.TestCase):
    """A tile shows the floor nearest to the height asked for."""

    def test_floor_and_shape(self):
        layers = np.ones((2048, 2048), np.uint8)
        height = np.zeros((2048, 2048, 2), np.int16)
        nswe = np.full((2048, 2048, 2), 15, np.uint8)
        layers[3, 5], height[3, 5] = 2, (0, 1000)
        layers[4, 5] = 0
        nswe[6, 7, 0] = 3
        ground = Ground(SimpleNamespace(region=lambda rx, ry: (layers, height, nswe) if (rx, ry) == (20, 18) else None))
        raw = gzip.decompress(ground.tile(0, 0, 4))
        heights = np.frombuffer(raw[:SIDE * SIDE * 2], "<i2").reshape(SIDE, SIDE)
        shut = np.frombuffer(raw[SIDE * SIDE * 2:], np.uint8).reshape(SIDE, SIDE)
        self.assertEqual((heights[5, 3], heights[5, 4], heights[5, 2]), (1000, NOTHING, 0))
        self.assertEqual((shut[7, 6], int(shut.sum())), (1, 1))
        self.assertIsNone(ground.tile(16, 0, 0))


if __name__ == "__main__":
    unittest.main()

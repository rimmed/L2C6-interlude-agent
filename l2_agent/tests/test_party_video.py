"""
The video of a party's log (``l2_NN/tools/party_video``) on made-up logs and floors: where everybody is between two
lines, the lives of the monsters, the areas of the floor, the camera, and a small video when skia and ffmpeg are there.

Run from ``l2_agent/``: ``python -m unittest tests.test_party_video``.
"""

import contextlib
import importlib.util
import io
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from l2_agent.rooms.map import PASSAGE, WALL
from l2_agent.testing.books import books_for_module
from l2_NN.tools.party_video import __main__ as command
from l2_NN.tools.party_video import floor as floors
from l2_NN.tools.party_video.camera import Camera
from l2_NN.tools.party_video.floor import BLOCK, REACH, Area, Floor
from l2_NN.tools.party_video.log import PartyLog, Track

Z = -4976
MOB = "Gigant#7(21194 L42) hp 5/9"


def line(t, event, who="Vexara", at=(1000, 1000), mob="21194#7 L42 d100 hp100 a90", z=Z, flags=""):
    minute, second = divmod(t, 60)
    return (f"2026.12.23 19:{43 + int(minute)}:{second:06.3f} {who} {event} | me L46 hp 6/9 mp 3/9 cp 9/9 @{at[0]},{at[1]},{z} "
            f"h0 wt1.0 {flags} | sel d200.0 los h0 | env items 0; {mob}")


def read(*lines, names=None):
    log = PartyLog(names)
    log.read(lines)
    return log


def ground(x0=-100, y0=-100, side=400):
    """Open ground of so many cells around (0, 0)."""
    labels = np.full((side, side), PASSAGE, np.uint8)
    n = range(-1 + x0 * 16 // BLOCK, 2 + (x0 + side) * 16 // BLOCK)
    return Area("", (x0, y0), labels, frozenset((x, y, Z // floors.STOREY) for x in n for y in n))


def setUpModule():
    books_for_module()


class TrackTest(unittest.TestCase):
    def test_after_an_order_it_leaves_at_once(self):
        track = Track()
        track.add(0, 0, 0, Z, "MOVE", 100)
        track.add(10, 500, 0, Z, "DMG", 100)
        self.assertEqual([track.at(t)[0] for t in (0, 2, 5, 9)], [0, 200, 500, 500])

    def test_without_one_it_arrives_with_the_next_line(self):
        track = Track()
        track.add(0, 0, 0, Z, "DMG", 100)
        track.add(10, 500, 0, Z, "ATTACK", 100)
        self.assertEqual([track.at(t)[0] for t in (0, 5, 7, 10)], [0, 0, 200, 500])

    def test_a_fast_one_runs_all_the_time(self):
        track = Track()
        track.add(0, 0, 0, Z, "MOVE", 100)
        track.add(2, 400, 0, Z, "MOVE", 100)
        self.assertEqual(track.at(1)[0], 200)

    def test_a_teleport_is_no_walk(self):
        for event, x in (("TELEPORT", 300), ("DMG", 9000)):
            track = Track()
            track.add(0, 0, 0, Z, "MOVE")
            track.add(5, x, 0, Z, event)
            self.assertEqual((track.at(4.9)[0], track.at(5)[0]), (0, x), event)

    def test_before_and_after(self):
        track = Track()
        track.add(5, 10, 20, Z)
        self.assertIsNone(track.at(4))
        self.assertEqual(track.at(9), (10, 20, Z))
        self.assertEqual(track.since(0, 4), [])


class LogTest(unittest.TestCase):
    def test_a_monster_stands_where_the_character_saw_it(self):
        log = read(line(1, f"ATTACK {MOB}", mob="21194#7 L42 d100 hp100 a0"))
        x, y, z = log.mobs[0].track.places[0]
        self.assertEqual((round(x), round(y), z), (1000, 900, Z), "0 is north")

    def test_the_error_of_a_far_look_is_no_move(self):
        log = read(line(1, f"ATTACK {MOB}", mob="21194#7 L42 d1000 hp100 a90"),
                   line(2, f"ATTACK {MOB}", mob="21194#7 L42 d1000 hp100 a91"),
                   line(9, f"ATTACK {MOB}", mob="21194#7 L42 d500 hp100 a90"))
        track = log.mobs[0].track
        self.assertEqual(round(track.at(track.times[0] + 1.5)[0]), 2000)
        self.assertEqual(round(track.places[-1][0]), 1500)

    def test_a_monster_born_again_is_another_life(self):
        kill = f"KILL {MOB} drop -"
        log = read(line(1, f"DMG 5 -> {MOB} skill -", mob="21194#7 L42 d100 hp50 a90"), line(2, kill),
                   line(3, "MOVE 1,2,3", mob="21194#7 L42 d100 hp100 a90"),
                   line(90, "MOVE 1,2,3", mob="21194#7 L42 d400 hp100 a90"))
        self.assertEqual(len(log.mobs), 2, "a second after its death it is the corpse")
        first, second = log.mobs
        self.assertEqual((first.died, first.hp_at(first.born)), (log.events[0].t, 0.5))
        self.assertIsNone(second.died)
        self.assertEqual(log.events[0].what, "Gigant")

    def test_the_deeds(self):
        log = read(line(1, f"ATTACK {MOB}"), line(5, f"HIT 33 <- {MOB} skill -", flags="sit"),
                   line(6, f"SKILL Hydro Blast[1235] -> {MOB}", who="Mage"), line(7, f"KILL {MOB} drop -", who="Mage"))
        t = log.start
        self.assertEqual((log.target("Vexara", t + 1), log.target("Vexara", t + 4)), (7, None))
        self.assertEqual(log.target("Mage", t + 5), 7, "the target of a cast, not the number of the skill")
        self.assertEqual((log.strikes(7, t + 3), log.strikes(7, t + 5)), (False, True))
        self.assertEqual((log.kills("Mage", t, t + 6), log.kills("Mage", t, t + 5.5), log.kills("Vexara", t, t + 6)), (1, 0, 0))
        state = log.state("Vexara", t + 5)
        self.assertEqual((round(state.hp, 2), round(state.mp, 2), state.sits), (0.67, 0.33, True))

    def test_death_and_return(self):
        head = "2026.12.23 19:43:"
        log = read(line(1, "MOVE 1,2,3"), f"{head}05.000 Vexara DIED @1000,1000,{Z} killer Grave Overlord[268466814]",
                   f"{head}09.000 Vexara REVIVED @1000,1000,{Z} via Town Respawn",
                   f"{head}09.000 Vexara TELEPORT 1000,1000,{Z} -> 82480,149087,-3350 via Teleport")
        self.assertEqual([log.dead("Vexara", log.start + t) for t in (3, 5, 9)], [False, True, False])
        self.assertEqual(log.events[0].what, "Grave Overlord")
        self.assertEqual(log.tracks["Vexara"].at(log.end)[0], 82480)

    def test_only_the_named_and_in_their_order(self):
        lines = [line(1, "MOVE 1,2,3"), line(2, "MOVE 1,2,3", who="Other"), line(3, "MOVE 1,2,3", who="Tank")]
        self.assertEqual(read(*lines).names, ["Vexara", "Other", "Tank"])
        log = read(*lines, names=["Tank", "Vexara"])
        self.assertEqual((log.names, sorted(log.tracks)), (["Tank", "Vexara"], ["Tank", "Vexara"]))

    def test_a_log_without_places_is_told(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.log"
            path.write_text(line(1, "MOVE 1,2,3") + "\n")
            with self.assertRaisesRegex(ValueError, "Nobody"):
                PartyLog.load(path, ["Nobody"])
            path.write_text("nothing\n")
            with self.assertRaisesRegex(ValueError, "no character"):
                PartyLog.load(path)


class FakeMap:
    """Ground one can walk on everywhere but east of ``wall``."""

    def __init__(self, wall=math.inf):
        self.wall, self.asked = wall, 0

    def height_near(self, x, y, z):
        return int(z)

    def spread(self, start, reach):
        self.asked += 1
        length = np.zeros((2 * reach + 1,) * 2)
        length[np.arange(start.x // 16 - reach, start.x // 16 + reach + 1) * 16 >= self.wall] = -1
        return length, None, None


class FloorTest(unittest.TestCase):
    def test_open_ground_around_the_tracks(self):
        geomap = FakeMap(wall=1600)
        floor = Floor.under(geomap, [(1000 + i, 1000, -3000) for i in range(20)])
        self.assertEqual((len(floor.areas), geomap.asked), (1, 1), "one look for places side by side")
        area = floor.areas[0]
        self.assertIs(floor.area(1000, 1000, -3000), area)
        self.assertEqual(area.labels.shape, (2 * REACH + 1,) * 2)
        x, y = map(int, area.cell(1500, 1000))
        self.assertEqual((area.labels[x, y], area.labels[x + 10, y]), (PASSAGE, WALL))

    def test_a_teleport_leads_to_another_area(self):
        floor = Floor.under(FakeMap(), [(1000, 1000, -3000), (3000, 1000, -3000), (82480, 149087, -3350)])
        self.assertEqual(len(floor.areas), 2)
        self.assertIs(floor.area(1000, 1000, -3000), floor.area(3000, 1000, -3000))
        self.assertIsNot(floor.area(1000, 1000, -3000), floor.area(82480, 149087, -3350))
        self.assertIsNone(floor.area(-50000, 0, -3000))

    def test_a_dungeon_brings_its_rooms(self):
        labels = np.zeros((9, 9), np.uint8)
        labels[1:4, 2:5], labels[5:8, 3] = 7, PASSAGE
        rooms = mock.Mock(origin=(2829, 10561), labels=labels)
        inside, above = (47357, 176952, -4976), (47357, 176952, -3000)
        with mock.patch.object(floors.RoomMap, "at", return_value=rooms):
            floor = Floor.under(FakeMap(), [inside, above])
        self.assertEqual([a.name for a in floor.areas], ["CatacombOfTheBranded", ""])
        self.assertEqual(floor.area(*inside).rooms(), {7: (2.5, 3.5)})
        self.assertIsNot(floor.area(*above), floor.area(*inside), "the ground over it is another place")

    def test_it_can_be_kept(self):
        floor = Floor.under(FakeMap(wall=1600), [(1000, 1000, -3000), (82480, 149087, -3350)])
        with tempfile.TemporaryDirectory() as tmp:
            floor.save(f"{tmp}/a.npz")
            again = Floor.load(f"{tmp}/a.npz")
        for a, b in zip(floor.areas, again.areas, strict=True):
            self.assertEqual((a.name, tuple(a.origin), a.blocks), (b.name, b.origin, b.blocks))
            np.testing.assert_array_equal(a.labels, b.labels)


class CameraTest(unittest.TestCase):
    VIEW = (2000.0, 1500.0)

    def camera(self, log, floor):
        return Camera(log, floor, log.start, log.end, self.VIEW)

    def test_it_stands_in_a_fight_and_follows_a_walk(self):
        floor = Floor([ground()])
        log = read(line(0, "MOVE 1,2,3", at=(0, 0)), line(100, "DMG 1", at=(150, 0)))
        xs = {round(self.camera(log, floor).at(log.start + t)[1], 3) for t in range(100)}
        self.assertEqual(xs, {0.0})
        log = read(line(0, "MOVE 1,2,3", at=(0, 0)), line(100, "DMG 1", at=(1400, 0)))
        camera = self.camera(log, floor)
        self.assertAlmostEqual(camera.at(log.end)[1], 1400 - 0.115 * 2000, places=3)
        steps = np.diff([camera.at(log.start + t / 10)[1] for t in range(1000)])
        self.assertGreaterEqual(steps.min(), -1e-6)
        self.assertLess(steps.max(), 20, "softly")

    def test_it_stays_with_the_most(self):
        floor = Floor([ground(side=1000)])
        log = read(*(line(0, "MOVE 1,2,3", who=w, at=at) for w, at in (("Far", (9000, 0)), ("A", (0, 0)), ("B", (100, 0)))),
                   line(5, "MOVE 1,2,3", who="A", at=(0, 0)))
        self.assertAlmostEqual(self.camera(log, floor).at(log.start)[1], 50)

    def test_it_cuts_over_a_teleport(self):
        a, b = ground(), Area("", (5000, 0), np.full((50, 50), PASSAGE, np.uint8), frozenset({(40, 0, Z // 1024)}))
        log = read(line(0, "MOVE 1,2,3", at=(0, 0)), line(10.5, "MOVE 1,2,3", at=(82000, 100)), line(20, "MOVE 1,2,3", at=(82000, 100)))
        camera = self.camera(log, Floor([a, b]))
        for t in range(0, 200):
            area, x, _ = camera.at(log.start + t / 10)
            self.assertEqual(x, 0 if area is a else 82000)
        self.assertIs(camera.at(log.end)[0], b)


class CommandTest(unittest.TestCase):
    def test_a_time_after_midnight(self):
        log = read(line(0, "MOVE 1,2,3"))
        self.assertEqual(command.moment("19:43", log.start), log.start)
        self.assertEqual(command.moment("19:44:10", log.start) - log.start, 70)
        self.assertEqual(command.moment("00:43", log.start) - log.start, 5 * 3600)

    def test_wrong_wishes_are_told(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.log"
            path.write_text(line(1, "MOVE 1,2,3") + "\n" + line(9, "MOVE 1,2,3") + "\n")
            for args in (["--player", "Nobody"], ["--from", "19:44", "--to", "19:43:30"]):
                with self.assertRaises(SystemExit) as told:
                    command.main([str(path), "--save-floor", f"{tmp}/f.npz", *args])
                self.assertIsInstance(told.exception.code, str)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                command.main([str(path)])


def drawable():
    """Whether skia is there with the libraries it needs."""
    if importlib.util.find_spec("skia") is None:
        return False
    try:
        import skia  # noqa: F401
    except ImportError:
        return False
    return True


@unittest.skipUnless(drawable(), "no skia-python (uv sync --group video)")
class PainterTest(unittest.TestCase):
    def frame(self, log, t, **kw):
        import skia

        from l2_NN.tools.party_video.painter import HEIGHT, WIDTH, Painter
        floor = Floor([ground()])
        camera = Camera(log, floor, log.start, log.end, Painter.view())
        pixels = np.zeros((HEIGHT, WIDTH, 4), np.uint8)
        info = skia.ImageInfo.Make(WIDTH, HEIGHT, skia.kRGBA_8888_ColorType, skia.kPremul_AlphaType)
        surface = skia.Surface.MakeRasterDirect(info, pixels)
        Painter(log, floor, camera, log.start, **kw).draw(surface.getCanvas(), log.start + t)
        return pixels[..., :3].astype(int)

    @staticmethod
    def shown(pixels, color, part=slice(0, 1500)):
        rgb = np.array([color >> 16, color >> 8 & 255, color & 255])
        ys, xs = np.nonzero((abs(pixels[:, part] - rgb) <= 2).all(axis=2))
        return (float(xs.mean()), float(ys.mean()), len(xs)) if len(xs) else None

    def test_everybody_is_where_the_log_says(self):
        from l2_NN.tools.party_video.painter import COLORS, EDGE, MOB
        log = read(line(0, "MOVE 1,2,3", at=(0, 0), mob="21194#7 L42 d400 hp100 a90"),
                   line(60, "MOVE 1,2,3", at=(0, 0), mob="21194#7 L42 d400 hp100 a90"))
        pixels = self.frame(log, 30)
        x, y, _ = self.shown(pixels[527:554], COLORS[0])  # below its name
        self.assertTrue(abs(x - 750) < 2 and abs(y - 13) < 2, (x, y))
        x, y, _ = self.shown(pixels, MOB)
        self.assertTrue(abs(x - 750 - 400 / 16 * 11) < 2 and abs(y - 540) < 2, (x, y))
        self.assertIsNone(self.shown(pixels, EDGE), "no line between the tiles of open ground")

    def test_circles_on_one_spot_do_not_cover_each_other(self):
        from l2_NN.tools.party_video.painter import spread_out
        spots = spread_out([(5.0, 5.0, 14)] * 2 + [(6.0, 5.0, 13)])
        self.assertTrue(all(math.dist(p, q) > 20 for i, p in enumerate(spots) for q in spots[:i]), spots)
        self.assertEqual(spread_out([(0, 0, 14), (100, 0, 14)]), [(0, 0), (100, 0)])

    def test_a_full_party_fits_and_a_bigger_one_is_told(self):
        lines = [line(t, f"KILL {MOB} drop -", who=f"Member{i}", at=(60 * i, 0)) for t in (0, 50) for i in range(9)]
        self.frame(read(*lines), 50)
        with self.assertRaisesRegex(ValueError, "at most 9"):
            self.frame(read(*lines, line(51, "MOVE 1,2,3", who="Tenth")), 50)

    def test_the_parts_hold_every_frame_once(self):
        from l2_NN.tools.party_video.film import parts
        for frames, jobs in ((10, 3), (2, 4), (17586, 4), (1, 1)):
            runs = parts(frames, jobs)
            self.assertEqual([i for a, b in runs for i in range(a, b)], list(range(frames)))
            self.assertTrue(all(b > a for a, b in runs))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "no ffmpeg")
    def test_the_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            log, out = Path(tmp) / "a.log", Path(tmp) / "a.mp4"
            log.write_text("\n".join(line(t, "MOVE 1,2,3", at=(20 * t, 0)) for t in range(11)) + "\n")
            Floor([ground()]).save(f"{tmp}/f.npz")
            subprocess.run([sys.executable, "-m", "l2_NN.tools.party_video", str(log), "--floor", f"{tmp}/f.npz", "--out",
                            str(out), "--fps", "10", "--jobs", "2"], cwd=Path(__file__).parents[1], capture_output=True,
                           check=True)  # as it is run: the processes start anew
            got = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-count_frames", "-show_entries",
                                  "stream=width,height,nb_read_frames", "-of", "csv=p=0", str(out)],
                                 capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(got, "1920,1080,20")


if __name__ == "__main__":
    unittest.main()

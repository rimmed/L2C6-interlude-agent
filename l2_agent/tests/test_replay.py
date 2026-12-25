"""
``geo.replay`` on a made-up log and floor: the monsters' places from distance and bearing, the stops before a target
and what is said of them.

Run from ``l2_agent/``: ``python -m unittest tests.test_replay``.
"""

import tempfile
import unittest
from pathlib import Path

from geo.replay import MapReplay
from l2_agent.knowledge import Point

Z = -4976


class FakeMap:
    """An open floor; ``shut``: cells an attack order does not enter (a wall beside them)."""

    def __init__(self, shut=()):
        self.shut = set(shut)

    def straight(self, a, b, strict=True):
        return True

    def last_free(self, a, b, reach=0.0):
        cells = {(int(a.x + (b.x - a.x) * i / 40) // 16, int(a.y + (b.y - a.y) * i / 40) // 16) for i in range(1, 41)}
        return (a, False) if self.shut & cells else (b, True)

    def height_near(self, x, y, z):
        return Z

    def find_path(self, a, b, danger=()):
        return [Point(a.x, b.y, Z), b]


def line(t, event, at=(1000, 1000), sel="d200.0 los h0", mob="21194#7 L42 d200 hp100 a90", flags="combat"):
    return (f"2026.12.23 19:43:{t:06.3f} Vexara {event} | me L46 hp 9/9 mp 9/9 cp 9/9 @{at[0]},{at[1]},{Z} h0 wt1.0 {flags} | "
            f"sel {sel} | env items 0; {mob}")


ATTACK = "ATTACK Gigant#7(21194 L42) hp 5/9"
DMG = "DMG 5 -> Gigant#7(21194 L42) hp 5/9 skill -"


class ReplayTest(unittest.TestCase):
    def stops(self, *lines, shut=()):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "a.log"
            log.write_text("\n".join(lines) + "\n")
            self.replay = MapReplay(FakeMap(shut)).load(log)
        return self.replay.stalls(["Vexara"])

    def test_a_stop_before_a_wall(self):
        shut = {(63, 62), (64, 62)}
        got = self.stops(line(1, ATTACK), line(4, ATTACK), line(8, "MOVE 1,2,3", at=(1100, 1000)), shut=shut)
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0].seconds, got[0].tx, got[0].ty, got[0].attack, got[0].free), (7.0, 1200, 1000, False, 0.0))
        self.assertTrue(got[0].straight, "an ordinary walk goes there")
        self.assertIn("map", got[0].cause)

    def test_the_place_of_a_monster_from_the_bearing(self):
        self.stops(line(1, ATTACK, mob="21194#7 L42 d100 hp100 a0"))
        self.assertEqual(self.replay.mobs[7][0][1:], (1000, 900), "0 is north")

    def test_blows_and_steps_are_no_stop(self):
        self.assertEqual(self.stops(line(1, ATTACK), line(2, DMG), line(3, ATTACK), line(4, DMG)), [])
        self.assertEqual(self.stops(*(line(t, ATTACK, at=(1000 + 100 * t, 1000)) for t in range(6))), [])
        self.assertEqual(self.stops(line(1, ATTACK, sel="d40.0 los h0"), line(9, ATTACK, sel="d40.0 los h0")), [])

    def test_what_else_held_the_character(self):
        got = self.stops(line(1, "EFFECT buff Ultimate Defense[110] 30s"), line(2, ATTACK), line(9, ATTACK))
        self.assertIn("Ultimate Defense", got[0].cause)
        got = self.stops(line(1, ATTACK, flags="sit"), line(6, ATTACK))
        self.assertEqual(got[0].cause, "was getting up")

    def test_the_page_holds_everything(self):
        stops = self.stops(line(1, ATTACK), line(8, ATTACK))
        self.replay.floor = lambda x0, y0, x1, y1, level: __import__("numpy").zeros((6, 6, 3), "uint8")
        with tempfile.TemporaryDirectory() as tmp:
            text = self.replay.page(Path(tmp) / "a.html", stops=stops).read_text()
        self.assertIn('"tracks":{"Vexara"', text)
        self.assertNotIn("__DATA__", text)


if __name__ == "__main__":
    unittest.main()

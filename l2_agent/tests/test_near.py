"""
A leader keeps to the room of its healer in a dungeon (``mind/near.py``): on the geodata, where it ran off on 2026-12-24.

Run from ``l2_agent/``: ``python -m unittest tests.test_near``.
"""

import re
import time
import unittest
from pathlib import Path

from l2_agent.geomap import GeoMap
from l2_agent.knowledge import DATA_DIR, Point
from l2_agent.localmap import LocalMap
from l2_agent.mind.near import DUNGEONS, dungeon_at
from tests.test_party_play import HEALER
from tests.test_waiting import lead, says

SPAWNS = Path(__file__).parents[2] / "L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data/spawns/Catacombs"
HEALER_AT = (47357, 176952, -4976)


class TableTest(unittest.TestCase):
    def test_the_table_is_the_datapack(self):
        if not SPAWNS.exists():
            self.skipTest("no datapack")
        found = {}
        for path in SPAWNS.glob("*.xml"):
            text = path.read_text(encoding="utf-8")
            sides = [[int(v) for v in re.findall(rf'\b(?:{keys})="(-?\d+)"', text)] for keys in ("x", "y", "minZ|maxZ|z")]
            found[path.stem] = tuple(f(side) for side in sides for f in (min, max))
        self.assertEqual(found, DUNGEONS)

    def test_the_surface_above_is_none(self):
        self.assertEqual(dungeon_at(*HEALER_AT), "CatacombOfTheBranded")
        self.assertIsNone(dungeon_at(47357, 176952, -3000))


@unittest.skipUnless((DATA_DIR / "l2jc6_geodata.parquet").exists(), "no geodata")
class NearTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.geomap = GeoMap()

    def _lead(self, at=HEALER_AT, tank=(47587, 176973)):
        s, play = lead(class_id=33)
        s.position = (*tank, at[2])
        s.players[HEALER] = at[:2]
        s.party.members[HEALER]["pos"] = at
        play.fighter.approach.map = LocalMap(s, self.geomap)
        return s, play

    def test_the_room_and_not_the_next_one(self):
        now = time.time()
        for spot, pulled in (((46600, 176950), True), ((47900, 176950), True),
                             ((49000, 176552), False), ((46550, 175900), False)):
            s, play = self._lead()
            s.mob(11, *spot, z=-4976)
            play.tick(now)
            self.assertEqual(play.pull, 11 if pulled else 0, spot)

    def test_a_word_opens_the_next_room(self):
        now = time.time()
        for text, pulled in (("веди", 0), ("го далі", 11)):
            s, play = self._lead()
            s.mob(11, 49000, 176552, z=-4976)
            says(s, text, now + 1)
            play.tick(now + 1)
            self.assertEqual(play.pull, pulled, text)

    def test_open_ground_has_no_rooms(self):
        s, play = self._lead()
        self.assertTrue(play.near.limited(Point(*HEALER_AT)))
        self.assertFalse(play.near.limited(Point(-14000, 123000, -3100)))  # the fields of Gludio

    def test_quick(self):
        s, play = self._lead()
        play.near.limited(Point(*HEALER_AT))
        t0 = time.perf_counter()
        for i in range(20):
            play.near.limited(Point(HEALER_AT[0] + (i % 2) * 100, *HEALER_AT[1:]))
        self.assertLess((time.perf_counter() - t0) / 20, 0.05)


if __name__ == "__main__":
    unittest.main()

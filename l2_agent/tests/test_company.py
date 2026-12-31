"""The peaceful monsters that live among aggressive ones, on the ways round a nest (``KbTables.threats``)."""

import unittest

import pandas as pd

from l2_agent.kbservice.tables import COMPANY_RANGE, KbTables
from l2_agent.knowledge import Point


class CompanyTest(unittest.TestCase):
    def test_the_ants_beside_a_fierce_one_count_as_threats(self):
        t = KbTables("nowhere")
        t.__dict__["npcs"] = pd.DataFrame({"type": ["Monster", "Monster", "Folk"], "level": [31, 30, 1],
                                           "is_aggressive": [True, False, False], "aggro_range": [300, 0, 0]}, index=[1, 2, 3])
        t.__dict__["spawns"] = pd.DataFrame([(1, 0, 0, 0), (2, 500, 0, 0), (2, 5000, 0, 0), (2, 400, 0, 900), (3, 10, 0, 0)],
                                            columns=["npc_id", "cx", "cy", "cz"])
        a, b = Point(-100, 0, 0), Point(6000, 0, 0)
        self.assertEqual(t.threats(a, b, 26), [(0, 0, 0, 300)])
        self.assertEqual(t.threats(a, b, 26, company=True), [(0, 0, 0, 300), (500, 0, 0, COMPANY_RANGE)])
        self.assertEqual(t.threats(a, b, 36, company=True), [])

    def test_the_monsters_of_a_territory_are_all_over_it(self):
        t = KbTables("nowhere")
        t.__dict__["npcs"] = pd.DataFrame({"type": ["Monster"] * 2, "level": [31, 33], "is_aggressive": [True] * 2,
                                           "aggro_range": [300, 300]}, index=[1, 2])
        land = [{"min_z": 0, "max_z": 0, "nodes": [[0, 0], [2000, 0], [2000, 1000], [0, 1000]]}]
        t.__dict__["spawns"] = pd.DataFrame([(1, 1000, 500, 0, None, land), (2, 1000, 500, 0, None, land), (1, 5000, 0, 0, 5000, [])],
                                            columns=["npc_id", "cx", "cy", "cz", "x", "territories"]).astype({"x": float})
        a, b = Point(0, 0, 0), Point(6000, 0, 0)
        self.assertEqual(len(t.threats(a, b, 26)), 3)
        ground = [(x, y, 0, 300) for x in (250, 750, 1250, 1750) for y in (250, 750)]
        self.assertEqual(t.threats(a, b, 26, spread=True), [*ground, (5000, 0, 0, 300)])  # two kinds there: each spot once
        self.assertEqual(t.threats(a, b, 32, spread=True), ground)


if __name__ == "__main__":
    unittest.main()

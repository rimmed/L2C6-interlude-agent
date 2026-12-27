"""
The small world without a server (:mod:`l2_agent.playsim`): it stands on the decisions of the agent, the same seed gives
the same weeks, and the aims show in what the players do.

    python -m unittest tests.test_playsim
"""

import unittest

from l2_agent.playsim import Simulation
from l2_agent.playsim.report import SimReport, compare


class PlaysimTest(unittest.TestCase):
    """Two hundred players through ten days, without aims and with them."""

    @classmethod
    def setUpClass(cls):
        cls.before = SimReport(Simulation(200, 10, 1, aims=False).run())
        cls.after = SimReport(Simulation(200, 10, 1).run())

    def test_the_same_seed_the_same_weeks(self):
        self.assertEqual(SimReport(Simulation(200, 10, 1).run()).text(), self.after.text())

    def test_parties_and_clans_hold_together(self):
        world = self.after.sim.world
        self.assertFalse(world.parties)
        self.assertTrue(all(p.party is None and not p.online for p in world.players))
        for clan in world.clans:
            self.assertTrue(clan.leader in clan.members and all(m.clan is clan for m in clan.members))

    def test_time_and_money(self):
        for report in (self.before, self.after):
            self.assertAlmostEqual(sum(report.shares(report.players).values()), 1.0, 6)
            self.assertTrue(all(p.adena >= 0 and p.work >= 0 and p.loot >= 0 for p in report.players))

    def test_the_aim_shows(self):
        guessed, blind = self.after.recognized()
        self.assertGreater(guessed, 2 * blind)
        self.assertGreater(guessed, self.before.recognized()[0])
        self.assertGreater(self.after.contentment(), self.before.contentment())
        party = {a: self.after.shares(g)["party"] for a, g in self.after.groups.items()}
        self.assertGreater(party["together"], party["craft"] + 0.2)

    def test_plans_last(self):
        self.assertGreater(self.after.ways_an_evening(), 2.0)

    def test_a_character_set_by_hand(self):
        lone = Simulation(60, 5, 2, traits={"economy": 0.9, "extraversion": 0.2, "social": 0.2}).run()
        warm = Simulation(60, 5, 2, traits={"social": 0.9, "extraversion": 0.9, "teamplay": 0.8}).run()
        self.assertGreater(warm.shares()["party"], lone.shares()["party"] + 0.2)
        self.assertGreater(lone.shares()["market_sell"], warm.shares()["market_sell"])

    def test_without_npc_shots_the_crafters_sell(self):
        def sold(npc: bool) -> float:
            return Simulation(100, 5, 3, npc_shots=npc).run().world.shots_sold
        self.assertGreater(sold(False), sold(True))

    def test_the_text(self):
        self.assertIn("contentment", self.after.text())
        self.assertIn("the aim is told", compare(self.before, self.after))


if __name__ == "__main__":
    unittest.main()

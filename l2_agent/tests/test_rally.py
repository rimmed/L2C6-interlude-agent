"""The meeting at the gatekeeper's exit before a way past many monsters (``l2_agent.mind.rally``)."""

import unittest
from types import SimpleNamespace
from unittest import mock

from l2_agent.mind import rally
from l2_agent.mind.rally import AHEAD, GOES, LATE_WAY, NOBODY, RALLY_S, WITH, Rally

PLACE = {"place": "Fortress", "x": 12000, "y": 0, "z": 0, "way": 7, "exit": [0, 0, 0]}
TOWN, EXIT, CAMP = (-30000, 0, 0), (100, 0, 0), (12000, 0, 0)


class RallyTest(unittest.TestCase):
    def setUp(self):
        self.now, self.spots, self.moves = 1000.0, {1: TOWN, 2: TOWN}, []
        self.attackers = []
        self.session = SimpleNamespace(
            char=SimpleNamespace(level=40), position=TOWN, world=SimpleNamespace(dead=False), idle=self.idle,
            party=SimpleNamespace(members={1: {"name": "Tank"}, 2: {"name": "Heal"}}),
            distance=lambda x, y: ((self.session.position[0] - x) ** 2 + (self.session.position[1] - y) ** 2) ** 0.5)
        self.camps, self.read = {}, []
        density = SimpleNamespace(session=self.session, fierce=lambda ps: [self.camps.get(round(p[0], -3), 0) for p in ps],
                                  packs=lambda ps: [1] * len(ps))
        fighter = SimpleNamespace(attackers=lambda: self.attackers, defend=self.attackers.clear, density=density)
        self.rally = Rally(self.session, SimpleNamespace(reach=self.reach, fighter=fighter, on_foot_to=lambda goal: goal,
                                                         read_out=lambda goal: self.read.append(1) or True,
                                                         in_a_town=lambda x, y: x == TOWN[0]), self.spots.get)
        clock = mock.patch.object(rally.time, "time", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def reach(self, spot, arrive):
        self.session.position = (spot.x, spot.y, spot.z)
        return True

    def idle(self, seconds):
        self.now += seconds
        for at, oid, spot in self.moves:
            if self.now >= 1000.0 + at:
                self.spots[oid] = spot

    def test_only_for_a_way_too_hard_for_one(self):
        self.assertTrue(self.rally.needed(PLACE))
        self.assertTrue(self.rally.needed({**PLACE, "way": 2}), "a lone hunter's measure, not one for the way to a party")
        self.assertFalse(self.rally.needed({**PLACE, "way": 1}))
        self.assertFalse(self.rally.needed({k: v for k, v in PLACE.items() if k != "exit"}), "an older service")
        self.session.position = (9000, 0, 0)
        self.assertFalse(self.rally.needed(PLACE), "past them already")
        self.session.position, self.session.party = TOWN, None
        self.assertFalse(self.rally.needed(PLACE))

    def test_waits_for_everybody(self):
        self.moves = [(20, 1, EXIT), (90, 2, EXIT)]
        self.assertEqual(self.rally.meet(PLACE, "Tank"), WITH)
        self.assertEqual(self.now, 1090.0)
        self.assertEqual(self.rally.meet(PLACE), GOES, "who goes first walks on")

    def test_beside_the_leader(self):
        self.spots.update({1: EXIT})
        self.session.position = (900, 0, 0)
        self.assertTrue(self.rally.beside("tank"))
        self.assertFalse(self.rally.beside("Heal") or self.rally.beside("") or self.rally.beside("Nobody"))
        self.session.position = self.spots[1] = TOWN
        self.assertFalse(self.rally.beside("Tank"), "in a town each goes by itself")

    def test_not_for_ever(self):
        self.moves = [(20, 1, EXIT)]
        self.assertEqual(self.rally.meet(PLACE, "Tank"), WITH)
        self.assertLess(self.now - 1000.0, RALLY_S + 5)

    def test_the_others_are_there_already(self):
        self.spots.update({1: CAMP, 2: CAMP})
        few = {**PLACE, "way": LATE_WAY}
        self.assertEqual(self.rally.meet(few, "Tank"), GOES)
        self.assertLess(self.now, 1030.0)
        self.assertEqual(self.rally.meet(few, "Tank", alone=False), AHEAD)
        self.assertEqual(self.rally.meet({**few, "way": LATE_WAY + 1}, "Tank"), AHEAD)

    def test_alone_in_the_field_it_reads_out_before_a_way_past_a_camp(self):
        """Night of 2027-01-02: 43 of 87 who died on the way to their party had set out on foot from the field."""
        self.session.position = field = (-16000, 0, 0)
        self.assertFalse(self.rally.from_the_field(PLACE), "nothing on the way")
        self.camps = {-8000: 1}
        self.assertFalse(self.rally.from_the_field(PLACE), "one of them it dares")
        self.session.char.class_id = 15
        self.assertTrue(self.rally.from_the_field(PLACE), "a healer does not")
        del self.session.char.class_id
        self.camps = {-8000: 2}
        self.assertTrue(self.rally.from_the_field(PLACE))
        self.spots[1] = (-15500, 0, 0)
        self.assertFalse(self.rally.from_the_field(PLACE), "not alone")
        self.spots[1] = None
        self.assertTrue(self.rally.from_the_field(PLACE))
        self.rally.traveller.on_foot_to = lambda goal: rally.Point(-15000, 0, 0)
        self.assertFalse(self.rally.from_the_field(PLACE), "the gatekeeper is nearer than the camp")
        self.rally.traveller.on_foot_to, self.camps = (lambda goal: goal), {n: 5 for n in range(-40000, 40000, 1000)}
        for at, why in ((TOWN, "in a town"), ((9000, 0, 0), "there already")):
            self.session.position = at
            self.assertFalse(self.rally.from_the_field(PLACE), why)
        self.session.position, self.session.party = field, None
        self.assertFalse(self.rally.from_the_field(PLACE))

    def test_nobody_walks_on_alone_after_a_vain_wait(self):
        """2026-12-31: a leader at the exit, its party in another town with another order: it walked on and died."""
        for leader in ("", "Tank"):
            self.now = 1000.0
            self.assertEqual(self.rally.meet({**PLACE, "way": 2}, leader), NOBODY)
            self.assertGreater(self.now, 1000.0 + RALLY_S - 5)

    def test_a_healer_waits_to_be_fetched(self):
        """Night of 2027-01-01: it ran after the others past two Crokians, as a fighter may, and died of the first."""
        self.session.char.class_id = 15
        self.spots.update({1: CAMP, 2: CAMP})
        one = {**PLACE, "way": 1}
        self.assertTrue(self.rally.needed(one))
        self.assertEqual(self.rally.meet(one, "Tank"), AHEAD)
        self.assertFalse(self.rally.needed({**PLACE, "way": 0}))
        self.session.char.level = 25
        self.assertFalse(self.rally.needed(one), "it hunts alone still")

    def test_from_level_61_on_nobody_passes_a_single_one_alone(self):
        self.session.char.level = 70
        self.assertTrue(self.rally.needed({**PLACE, "way": 1}))
        self.assertFalse(self.rally.needed({**PLACE, "way": 0}))

    def test_nobody_passes_packs_alone(self):
        packs = {**PLACE, "way": 0, "way_pack": 4}
        self.assertTrue(self.rally.needed(packs))
        self.assertFalse(self.rally.needed({**packs, "way_pack": 2}))
        self.spots.update({1: CAMP, 2: CAMP})
        self.assertEqual(self.rally.meet(packs, "Tank"), AHEAD)

    def test_a_moment_late_it_runs_after_them(self):
        """2026-12-27: two seconds after the others; it waited until they were out of reach and died on the way."""
        ahead = (3000, 0, 0)
        self.spots.update({1: EXIT, 2: TOWN})
        self.moves = [(3, 1, ahead)]
        self.assertEqual(self.rally.meet({**PLACE, "way_pack": 4}, "Tank"), WITH)
        self.assertLess(self.now, 1006.0)

    def test_after_the_leader_though_others_stand_here(self):
        """2026-12-28: four of eight stood at the exit, each of them waiting for the rest."""
        self.spots.update({1: EXIT, 2: EXIT, 3: TOWN})
        self.session.party.members[3] = {"name": "Late"}
        self.moves = [(3, 1, (3000, 0, 0))]
        self.assertEqual(self.rally.meet({**PLACE, "way_pack": 4}, "Tank"), WITH)
        self.assertLess(self.now, 1006.0)

    def test_the_leader_left_a_second_before(self):
        self.spots.update({1: (8000, 0, 0), 2: TOWN})
        far = {**PLACE, "x": 30000, "way_pack": 4}
        self.assertEqual(self.rally.meet(far, "Tank"), WITH)
        self.assertLess(self.now, 1005.0)

    def test_the_leader_back_in_town_is_waited_for(self):
        self.spots.update({1: EXIT, 2: TOWN})
        self.moves = [(3, 1, TOWN), (40, 1, EXIT), (40, 2, EXIT)]
        self.assertEqual(self.rally.meet(PLACE, "Tank"), WITH)
        self.assertGreaterEqual(self.now, 1040.0)

    def test_fights_back_while_it_waits(self):
        self.attackers.append(1)
        self.moves = [(5, 1, EXIT), (5, 2, EXIT)]
        self.assertEqual(self.rally.meet(PLACE, "Tank"), WITH)
        self.assertEqual(self.attackers, [])


if __name__ == "__main__":
    unittest.main()

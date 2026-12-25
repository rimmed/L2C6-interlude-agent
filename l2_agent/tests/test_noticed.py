"""
A player does not turn to a monster its client has not drawn yet (2026-12-25: the agents ran to it at once).

Run from l2_agent/:  .venv/bin/python -m unittest tests.test_noticed
"""

import random
import unittest
from types import SimpleNamespace

from l2_agent.persona import Persona
from l2_agent.session import REMEMBERED_S, Npc, Session

MOB = 500


class Still(Session):
    motion, position = None, (0, 0, 0)


class NoticedTest(unittest.TestCase):
    def setUp(self):
        s = self.s = Still.__new__(Still)
        s.npcs, s._noticed, s._unseen, s._hits_us, s.sighted = {}, {}, {}, set(), {}
        self.asked = []
        s.notices_in = lambda behind, fights: self.asked.append((behind, fights)) or (0.5 if fights else 2.0)

    def appears(self, now, x=100):
        self.s._comes_into_sight(MOB, x, 0, now)
        self.s.npcs[MOB] = Npc(MOB, 1, x, 0, 0, True, False, now)

    def vanishes(self, now):
        self.s._goes_out_of_sight(self.s.npcs.pop(MOB), now)

    def test_after_a_moment(self):
        self.appears(10.0)
        self.assertFalse(self.s.noticed(MOB, 11.0))
        self.appears(11.0)  # the server tells of it again
        self.assertTrue(self.s.noticed(MOB, 12.0))
        self.assertTrue(self.s.noticed(7, 0.0), "one nobody told of is no secret")

    def test_sooner_when_it_hits_one_of_us_but_not_at_once(self):
        self.appears(10.0)
        self.assertFalse(self.s.noticed(MOB, 10.2, fights=True))
        self.assertFalse(self.s.noticed(MOB, 10.6, fights=True), "counted from the first blow")
        self.assertTrue(self.s.noticed(MOB, 10.7, fights=True))

    def test_round_the_corner_and_back(self):
        self.appears(10.0)
        self.vanishes(11.0)
        self.appears(11.5)
        self.assertTrue(self.s.noticed(MOB, 12.0))
        self.vanishes(13.0)
        self.appears(13.0 + REMEMBERED_S + 1)
        self.assertFalse(self.s.noticed(MOB, 13.0 + REMEMBERED_S + 2), "long gone: seen anew")

    def test_born_again_under_the_same_id(self):
        self.appears(10.0)
        self.s.npcs[MOB].dead = True
        self.vanishes(20.0)
        self.appears(22.0)
        self.assertFalse(self.s.noticed(MOB, 23.0))

    def test_behind_the_back(self):
        self.s.motion = SimpleNamespace(origin=(-500, 0, 0), destination=(0, 0, 0))
        self.appears(10.0, x=-300)
        self.vanishes(11.0)
        self.appears(100.0, x=300)
        self.assertEqual(self.asked, [(True, False), (False, False)])

    def test_how_long_a_player_takes(self):
        rng, p = random.Random(1), Persona.draw("Arti")
        calm, busy, hit = ([p.notices_in(rng, *how) for _ in range(500)] for how in ((), (True,), (False, True)))
        self.assertTrue(all(0.9 <= t <= 5.0 for t in calm + busy))
        self.assertTrue(all(0.25 <= t <= 1.5 for t in hit))
        self.assertTrue(1.0 < sum(calm) / 500 < 2.5)
        self.assertGreater(sum(busy), 1.2 * sum(calm))

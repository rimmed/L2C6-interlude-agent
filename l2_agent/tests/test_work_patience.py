"""Tests of what a crafter breaks its work off for, and that its word to a waiting buyer is no word about the price."""

from __future__ import annotations

import unittest

from l2_agent.character import ALMOST_DONE
from l2_agent.craft.patience import NEAR_WAITS_S, WAITS_S, WorkPatience
from l2_agent.market.deal import OFF
from l2_agent.mind.directives import Directive
from l2_agent.society.haggle import numbers


class PatienceTest(unittest.TestCase):
    def setUp(self):
        self.now, self.told = 1000.0, []
        self.patience = WorkPatience(self.told.append, lambda: self.now)

    def directive(self, kind, **args):
        return Directive("d1", kind, args, created=self.now)

    def test_a_deal_waits_for_the_batch_but_not_for_ever(self):
        deal = self.directive("deal", player="Ann", town="Dion")
        self.assertFalse(self.patience.breaks([deal]))
        self.now += WAITS_S - 1
        self.assertFalse(self.patience.breaks([deal]))
        self.assertEqual(self.told, ["Ann"])  # told once
        self.now += 1
        self.assertTrue(self.patience.breaks([deal]))

    def test_who_stands_beside_it_waits_less(self):
        deal = self.directive("deal", player="Ann")
        self.now += NEAR_WAITS_S
        self.assertTrue(self.patience.breaks([deal]))

    def test_an_invitation_does_not_wait(self):
        self.assertTrue(self.patience.breaks([self.directive("deal", player="Ann", town="Dion"), self.directive("accept_party")]))
        self.assertFalse(self.patience.breaks([self.directive("town")]))

    def test_the_clan_waits_as_long(self):
        self.assertFalse(self.patience.breaks([], "errand"))
        self.now += WAITS_S
        self.assertTrue(self.patience.breaks([], "errand"))
        self.assertFalse(self.patience.breaks([], ""))
        self.assertFalse(self.patience.breaks([], "errand"))  # another call, from now on

    def test_the_word_to_the_buyer(self):
        for line in ALMOST_DONE:
            self.assertIsNone(OFF.search(line), line)
            self.assertEqual(numbers(line)[:2], (None, None), line)


if __name__ == "__main__":
    unittest.main()

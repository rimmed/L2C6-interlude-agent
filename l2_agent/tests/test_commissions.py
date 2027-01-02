"""What others asked for: the best price of each thing, also in the moment an order ends."""

import itertools
import unittest

from l2_agent.market.commissions import KEPT_S, Commissions


class PricesTest(unittest.TestCase):
    def test_the_best_price_of_each_thing(self):
        c = Commissions(clock=lambda: 100.0)
        c.heard(5, "a", 10, "Dion")
        c.heard(5, "b", 30, "Dion")
        c.heard(6, "a", 7, "Dion")
        self.assertEqual(c.prices(), {5: 30, 6: 7})

    def test_an_order_that_ends_while_it_is_read(self):
        """2027-01-02: open at the first look, over at the second: the agent crashed."""
        c = Commissions(clock=lambda: 0.0)
        c.heard(5, "a", 10, "Dion")
        c.clock = itertools.chain([KEPT_S - 1], itertools.repeat(KEPT_S + 1)).__next__
        self.assertEqual(c.prices(), {5: 10})
        self.assertEqual(c.prices(), {})


if __name__ == "__main__":
    unittest.main()

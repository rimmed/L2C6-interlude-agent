"""Where a player looks for the shots no merchant has."""

import unittest

from l2_agent.market.places import MARKETS
from l2_agent.market.where_sold import EMPTY_S, SOLD_S, TRUST_LEAST_S, TRUST_S, WhereSold

SHOT, NOW = 1463, 1e6


class WhereSoldTest(unittest.TestCase):
    def setUp(self):
        self.where = WhereSold()
        self.gludin = MARKETS["Gludin"].x + 100, MARKETS["Gludin"].y

    def pick(self, now=NOW):
        return self.where.pick(SHOT, *self.gludin, now)

    def test_without_news_only_the_town_it_stands_in(self):
        self.assertEqual(self.pick(), "Gludin")
        self.where.in_vain(SHOT, "Gludin", NOW)
        self.assertEqual(self.pick(NOW + 60), "", "not to the next market on the off chance")
        self.assertEqual(self.pick(NOW + EMPTY_S + 1), "Gludin")
        self.assertEqual(self.where.pick(SHOT, MARKETS["Rune"].x + 15000, MARKETS["Rune"].y, NOW), "")

    def test_a_far_town_only_when_near_or_known(self):
        self.assertEqual(self.where.pick(SHOT, 148000, 28000, NOW), "Aden")
        self.where.seen(SHOT, "Rune", NOW)
        self.assertEqual(self.pick(), "Rune")

    def test_where_somebody_sells_them(self):
        self.where.seen(SHOT, "Dion", NOW - 100)
        self.assertEqual(self.pick(), "Dion")
        self.where.seen(SHOT, "Gludio", NOW - 300)
        self.assertEqual(self.pick(), "Gludio")  # nearer
        self.where.in_vain(SHOT, "Gludio", NOW)
        self.assertEqual(self.pick(NOW + 1), "Dion")
        self.where.seen(SHOT, "Gludio", NOW + 2)
        self.assertEqual(self.pick(NOW + 3), "Gludio")
        self.assertEqual(self.where.known(SHOT, NOW + SOLD_S + 10), [])
        self.assertEqual(self.where.known(2510, NOW), [])

    def test_news_of_what_sells_at_once_is_soon_old(self):
        """2026-12-31: the shots of a store were gone in a minute, and agents came for them for half an hour."""
        now = NOW
        for _ in range(4):
            self.where.seen(SHOT, "Dion", now)
            self.where.in_vain(SHOT, "Dion", now + 100)
            now += 200
        self.assertEqual(self.where.trust(SHOT), TRUST_LEAST_S)
        self.where.seen(SHOT, "Dion", now)
        self.assertEqual(self.where.known(SHOT, now + 60), ["Dion"])
        self.assertEqual(self.where.known(SHOT, now + TRUST_LEAST_S + 1), [])
        self.assertEqual(self.where.trust(2510), TRUST_S, "of another thing it knows nothing yet")
        self.where.in_vain(2510, "Gludin", now)
        self.assertEqual(self.where.trust(2510), TRUST_S, "a look without any news teaches nothing")
        for _ in range(9):
            self.where.found(SHOT)
        self.assertEqual(self.where.trust(SHOT), SOLD_S)

    def test_who_sells_them(self):
        self.where.seen(SHOT, "Dion", NOW, "Gnom")
        self.assertEqual(self.where.sellers(SHOT, NOW + 60), {"Gnom"})
        self.assertEqual(self.where.sellers(2510, NOW + 60), set())
        self.assertEqual(self.where.sellers(SHOT, NOW + SOLD_S + 1), set())

    def test_no_town_named(self):
        self.where.seen(SHOT, "", NOW)
        self.assertEqual(self.where.known(SHOT, NOW), [])


if __name__ == "__main__":
    unittest.main()

"""The value's newer rules (market/prices.py): the latest prices when they agree, the ceiling of asks, the shelf clock."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from l2_agent.market import prices as P
from l2_agent.market.prices import PriceBook
from l2_agent.store import file_record

H = 3600.0
COAL, GLOVES = 1870, 2486


class Items:
    """The reference prices."""

    def item_price(self, item_id):
        return {COAL: 200, GLOVES: 804000}.get(item_id, 100)


def book(**kw):
    return PriceBook(Items(), memory=1.0, **kw)


class Consensus(unittest.TestCase):
    def test_two_fresh_prices_that_agree_win_over_the_old_memory(self):
        b, now = book(), 1_000_000.0
        b.see(COAL, 300, "deal", now=now)
        b.see(COAL, 310, "deal", now=now + 600)
        self.assertGreater(b.value(COAL, now + 700), 0.9 * 305)
        alone = book()
        alone.see(COAL, 300, "deal", now=now)  # one price: trusted by the confidence only
        self.assertLess(alone.value(COAL, now + 700), b.value(COAL, now + 700))

    def test_prices_that_disagree_are_no_consensus(self):
        b, now = book(), 1_000_000.0
        b.see(COAL, 150, "deal", now=now)
        b.see(COAL, 300, "deal", now=now + 60)
        self.assertIsNone(b.consensus(COAL, now + 100))

    def test_old_prices_are_out_of_the_consensus(self):
        b, now = book(), 1_000_000.0
        b.see(COAL, 300, "deal", now=now)
        b.see(COAL, 300, "deal", now=now + 1)
        self.assertIsNone(b.consensus(COAL, now + 25 * H))


class AskCeiling(unittest.TestCase):
    def spiral(self, cycles=40):
        """Three traders that see only one another's asks, no deals: what the first asks in the end."""
        books = [PriceBook(Items(), economy=0.9, honesty=h, memory=0.8, seed=f"t{h}") for h in (0.85, 0.12, 0.5)]
        now = 1_000_000.0
        for c in range(cycles):
            now += 0.25 * H
            asks = [b.ask(COAL, now) for b in books]
            for i, b in enumerate(books):
                for j, a in enumerate(asks):
                    if i != j:
                        b.see(COAL, a, "ask", f"t{j}", now=now)
        return books[0].ask(COAL, now), books[0].value(COAL, now)

    def test_asks_of_one_another_do_not_spiral(self):
        ask, value = self.spiral()
        self.assertLessEqual(value, 200 * 1.1 + 1e-6)
        self.assertLess(ask, 200 * 1.1 * 1.25)

    def test_without_the_ceiling_they_would(self):
        with mock.patch.object(P, "ASK_CEILING", 100.0):
            ask, value = self.spiral()
        self.assertGreater(value, 200 * 1.3)

    def test_a_deal_lifts_the_ceiling(self):
        b, now = book(), 1_000_000.0
        b.see(COAL, 400, "deal", now=now)
        self.assertAlmostEqual(b.ceiling(COAL, now), 440)


class Gear(unittest.TestCase):
    """2026-12-26: gear was offered at 0.96 of the reference price to buyers who pay 0.7 of it, all night long."""

    def book(self, **kw):
        return book(gear=lambda i: i == GLOVES, **kw)

    def test_unsold_gear_gets_cheaper_each_hour(self):
        b, now = self.book(), 1_000_000.0
        first = b.ask(GLOVES, now)
        self.assertFalse(b.on_shelf(GLOVES, 0.9, sold=False))
        self.assertTrue(b.on_shelf(GLOVES, 0.2, sold=False))
        self.assertAlmostEqual(b.ask(GLOVES, now) / first, 0.9, places=3)  # also with no price of it seen
        self.assertTrue(b.on_shelf(GLOVES, 2.5, sold=False))  # an offline store: two clocks at once
        self.assertEqual(b.shelf[GLOVES]["marks"], 3)
        b.on_shelf(GLOVES, 0.1, sold=True)
        self.assertEqual(b.ask(GLOVES, now), first)

    def test_never_under_the_merchant(self):
        b = self.book()
        b.on_shelf(GLOVES, 100.0, sold=False)
        self.assertEqual(b.shelf[GLOVES]["marks"], P.GEAR_MARKDOWN_MOST)
        self.assertGreater(b.ask(GLOVES), b.npc_buys(GLOVES))

    def test_a_trader_waits_longer(self):
        self.assertGreater(self.book(economy=0.9).shelf_hours(GLOVES), self.book(economy=0.1).shelf_hours(GLOVES))

    def test_materials_keep_their_day(self):
        self.assertEqual(self.book().shelf_hours(COAL), P.SHELF_MIN_H)

    def test_what_players_want_to_pay(self):
        b, now = self.book(), 1_000_000.0
        first, target = b.ask(GLOVES, now), 500_000 * P.WANTED_OVER
        b.see(GLOVES, 450_000, P.WANTED, "Anna", now=now)
        b.see(GLOVES, 500_000, P.WANTED, "Anna", now=now + 1)
        one = b.ask(GLOVES, now + 2)
        self.assertAlmostEqual(one, (first + target) / 2, delta=2)
        b.see(GLOVES, 420_000, P.WANTED, "Bob", now=now + 1000)
        self.assertAlmostEqual(b.ask(GLOVES, now + 1001), first + (target - first) * 2 / 3, delta=2)
        self.assertIsNone(b.best_bid(GLOVES, now + 1001))  # a line is no buy store to sell to

    def test_an_offer_under_the_merchant_is_nobodys_price(self):
        b, now = self.book(), 1_000_000.0
        first = b.ask(GLOVES, now)
        b.see(GLOVES, 100_000, P.WANTED, "Anna", now=now)
        self.assertEqual(b.ask(GLOVES, now + 1), first)


class Shelf(unittest.TestCase):
    def test_a_material_unsold_a_day_is_marked_down(self):
        b, now = book(), 1_000_000.0
        b.see(COAL, 200, "deal", now=now)
        before = b.value(COAL, now)
        self.assertFalse(b.on_shelf(COAL, 23.0, sold=False))
        self.assertTrue(b.on_shelf(COAL, 1.5, sold=False))
        self.assertAlmostEqual(b.value(COAL, now), before * 0.95)
        self.assertEqual(b.shelf[COAL]["hours"], 0.0)  # the clock starts again

    def test_markdowns_stop_and_a_sale_takes_them_back(self):
        b, now = book(), 1_000_000.0
        b.see(COAL, 200, "deal", now=now)
        before = b.value(COAL, now)
        for _ in range(10):
            b.on_shelf(COAL, 24.0, sold=False)
        self.assertEqual(b.shelf[COAL]["marks"], P.MARKDOWN_MOST)
        self.assertAlmostEqual(b.value(COAL, now), before * 0.95 ** P.MARKDOWN_MOST)
        b.on_shelf(COAL, 1.0, sold=True)
        self.assertNotIn(COAL, b.shelf)
        self.assertAlmostEqual(b.value(COAL, now), before)

    def test_selling_now_and_then_never_marks_down(self):
        b, now = book(), 1_000_000.0
        b.see(COAL, 200, "deal", now=now)
        before = b.value(COAL, now)
        for _ in range(30):
            b.on_shelf(COAL, 20.0, sold=False)
            b.on_shelf(COAL, 4.0, sold=True)
        self.assertAlmostEqual(b.value(COAL, now), before)

    def test_the_wait_follows_the_deals(self):
        b, now = book(), 1_000_000.0
        self.assertEqual(b.shelf_hours(COAL), P.SHELF_MIN_H)  # no deals, cheap: a day
        self.assertEqual(b.shelf_hours(GLOVES), P.SHELF_RARE_H)  # no deals, dear: a week
        for k in range(3):
            b.see(COAL, 200, "deal", now=now + k * 20 * H)
        self.assertAlmostEqual(b.shelf_hours(COAL), 3 * 20.0)  # a deal every 20 h: 60 h
        for k in range(3):
            b.see(GLOVES, 800000, "deal", now=now + k * 100 * H)
        self.assertEqual(b.shelf_hours(GLOVES), P.SHELF_RARE_H)  # not over a week
        quick = book()
        for k in range(5):
            quick.see(COAL, 200, "deal", now=now + k * 600)
        self.assertEqual(quick.shelf_hours(COAL), P.SHELF_MIN_H)  # not under a day

    def test_rare_by_grade(self):
        b = book(rare=lambda i: i == COAL)
        self.assertEqual(b.shelf_hours(COAL), P.SHELF_RARE_H)

    def test_kept_between_runs(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "a.json"
            b = PriceBook(Items(), memory=1.0, record=file_record(path))
            b.see(COAL, 200, "deal")
            b.on_shelf(COAL, 30.0, sold=False)
            b.on_shelf(COAL, 5.0, sold=False)
            b.save()
            again = PriceBook(Items(), memory=1.0, record=file_record(path))
            self.assertEqual(again.shelf[COAL], {"hours": 5.0, "marks": 1})
            self.assertIn(COAL, again.seen)


if __name__ == "__main__":
    unittest.main()

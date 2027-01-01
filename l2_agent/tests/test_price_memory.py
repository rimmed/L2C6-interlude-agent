"""
The price memory of one agent: forgotten with time (faster by a poor memory), a contradicting price replaces the old
one, an unsold price is wrong, the capacity, the merchant's price a little off for a poor memory.

Run from ``l2_agent/``: ``python -m unittest tests.test_price_memory``.
"""

import tempfile
import time
import unittest
from pathlib import Path

from l2_agent.market.prices import PriceBook
from l2_agent.store import file_record
from tests.test_market import Items

H = 3600.0


class PriceMemoryTest(unittest.TestCase):
    """Forgetting, replacing, the capacity."""

    def setUp(self):
        self.k = Items()

    def test_a_poor_memory_forgets_sooner(self):
        now = time.time()
        good, poor = PriceBook(self.k, memory=0.9), PriceBook(self.k, memory=0.1)
        for book in (good, poor):
            book.see(1870, 400, "ask", "X", now=now)
        later = now + 5 * 24 * H
        self.assertIsNone(poor.market(1870, now=later))
        self.assertEqual(good.market(1870, now=later), 400 * 0.88)  # an ask counts a little under
        poor.forget(later)
        self.assertNotIn(1870, poor.seen)  # gone, not only weightless

    def test_own_deals_and_repeats_last_longer(self):
        book = PriceBook(self.k, memory=0.5)
        self.assertGreater(book.half_life(1870, "deal"), book.half_life(1870, "ask"))
        before = book.half_life(1870, "ask")
        now = time.time()
        for _ in range(4):
            book.see(1870, 300, "ask", "X", now=now)
        self.assertGreater(book.half_life(1870, "ask"), before)

    def test_a_contradicting_price_replaces_the_old(self):
        book, now = PriceBook(self.k, memory=1.0), time.time()
        for _ in range(5):
            book.see(1870, 400, "ask", "X", now=now)
        book.see(1870, 220, "ask", "Y", now=now + 2 * H)
        self.assertAlmostEqual(book.market(1870, now=now + 2 * H), 220 * 0.88)  # not averaged with the old 400
        book.see(1870, 230, "ask", "Z", now=now + 2 * H + 60)
        self.assertEqual(len(book.seen[1870]), 2)  # a near price is kept beside it

    def test_unsold_price_is_dropped(self):
        book, now = PriceBook(self.k, memory=1.0), time.time()
        book.see(1870, 400, "ask", "X", now=now)
        book.see(1870, 250, "deal", "Y", now=now)
        book.unsold(1870, 300)
        self.assertEqual(book.market(1870, now=now), 250)

    def test_capacity(self):
        book, now = PriceBook(self.k, memory=0.0), time.time()
        self.assertEqual(book.capacity, 50)
        for i in range(60):
            book.see(10000 + i, 100, "ask", "X", now=now + i * 600)  # the oldest weigh least
        self.assertEqual(len(book.seen), 50)
        self.assertIn(10059, book.seen)
        self.assertNotIn(10000, book.seen)

    def test_npc_price_a_little_off(self):
        exact = PriceBook(self.k, memory=1.0, seed="A")
        a, b = PriceBook(self.k, memory=0.0, seed="A"), PriceBook(self.k, memory=0.0, seed="B")
        self.assertEqual(exact.reference(1870), 200)
        for book in (a, b):
            self.assertLessEqual(abs(book.reference(1870) - 200), 30)
        self.assertEqual(a.reference(1870), PriceBook(self.k, memory=0.0, seed="A").reference(1870))  # always alike

    def test_saved_without_the_forgotten(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "A.json"
            book, now = PriceBook(self.k, memory=0.5, record=file_record(path)), time.time()
            book.see(1870, 300, "ask", "X", now=now - 30 * 24 * H)
            book.see(1868, 120, "deal", "X", now=now)
            book.save()
            again = PriceBook(self.k, memory=0.5, record=file_record(path))
            self.assertEqual(set(again.seen), {1868})


if __name__ == "__main__":
    unittest.main()

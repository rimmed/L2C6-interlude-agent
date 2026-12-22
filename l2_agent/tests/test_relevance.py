"""What the price memory keeps when it is full: the relevance of items to the character (market/relevance.py)."""

import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from l2_agent.market.desk import MarketDesk
from l2_agent.market.prices import PriceBook
from l2_agent.market.relevance import Context, Relevance, grade_for, importance, spot_items

THREAD, STEM, BONE, SKIN, ORE, COAL = 1868, 1864, 1872, 1867, 1869, 1870
GLOVES_B, BOW_C, SWORD_D = 2486, 282, 2  # B, C, D grade
PRICES = {THREAD: 100, STEM: 100, BONE: 150, SKIN: 150, ORE: 200, COAL: 200,
          GLOVES_B: 804000, BOW_C: 2870000, SWORD_D: 50000}
GRADES = {GLOVES_B: "B", BOW_C: "C", SWORD_D: "D"}
MATERIALS = {THREAD, STEM, BONE, SKIN, ORE, COAL}


class Knows:
    def item_price(self, item_id):
        return PRICES.get(item_id, 1000)


def relevance(**weights):
    return Relevance(GRADES.get, MATERIALS.__contains__, weights or None)


class RelevanceParts(unittest.TestCase):
    """Each part on its own, then together."""

    def setUp(self):
        self.r = relevance()

    def test_nothing(self):
        self.assertEqual(self.r.score(THREAD, Context(level=10)), 0.0)

    def test_held(self):
        self.assertAlmostEqual(self.r.score(THREAD, Context(held={THREAD}, level=10)), 0.5)

    def test_wanted(self):
        self.assertAlmostEqual(self.r.score(THREAD, Context(wanted={THREAD}, level=10)), 0.5)

    def test_spot(self):
        self.assertAlmostEqual(self.r.score(THREAD, Context(spot={THREAD}, level=10)), 0.3)

    def test_grade(self):
        self.assertEqual(grade_for(19), None)
        self.assertEqual(grade_for(20), "D")
        self.assertEqual(grade_for(45), "C")
        self.assertEqual(grade_for(55), "B")
        self.assertEqual(grade_for(70), "A")
        self.assertEqual(grade_for(78), "S")
        self.assertAlmostEqual(self.r.score(BOW_C, Context(level=45)), 0.2)
        self.assertEqual(self.r.score(BOW_C, Context(level=25)), 0.0)  # a grade it cannot wear yet
        self.assertEqual(self.r.score(SWORD_D, Context(level=45)), 0.0)  # one it grew out of
        self.assertEqual(self.r.score(THREAD, Context(level=45)), 0.0)  # no grade

    def test_own_deal(self):
        self.assertAlmostEqual(self.r.score(THREAD, Context(level=10), own_deal=True), 0.2)

    def test_hoarder_only_for_what_it_holds(self):
        self.assertAlmostEqual(self.r.score(THREAD, Context(held={THREAD}, hoard=0.8)), 0.6)
        self.assertAlmostEqual(self.r.score(THREAD, Context(held={THREAD}, hoard=0.4)), 0.5)
        self.assertEqual(self.r.score(THREAD, Context(hoard=0.9)), 0.0)

    def test_trader_floor_for_materials(self):
        self.assertAlmostEqual(self.r.score(THREAD, Context(trader=True)), 0.3)
        self.assertEqual(self.r.score(BOW_C, Context(trader=True)), 0.0)  # not a material
        self.assertEqual(self.r.score(THREAD, Context(trader=False)), 0.0)
        self.assertAlmostEqual(self.r.score(THREAD, Context(held={THREAD}, trader=True)), 0.5)  # a floor, not a bonus

    def test_capped_at_one(self):
        ctx = Context(held={BOW_C}, wanted={BOW_C}, spot={BOW_C}, level=45, hoard=0.9)
        self.assertEqual(self.r.score(BOW_C, ctx, own_deal=True), 1.0)
        self.assertEqual(set(self.r.parts(BOW_C, ctx, True)), {"held", "wanted", "spot", "grade", "own_deal", "hoard"})

    def test_weights_change(self):
        self.assertAlmostEqual(relevance(held=0.7).score(THREAD, Context(held={THREAD})), 0.7)

    def test_importance(self):
        self.assertAlmostEqual(importance(1.0, 0.0, 1), 0.2)
        self.assertAlmostEqual(importance(2.0, 0.5, 100), 2.0 * 0.7 * 1.6)
        self.assertGreater(importance(1.0, 0.5, 100), importance(1.0, 0.0, 1_000_000))  # needed beats dear


class SpotLoot(unittest.TestCase):
    def test_drop_and_spoil_near_the_spot(self):
        npcs = pd.DataFrame({
            "drop_list": [np.array([{"item_id": 57, "min": 1, "max": 9, "chance": 70.0},
                                    {"item_id": THREAD, "min": 1, "max": 2, "chance": 30.0}]), np.array([]),
                          np.array([{"item_id": BOW_C, "min": 1, "max": 1, "chance": 0.1}])],
            "spoil_list": [np.array([{"item_id": BONE, "min": 1, "max": 3, "chance": 50.0}]), np.array([]),
                           np.array([])]}, index=[20001, 30001, 20002])
        spawns = pd.DataFrame({"npc_id": [20001, 30001, 20002], "cx": [100.0, 0.0, 9000.0], "cy": [0.0, 50.0, 0.0]})
        self.assertEqual(spot_items(npcs, spawns, 0, 0), {THREAD, BONE})  # not adena, not the far one
        self.assertEqual(spot_items(npcs, spawns, 9000, 0), {BOW_C})


def borvik_book(mode, relevance_of=None):
    """Borvik's memory at full: the materials in his bag seen once a day ago, dear things seen in passing just now."""
    book = PriceBook(Knows(), economy=0.87, memory=0.0, seed="Borvik", relevance=relevance_of, importance_mode=mode)
    now = 1_000_000.0
    day = 24 * 3600
    for i, item_id in enumerate((THREAD, STEM, BONE, SKIN, ORE, COAL)):
        book.seen[item_id] = [_row(PRICES[item_id], "ask", now - day + i)]
    for n in range(book.capacity - 6):  # weapons and armour of all grades, walked past in Giran
        book.seen[100000 + n] = [_row(500000, "ask", now - 600)]
    return book, now


def _row(price, kind, t):
    from l2_agent.market.prices import Seen
    return Seen(price, kind, "", t)


class BorvikKeepsThread(unittest.TestCase):
    """Thread in Borvik's bag is not the first price he forgets (as it was by freshness and price alone)."""

    def test_freshness_forgets_thread_first(self):
        book, now = borvik_book("freshness")
        book.see(SWORD_D, 50000, "ask", now=now)
        self.assertNotIn(THREAD, book.seen)

    def test_relevance_keeps_thread(self):
        ctx = Context(held={THREAD, STEM, BONE, SKIN, ORE, COAL}, level=24, hoard=0.44, trader=True)
        r = relevance()
        book, now = borvik_book("relevance", lambda i, deal: r.score(i, ctx, deal))
        book.see(SWORD_D, 50000, "ask", now=now)
        self.assertEqual(len(book.seen), book.capacity)
        for item_id in (THREAD, STEM, BONE, SKIN, ORE, COAL):
            self.assertIn(item_id, book.seen)
        self.assertIn(SWORD_D, book.seen)  # D grade at 24: his grade
        least = min(book.seen, key=lambda i: book.importance(i, now))
        self.assertGreaterEqual(least, 100000)

    def test_trader_floor_puts_materials_over_dear_junk_of_the_same_age(self):
        r = relevance()
        for trader, above in ((True, True), (False, False)):
            ctx = Context(level=24, trader=trader)
            book, now = borvik_book("relevance", lambda i, deal: r.score(i, ctx, deal))
            book.seen[100000] = [_row(500000, "ask", now - 24 * 3600)]
            book.seen[THREAD] = [_row(100, "ask", now - 24 * 3600)]
            self.assertEqual(book.importance(THREAD, now) > book.importance(100000, now), above)

    def test_without_relevance_an_own_deal_still_counts(self):
        book = PriceBook(Knows(), memory=0.0)
        book.seen = {THREAD: [_row(100, "deal", 0.0)], STEM: [_row(100, "ask", 0.0)]}
        self.assertGreater(book.importance(THREAD, 0.0), book.importance(STEM, 0.0))


class FakeChar:
    race = 4
    level = 24
    items = [{"item_id": THREAD, "object_id": 1, "count": 60}, {"item_id": 57, "object_id": 2, "count": 1000}]


class FakeKnowledge:
    items = pd.DataFrame({"name": ["Thread", "Bow", "Sword", "Bone"], "crystal_type": [None, "C", "D", None],
                          "etcitem_type": ["MATERIAL", None, None, "MATERIAL"], "price": [100, 2870000, 50000, 150]},
                         index=[THREAD, BOW_C, SWORD_D, BONE])
    npcs = pd.DataFrame({"drop_list": [np.array([{"item_id": BONE, "min": 1, "max": 1, "chance": 40.0}])],
                         "spoil_list": [np.array([])]}, index=[20001])
    spawns = pd.DataFrame({"npc_id": [20001], "cx": [-60000.0], "cy": [105000.0]})

    def item_price(self, item_id):
        return PRICES.get(item_id, 1000)

    def item_name(self, item_id):
        return str(item_id)

    def sellers_of(self, item_id):
        return []

    def item(self, item_id):
        if item_id not in self.items.index:
            return None
        row = self.items.loc[item_id].to_dict()
        return {k: (None if isinstance(v, float) and v != v and k != "price" else v) for k, v in row.items()}

    def spot_items(self, x, y):
        return spot_items(self.npcs, self.spawns, x, y)


class FakeSession:
    def __init__(self):
        self.knowledge = FakeKnowledge()
        self.char = FakeChar()
        self.position = (-60000.0, 105000.0, -3000.0)

    def item_count(self, item_id):
        return 0


class DeskContext(unittest.TestCase):
    """The desk gives the price memory what the character has, wants, hunts and wears."""

    def test_context(self):
        with tempfile.TemporaryDirectory() as d:
            desk = MarketDesk(FakeSession(), "Test", {"conscientiousness": 0.9, "risk": 0.1}, {"economy": 0.9},
                              root=Path(d))
            desk.wants(economy=0.9)
            ctx = desk.context(now=0.0)
            self.assertEqual(ctx.held, {THREAD})
            self.assertIn(BONE, ctx.wanted)  # a trader's materials
            self.assertEqual(ctx.spot, {BONE})  # far from the market: its hunting spot
            self.assertTrue(ctx.trader)
            self.assertGreater(ctx.hoard, 0.6)
            self.assertAlmostEqual(desk._relevance(THREAD, False), 1.0)  # held + wanted + a hoarder: capped
            self.assertAlmostEqual(desk._relevance(BONE, True), 1.0)  # wanted + its spot + own deal
            self.assertAlmostEqual(desk._relevance(SWORD_D, False), 0.2)  # its grade
            self.assertEqual(desk._relevance(BOW_C, False), 0.0)
            self.assertEqual(desk.prices.importance_mode, "relevance")
            desk.session.position = (-81000.0, 150000.0, -3040.0)  # in Gludin: the spot is remembered
            self.assertEqual(desk.context(now=100.0).spot, {BONE})

    def test_freshness_flag(self):
        with tempfile.TemporaryDirectory() as d:
            desk = MarketDesk(FakeSession(), "Test", {}, {}, root=Path(d), importance_mode="freshness")
            self.assertEqual(desk.prices.importance_mode, "freshness")


if __name__ == "__main__":
    unittest.main()

"""
The cost of things in resources and time (:mod:`l2_agent.market.time_cost`, :mod:`l2_agent.market.cost_price`) and the prices
made of it.

Run from ``l2_agent/``: ``python -m unittest tests.test_cost_price``.
"""

import math
import random
import unittest

from l2_agent.knowledge import Cost
from l2_agent.market.cost_price import MAKER, CostPrice
from l2_agent.market.demand import DemandMemory
from l2_agent.market.disposition import LootDisposition, MarketView
from l2_agent.market.prices import PriceBook
from l2_agent.market.stock import Batch
from l2_agent.market.time_cost import KILLS_H, SPOILING, TimeCost, bench

ADENA, ORE, INGOT, SWORD, RING, SHOT, CRYSTAL_D, CRYSTAL_C, SCROLL, BLADE = 57, 1, 2, 3, 4, 5, 1458, 1459, 8, 9
PRICES = {ORE: 100, INGOT: 1000, SWORD: 50_000, RING: 6000, SHOT: 10, CRYSTAL_D: 650, CRYSTAL_C: 3000, SCROLL: 5000, BLADE: 400}


def pays(item_id):
    return PRICES.get(item_id, 0) / 2


def row(npc, level, item, count, kind="drop"):
    return {"npc_id": npc, "level": level, "item_id": item, "count": count, "kind": kind}


#: a monster of level 20 with 500 adena, one of 60 with 5000; ore of both
ROWS = [row(100, 20, ADENA, 500), row(100, 20, ORE, 1.0), row(100, 20, ORE, 1.0, "spoil"), row(100, 20, SCROLL, 0.0001),
        row(100, 20, BLADE, 0.001), row(200, 60, ADENA, 5000), row(200, 60, ORE, 2.0)]
RECIPES = [
    {"product_id": INGOT, "product_count": 1, "success_rate": 100, "mp": 0, "ingredients": [{"item_id": ORE, "count": 10}]},
    {"product_id": SWORD, "product_count": 1, "success_rate": 50, "mp": 105, "ingredients": [{"item_id": INGOT, "count": 5}]},
    {"product_id": SHOT, "product_count": 100, "success_rate": 100, "mp": 0, "ingredients": [{"item_id": CRYSTAL_C, "count": 1}]},
]


def costs(**kw):
    args = {"sold": {RING: 7200.0}, "recipes": RECIPES, "crystals": {SWORD: ("C", 20), RING: ("D", 10)}, "materials": {ORE, INGOT, BLADE}}
    return CostPrice(TimeCost(ROWS, pays), npc_pays=pays, **{**args, **kw}).table(PRICES)


class TimeCostTest(unittest.TestCase):
    """What a piece of a monster costs in time."""

    def setUp(self):
        self.time = TimeCost(ROWS, pays)

    def test_the_monster_that_takes_the_least_of_an_hour(self):
        hunt = self.time.hunt(ORE)
        self.assertEqual((hunt.npc_id, hunt.kind), (100, "spoil"))  # twice as many with the spoil, and an hour there is cheap
        self.assertAlmostEqual(hunt.pieces, 2 * KILLS_H * SPOILING)
        self.assertAlmostEqual(hunt.price(1.0), self.time.hour(20) / hunt.pieces)
        self.assertAlmostEqual(hunt.price(0.5) * 2, hunt.price(1.0))

    def test_an_hour_without_monsters_is_worth_nothing_and_nobody_hunts_there(self):
        self.assertEqual(self.time.hour(40), 0.0)
        self.assertIsNone(self.time.hunt(INGOT))


class CostPriceTest(unittest.TestCase):
    """The cheapest way to each thing."""

    def test_a_craft_costs_all_its_goods_the_failures_and_the_time(self):
        found = costs()
        self.assertAlmostEqual(found[INGOT].least, 10 * found[ORE].least)
        self.assertAlmostEqual(found[SWORD].least, (5 * found[INGOT].least + bench(105)) / 0.5)
        self.assertEqual(found[SWORD].way, "craft")

    def test_crystals_come_from_the_cheapest_piece_bought_or_crafted(self):
        found = costs()
        self.assertEqual(found[CRYSTAL_D], Cost(720.0, 720.0 * MAKER, "break"))
        self.assertAlmostEqual(found[CRYSTAL_C].least, found[SWORD].least / 20)
        self.assertAlmostEqual(found[SHOT].least, found[CRYSTAL_C].least / 100)

    def test_a_merchant_who_is_cheaper_sets_the_cost(self):
        self.assertEqual(costs(sold={ORE: 1.0})[ORE], Cost(1.0, 1.0, "buy"))

    def test_the_buyer_pays_up_to_the_whole_hour_and_the_maker(self):
        found = costs()
        self.assertAlmostEqual(found[ORE].most, 2 * found[ORE].least)
        self.assertAlmostEqual(found[INGOT].most, 2 * found[INGOT].least * MAKER)

    def test_a_rare_thing_has_a_cost_only_as_a_part_of_something(self):
        found = costs()
        self.assertNotIn(SCROLL, found)
        self.assertGreater(found[BLADE].least, PRICES[BLADE] * 100)

    def test_a_recipe_that_is_an_ingredient_counts_its_reference_price(self):
        recipes = [{**RECIPES[1], "mp": 0, "ingredients": [*RECIPES[0]["ingredients"], {"item_id": SCROLL, "count": 1}]}]
        found = costs(recipes=recipes)
        self.assertAlmostEqual(found[SWORD].least, (10 * found[ORE].least + PRICES[SCROLL]) / 0.5)
        self.assertNotIn(SCROLL, found)

    def test_recipes_in_a_circle_end(self):
        circle = [{"product_id": a, "product_count": 1, "success_rate": 100, "mp": 0, "ingredients": [{"item_id": b, "count": 1}]}
                  for a, b in ((INGOT, SWORD), (SWORD, INGOT))]
        self.assertNotIn(INGOT, costs(recipes=circle))


class Items:
    def item_price(self, item_id):
        return PRICES.get(item_id, 0)


class PricesTest(unittest.TestCase):
    """The book of one character on the costs."""

    def book(self, economy=0.5, honesty=0.5, sold=False, **kw):
        return PriceBook(Items(), economy, honesty, memory=1.0, cost=lambda i: Cost(200.0, 400.0, "hunt") if i == ORE else None,
                         sold_by_npc=lambda _i: sold, **kw)

    def test_no_price_under_the_cost(self):
        for economy, honesty in ((0.0, 1.0), (0.5, 0.5), (1.0, 0.0)):
            for plain in (False, True):
                b = self.book(economy, honesty, plain=lambda _i, p=plain: p)
                b.shelf[ORE] = {"hours": 0.0, "marks": 4}
                b.see(ORE, 120, "ask", "x", now=1000.0)
                b.see(ORE, 90, "wtb", "y", now=1000.0)
                for price in (b.ask(ORE, 1000.0), b.least(ORE, 1000.0), b.value(ORE, 1000.0), b.bid(ORE, 1000.0)):
                    self.assertGreaterEqual(price, 200)

    def test_seller_and_buyer_meet(self):
        for seller in (0.0, 0.5, 1.0):
            for buyer in (0.0, 0.5, 1.0):
                self.assertGreater(self.book(buyer).most(ORE), self.book(seller).least(ORE))
        self.assertGreater(self.book(0.0).most(ORE), self.book(1.0).most(ORE))

    def test_no_price_over_what_getting_one_takes_but_a_deal_was_real(self):
        b = self.book(1.0, 0.0)
        b.see(ORE, 900, "ask", "x", now=1000.0)
        self.assertLessEqual(b.ask(ORE, 1000.0), 400)
        self.assertLessEqual(b.most(ORE, 1000.0), 400)
        b.see(ORE, 500, "deal", "y", now=1001.0)
        self.assertGreater(b.ask(ORE, 1001.0), 400)

    def test_what_merchants_sell_and_what_nobody_can_tell_stay_as_they_were(self):
        for item, book in ((ORE, self.book(sold=True)), (INGOT, self.book())):
            old = PriceBook(Items(), 0.5, 0.5, memory=1.0, sold_by_npc=book.sold_by_npc)
            self.assertEqual([getattr(book, f)(item) for f in ("ask", "least", "most", "bid", "value")],
                             [getattr(old, f)(item) for f in ("ask", "least", "most", "bid", "value")])


class LootTest(unittest.TestCase):
    """A material waits for a player who pays its cost."""

    def decide(self, pressed):
        disposition = LootDisposition(PriceBook(Items(), memory=1.0, cost=lambda _i: Cost(200.0, 400.0, "hunt")), {}, {})
        return disposition.decide(Batch(ORE, 1, 30, "Ore", "material"), MarketView(on_market=True, pressed=pressed))

    def test_the_merchant_gets_it_only_from_a_full_bag_or_an_empty_purse(self):
        self.assertIn("npc_sell", self.decide(True).adena)
        waits = self.decide(False)
        self.assertNotIn("npc_sell", waits.adena)
        self.assertTrue(waits.path != "keep" or waits.extra["talk"])  # in the bag, no way to the warehouse
        self.assertTrue(math.isfinite(waits.scores[waits.path]))

    def asked(self, pressed):
        """A material some player asked for of late."""
        demand = DemandMemory(lambda _i: "material")
        demand.asked = lambda _i: True
        book = PriceBook(Items(), memory=1.0, cost=lambda _i: Cost(200.0, 400.0, "hunt"))
        return LootDisposition(book, {}, {}, random.Random(1), demand).decide(
            Batch(ORE, 1, 300, "Ore", "material"), MarketView(on_market=True, pressed=pressed, minute_value=100.0))

    def test_what_somebody_looks_for_goes_on_the_shelf(self):
        self.assertEqual(self.asked(False).path, "market_sell")

    def test_a_full_bag_parts_with_what_somebody_asked_for_as_well(self):
        self.assertIn("npc_sell", self.asked(True).adena)
        self.assertNotIn("keep", self.asked(True).adena)


if __name__ == "__main__":
    unittest.main()

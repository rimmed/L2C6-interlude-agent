"""
Loot to order: what other players buy makes the hunting grounds with such loot more liked, and the loot goes to them.

Run from ``l2_agent/``: ``python -m unittest tests.test_gather_wish``.
"""

import random
import unittest
from types import SimpleNamespace

from l2_agent.hunting import Hunter
from l2_agent.kbservice.loot import Loot
from l2_agent.market.desk import MarketDesk
from l2_agent.market.disposition import LootDisposition, MarketView
from l2_agent.market.gather_wish import GATHER_LIKED, ORDER_S, GatherWish
from l2_agent.market.stock import Batch
from tests.test_market import Items, PriceBook

COAL, THREAD = 1870, 1868
WOLF, BEAR = 20, 21


class Known(Items):
    """The items of the market tests, and who gives them."""

    asked = 0

    def givers(self, item_ids, level_min=0, level_max=100):
        self.asked += 1
        rows = [{"npc_id": WOLF, "level": 25, "item_id": COAL, "kind": "drop", "count": 2.0},
                {"npc_id": BEAR, "level": 25, "item_id": THREAD, "kind": "spoil", "count": 3.0}]
        return [r for r in rows if r["item_id"] in item_ids and level_min <= r["level"] <= level_max]


def wish(spoils=False, own=dict):
    now = [1000.0]
    k = Known()
    return GatherWish(k, PriceBook(k), lambda: spoils, lambda: 25, own, lambda: now[0]), now


class GatherWishTest(unittest.TestCase):
    """From an ad to a hunting ground."""

    def test_without_orders_nothing_is_asked_for(self):
        g, _ = wish()
        self.assertEqual((g.liking(WOLF), g.knowledge.asked), (1.0, 0))

    def test_an_order_makes_its_monsters_liked_and_fades(self):
        g, now = wish()
        g.seen(COAL, 5000, "Dion")
        first = g.liking(WOLF)
        self.assertTrue(1.0 < first <= 1.0 + GATHER_LIKED)
        self.assertEqual(g.liking(BEAR), 1.0)
        now[0] += 3600.0
        self.assertTrue(1.0 < g.liking(WOLF) < first)
        now[0] += ORDER_S
        self.assertEqual(g.liking(WOLF), 1.0)

    def test_a_price_of_the_merchant_is_no_order(self):
        g, _ = wish()
        g.seen(COAL, 1, "Dion")
        self.assertIsNone(g.order(COAL))

    def test_spoil_counts_only_for_who_knows_it(self):
        for spoils in (False, True):
            g, _ = wish(spoils)
            g.seen(THREAD, 5000, "Dion")
            self.assertEqual(g.liking(BEAR) > 1.0, spoils)
            self.assertEqual(g.to_spoil(), {BEAR} if spoils else set())

    def test_its_own_needs_count_as_well(self):
        g, _ = wish(own=lambda: {COAL: 500})
        self.assertGreater(g.liking(WOLF), 1.0)

    def test_the_place_is_the_mean_of_its_monsters(self):
        g, _ = wish()
        g.seen(COAL, 5000, "Dion")
        self.assertAlmostEqual(g.place_liking({WOLF: 1, BEAR: 1}), (g.liking(WOLF) + 1.0) / 2)

    def test_the_hunter_goes_there_more_often(self):
        rows = [{"npc_id": n, "name": str(n), "level": 24, "count": 5, "cx": x, "cy": 0.0, "cz": 0.0}
                for n, x in ((WOLF, 0.0), (BEAR, 90000.0))]
        s = SimpleNamespace(char=SimpleNamespace(level=25, class_id=0), position=(45000, 0, 0), adena=0, party=None,
                            knowledge=SimpleNamespace(hunting_grounds=lambda *a, **kw: rows))
        here = SimpleNamespace(contains=lambda x, y: True)
        hunter = Hunter(s, SimpleNamespace(here=here, plan=lambda *a, **kw: []), SimpleNamespace(), None)
        hunter.gather, _ = wish()

        def share() -> float:
            hunter.rng = random.Random(1)
            return sum(hunter._choose_ground(24.0, False)["npc_id"] == WOLF for _ in range(400)) / 400

        before = share()
        hunter.gather.seen(COAL, 50000, "Dion")
        self.assertAlmostEqual(before, 0.5, delta=0.08)
        self.assertGreater(share(), 0.65)


class SweepTest(unittest.TestCase):
    """The spoil is taken out of the corpse."""

    def test_only_the_dead_ones_and_not_for_ever(self):
        sent, bear = [], SimpleNamespace(dead=False, x=0, y=0, z=0)
        s = SimpleNamespace(npcs={5: bear}, world=SimpleNamespace(target_id=5), send=sent.append)
        hunter = Hunter(s, None, SimpleNamespace(did=[]), None)
        hunter._to_sweep[5] = (0, 100.0)
        self.assertFalse(hunter._sweep(100.0))
        bear.dead = True
        self.assertEqual([hunter._sweep(100.0 + t) for t in (0, 1, 2, 4, 6)], [True, True, True, True, False])
        self.assertEqual((len(sent), hunter._to_sweep), (3, {}))


class SaleTest(unittest.TestCase):
    """The loot goes to who ordered it."""

    def test_ordered_loot_goes_to_the_buyer(self):
        g, _ = wish()
        d = LootDisposition(g.prices, {}, {}, random.Random(1))
        d.gather = g
        coal = Batch(COAL, 3, 200, "Coal", "material", 0.1)
        self.assertNotIn("sell_to_buyshop", d.decide(coal, MarketView()).scores)
        g.seen(COAL, 170, "Dion")
        here, there = (d.decide(coal, MarketView(town=t)) for t in ("Dion", "Gludio"))
        self.assertLess(here.minutes["sell_to_buyshop"], there.minutes["sell_to_buyshop"])
        self.assertEqual(here.target, "")

    def test_a_buyer_not_met_is_forgotten(self):
        g, _ = wish()
        g.seen(COAL, 170, "Dion")
        went, chosen = [], [SimpleNamespace(target="", batch=Batch(COAL, 3, 200, "Coal", "material", 0.1), price=0)]
        desk = SimpleNamespace(session=SimpleNamespace(adena=0, shops={}), gather=g, prices=g.prices, town="Gludio",
                               chosen=lambda path: chosen, browse=lambda kind: 0, plan=lambda write: chosen.clear())
        desk.go_to = lambda town: went.append(town) or setattr(desk, "town", town)
        desk._to_buyer = lambda: MarketDesk._to_buyer(desk)
        self.assertEqual(MarketDesk.sell_to_buyshops(desk, travel=True), 0)
        self.assertEqual((went, g.order(COAL)), (["Dion"], None))


class LootTest(unittest.TestCase):
    """The pieces a kill gives."""

    def test_share_of_a_line(self):
        self.assertAlmostEqual(Loot._share({"chance": 30.0}, "spoil", 2.0), 0.6)
        self.assertEqual(Loot._share({"chance": 80.0}, "drop", 2.0), 1.0)
        self.assertAlmostEqual(Loot._share({"chance": 9, "group_chance": 60.0, "item_chance": 25.0}, "drop", 5.0), 0.75)  # the server caps the line, not the group


if __name__ == "__main__":
    unittest.main()

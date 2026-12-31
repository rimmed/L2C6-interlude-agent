"""
The stores after the night of 2026-12-30 (1054 stays, 37 with a sale): a look at the players' stores before the merchant is
paid, the price of plain gear, what begins with which chance, short stays, stores known already. No server.
"""

import random
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from test_crafter import BOOTS, SHOT, CrafterCase
from test_gear_market import (COAL, FINE_PLATE, ITEMS, NECKLACE, PLATE, SHIRT, SWORD, MarketCase, World, character, memory)

from l2_agent.equipment import Equipment
from l2_agent.market.browse import LOOK_AGAIN_S, SAME_S, ShopBrowser
from l2_agent.market.demand import ASKED_S, DemandMemory
from l2_agent.market.desk import VAIN_FROM_S
from l2_agent.market.disposition import NO_BUYER, LootDisposition, MarketView
from l2_agent.market.gather_wish import GatherWish
from l2_agent.market.prices import PriceBook
from l2_agent.market.stock import Batch
from l2_client import packets


class BeforeTheMerchantTest(MarketCase):
    """A piece the merchant sells for 9600 with the tax."""

    PRICE = 9600

    def desk_among(self, stores, adena=100_000):
        """``stores``: owner -> (title, {item: price}); what it looks into opens, what it buys is noted."""
        session = character(worn=(SHIRT, SWORD), adena=adena)
        desk, looked = self.desk(session), []
        self.bought = []
        x, y, _ = session.position
        session.shops = {n: {"name": name, "title": title, "x": x, "y": y, "store": packets.STORE_SELL}
                         for n, (name, (title, _)) in enumerate(stores.items(), 1)}
        session.idle = lambda _s: None

        def look(oid):
            shop = session.shops[oid]
            looked.append(shop["name"])
            goods = [{"item_id": i, "count": 1, "price": p} for i, p in stores[shop["name"]][1].items()]
            desk.browser.visited({"object_id": oid, **shop})
            desk.browser.offers[oid] = (time.time(), goods)
            return {"kind": "sell", "items": goods}

        desk.browser.look = look
        desk.buy_from = lambda seller, item, count, price: self.bought.append((seller, item, price)) or 1
        return desk, looked

    def test_cheaper_at_a_player_s(self):
        desk, _ = self.desk_among({"Tetera": ("WTS stuff", {NECKLACE: 6500})})
        self.assertTrue(desk.before_merchant(NECKLACE, self.PRICE))
        self.assertEqual(self.bought, [("Tetera", NECKLACE, 6500)])

    def test_the_merchant_is_as_cheap(self):
        desk, _ = self.desk_among({"Tetera": ("WTS stuff", {NECKLACE: 9500})})
        self.assertFalse(desk.before_merchant(NECKLACE, self.PRICE))
        self.assertEqual(self.bought, [])

    def test_the_title_that_names_it_first(self):
        desk, looked = self.desk_among({"Arka": ("WTS mats", {COAL: 200}), "Borvik": ("WTS Coal", {COAL: 200}),
                                        "Tetera": ("продам Necklace", {NECKLACE: 6500})})
        self.assertTrue(desk.before_merchant(NECKLACE, self.PRICE))
        self.assertEqual(looked, ["Tetera"])

    def test_a_few_looks_and_not_for_a_trifle(self):
        stores = {f"P{n}": ("WTS mats", {COAL: 200}) for n in range(9)}
        desk, looked = self.desk_among(stores)
        self.assertFalse(desk.before_merchant(NECKLACE, self.PRICE))
        self.assertFalse(desk.before_merchant(PLATE, 24_000))  # the next piece of the same visit
        self.assertEqual(len(looked), 4)
        desk, looked = self.desk_among(stores)
        self.assertFalse(desk.before_merchant(SHIRT, 1200))
        self.assertEqual(looked, [])

    def test_one_as_good_for_the_same_slot(self):
        desk, _ = self.desk_among({"Tetera": ("WTS stuff", {FINE_PLATE: 20_000})})
        self.assertTrue(desk.before_merchant(PLATE, 24_000))
        desk, _ = self.desk_among({"Tetera": ("WTS stuff", {SHIRT: 700, PLATE: 20_000})})
        self.assertFalse(desk.before_merchant(FINE_PLATE, 48_000), "neither is as good")

    def test_the_equipment_asks_first(self):
        paid, best = [], {"item": NECKLACE, "price": 9600, "cost": 9600, "purse": 20_000, "merchant": 103,
                           "list": 1, "exchange": None}
        for sold in (True, False):
            equipment = SimpleNamespace(of_players=lambda i, p, sold=sold: sold and (i, p) == (NECKLACE, 9600), trader=SimpleNamespace(
                buy=lambda merchant, order, _list: paid.append(merchant) or order))
            self.assertTrue(Equipment._buy_piece(equipment, best))
        self.assertEqual(paid, [103])


class PlainPriceTest(unittest.TestCase):
    def book(self, economy=0.5, honesty=0.5, plain=True):
        return PriceBook(World(), economy, honesty, memory=1.0, gear=lambda i: i != COAL,
                         plain=lambda i: plain and ITEMS[i]["type"] != "EtcItem" and ITEMS[i]["crystal_type"] is None)

    def share(self, item=NECKLACE, **kw):
        return self.book(**kw).ask(item) / ITEMS[item]["price"]

    def test_about_four_fifths_by_persona(self):
        shares = [self.share(economy=e, honesty=h) for e in (0.1, 0.5, 0.9) for h in (0.1, 0.5, 0.9)]
        self.assertGreater(min(shares), 0.68)
        self.assertLess(max(shares), 0.9)
        self.assertGreater(max(shares) - min(shares), 0.1, "not one number for all")
        self.assertAlmostEqual(self.share(), 0.8, delta=0.05)

    def test_a_grade_as_before(self):
        self.assertEqual(self.book().ask(PLATE), self.book(plain=False).ask(PLATE))

    def test_the_sellers_do_not_pull_one_another_down(self):
        """Every seller sees what the others ask and asks by it, twenty times over."""
        rng = random.Random(3)
        books = [self.book(rng.random(), rng.random()) for _ in range(12)]
        for _ in range(20):
            asks = [b.ask(NECKLACE) for b in books]
            for b in books:
                for n in rng.sample(range(12), 3):
                    b.see(NECKLACE, asks[n], "ask", str(n))
        self.assertGreater(sum(b.ask(NECKLACE) for b in books) / 12, 0.7 * ITEMS[NECKLACE]["price"])


class OwnWorkTest(CrafterCase):
    def test_its_shots_keep_their_price(self):
        """Soulshots cost 10.1 and are sold for 11: at four fifths nobody would make any."""
        desk = self.crafter({SHOT: 1600})
        before, least = desk.craft.price(SHOT), desk.craft.least(SHOT)
        self.assertFalse(desk._is_plain(SHOT))
        self.assertGreater(before, least)
        for n in range(8):
            desk.prices.see(SHOT, max(least - 3, 1), "ask", str(n))
        self.assertGreaterEqual(desk.craft.price(SHOT), least)
        self.assertEqual([d.price for d in desk.plan() if d.batch.item_id == SHOT], [desk.craft.price(SHOT)])

    def test_gear_it_makes_is_no_plain_gear(self):
        desk = self.crafter({})
        with mock.patch.object(desk, "_is_gear", lambda _i: True), mock.patch.object(desk, "_grade_of", lambda _i: None):
            self.assertTrue(desk._is_plain(BOOTS))
            with mock.patch.object(desk.craft, "products", lambda: {BOOTS}):
                self.assertFalse(desk._is_plain(BOOTS))


class ChanceTest(unittest.TestCase):
    """What goes up, what the merchant gets."""

    def setUp(self):
        self.now = 1e6
        self.demand = DemandMemory(str, clock=lambda: self.now)
        self.prices = PriceBook(World(), 0.5, 0.5, memory=1.0)
        self.book = LootDisposition(self.prices, {}, {"economy": 0.5}, random.Random(2), self.demand)

    def decide(self, need=0.2, kind="material", item=COAL, offline=False):
        return self.book.decide(Batch(item, 1, 100, "Coal", kind, need), MarketView(True, minute_value=100.0, offline=offline))

    def test_materials_do_not_go_up_by_themselves(self):
        for offline in (False, True):
            d = self.decide(offline=offline)
            self.assertNotIn("market_sell", d.scores)
            self.assertIn("npc_sell", d.scores)

    def test_what_nobody_buys_is_not_stowed_away(self):
        """2026-12-30: 170 things an hour went to the warehouse, animal bones and thread, and none was ever fetched."""
        for kind in ("material", "recipe", "loot"):
            for minute in (10.0, 3000.0):
                d = self.book.decide(Batch(COAL, 1, 100, "Coal", kind, 0.26), MarketView(True, minute_value=minute))
                self.assertEqual(d.path, "npc_sell", (kind, minute))
        self.assertIn("keep", self.book.decide(Batch(COAL, 1, 100, "Coal", "recipe", 0.7), MarketView(True)).scores, "it needs it")
        self.demand.note(COAL, "asked", "Tetera")
        self.assertIn("keep", self.decide().scores, "somebody may buy it")

    def test_once_players_ask_for_them(self):
        self.demand.note(COAL, "asked", "Tetera")
        d = self.decide()
        self.assertNotIn("npc_sell", d.scores, "somebody wants it")
        self.assertTrue(d.extra["talk"], "at hand for a talk")
        for offline in (False, True):
            self.assertIn("market_sell", self.decide(offline=offline).scores, "on the shelf for who asked")
        self.now += ASKED_S + 1
        self.assertIn("npc_sell", self.decide().scores, "that was long ago")

    def test_a_crafter_that_buys_or_its_own_craft(self):
        self.assertNotIn("npc_sell", self.decide(need=0.6).scores)
        gather = GatherWish(None, self.prices, lambda: False, lambda: 20, own=lambda: {COAL: 150})
        self.book.gather = gather
        self.assertNotIn("npc_sell", self.decide().scores, "it lacks it for its work")
        self.book.gather = GatherWish(None, self.prices, lambda: False, lambda: 20)
        self.assertIn("npc_sell", self.decide().scores)
        self.book.gather.seen(COAL, 180, "Dion")
        self.assertNotIn("npc_sell", self.decide().scores, "a crafter in Dion buys it")

    def test_its_own_experience_moves_it_faster_than_it_did(self):
        for what, less in (("left", True), ("sold", False)):
            memory_ = DemandMemory(str, clock=lambda: self.now)
            memory_.note(NECKLACE, what, hours=1.0)
            loot, work = memory_.chance(NECKLACE, 0.25, True), memory_.chance(NECKLACE, 0.25)
            self.assertEqual(loot < work, less)
        self.assertLess(DemandMemory(str).chance(COAL, 0.0, True), NO_BUYER)

    def test_two_players_believe_different_things(self):
        other = DemandMemory(str, clock=lambda: self.now)
        self.demand.note(NECKLACE, "sold")
        self.assertGreater(self.demand.chance(NECKLACE, 0.25, True), other.chance(NECKLACE, 0.25, True))


class WantedMaterialTest(MarketCase):
    """170 of the 185 recipes of the dwarves need what no merchant has (2026-12-30)."""

    def test_at_a_price_the_crafters_pay(self):
        for economy in (0.1, 0.5, 0.9):
            desk = self.desk(character(bag=(COAL,)), economy=economy)
            desk.demand.note(COAL, "asked", "Tetera")
            [d] = [d for d in desk.plan(offline=True) if d.batch.item_id == COAL]
            self.assertIn("market_sell", d.scores)
            self.assertLessEqual(desk.prices.ask(COAL), 0.87 * ITEMS[COAL]["price"])

    def test_a_crafter_s_own_parts_are_no_loot(self):
        desk = self.desk(character())
        self.assertTrue(desk._at_value(COAL))
        desk.craft = SimpleNamespace(products=lambda: {COAL})
        self.assertFalse(desk._at_value(COAL))


class ShortStayTest(MarketCase):
    def stay(self, desk, seconds, sold=0):
        desk._stay_over(seconds, 1000.0, sold)

    def test_a_part_of_a_stay_in_vain(self):
        desk = self.desk(character(town="Gludio", level=45))
        self.stay(desk, VAIN_FROM_S / 4)
        self.assertAlmostEqual(desk.vain(), 0.25, places=2)
        self.stay(desk, 3 * VAIN_FROM_S)
        self.assertAlmostEqual(desk.vain(), 1.25, places=2)
        self.stay(desk, 60, sold=10)
        self.assertEqual(desk.vain(), 0.0)

    def test_short_ones_add_up_to_a_verdict_on_the_town(self):
        desk = self.desk(character(town="Gludio", level=45))
        for _ in range(2):
            self.stay(desk, 0.4 * VAIN_FROM_S)
            self.assertEqual(desk.other_market(), "")
        self.stay(desk, 0.4 * VAIN_FROM_S)
        self.assertNotIn(desk.other_market(), ("", "Gludio"))

    def test_sales_in_the_short_ones_count_too(self):
        desk = self.desk(character(town="Gludio", level=45))
        self.stay(desk, 0.6 * VAIN_FROM_S, sold=200)
        self.stay(desk, 0.6 * VAIN_FROM_S)
        self.assertEqual(desk.other_market(), "")


class KnownStoreTest(MarketCase):
    def browser(self):
        return ShopBrowser(character(), lambda *_: True, PriceBook(World(), memory=1.0))

    def test_the_same_store_is_not_looked_into_again(self):
        browser, now = self.browser(), 1e6
        shop = {"object_id": 7, "title": "WTS Plate", "x": 1, "y": 2}
        self.assertFalse(browser.known(shop, now))
        browser.visited(shop, now)
        self.assertTrue(browser.known(shop, now + LOOK_AGAIN_S + 1))
        self.assertFalse(browser.known(shop, now + SAME_S + 1))
        for changed in ({"title": "WTS Coal"}, {"x": 90}):  # opened anew
            self.assertTrue(browser.known({**shop, **changed}, now + 60))
            self.assertFalse(browser.known({**shop, **changed}, now + LOOK_AGAIN_S + 1))

    def test_mats_only_on_a_store_of_materials(self):
        desk = self.desk(character())
        desk._made_of = {COAL: "Coal"}
        named = {desk.title(["Plate", "Coal"], True) for _ in range(60)}
        self.assertNotIn("WTS mats", named)
        self.assertIn("WTS mats", {desk.title(["Coal"], True) for _ in range(60)})

    def test_those_that_name_it_first(self):
        session = character()
        session.idle = lambda _s: None
        desk, looked = self.desk(session), []
        shops = [{"object_id": n, "name": str(n), "title": "WTS Plate" if n == 3 else "WTS mats"} for n in range(4)]
        desk.wanting = {PLATE: {"name": "Plate", "most": 1, "count": 1, "slot": "chest"}}
        desk.browser = SimpleNamespace(**memory(), offers={}, shops_near=lambda _k=None: shops, look=lambda oid: looked.append(oid))
        desk.go_round()
        self.assertEqual(looked[0], 3)


if __name__ == "__main__":
    unittest.main()

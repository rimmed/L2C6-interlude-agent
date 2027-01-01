"""Tests of recipes asked for in the chat: the words, the memory of who asked, the offer to them and the deal. No server."""

from __future__ import annotations

import random
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent.market.commissions import KEPT_S, Commissions
from l2_agent.market.desk import SHOT_RECIPE_BID
from l2_agent.market.places import no_store_zone
from l2_agent.market.where_sold import WhereSold
from l2_agent.society.haggle import item_of, parse_offer
from l2_agent.society.market_talk import MarketTalk
from l2_agent.society.router import TRADE, classify
from l2_agent.store import file_record
from tests.test_crafter import RECIPE, SHOT, SOULSHOT, CrafterCase, World

NAMES = {1: "Recipe: Soulshot: D-Grade", 2: "Recipe: Blessed Spiritshot D", 3: "Recipe: Great Sword", 4: "Recipe: Great Sword (60%)",
         5: "Recipe: Spiritshot (D) Compressed Package (100%)", 6: "Recipe: Spiritshot D", SHOT: "Soulshot: D-Grade"}


def link(name, **market):
    return SimpleNamespace(name=name, status={"adena": 90_000, "position": (0, 0, 0), "market": {"town": "Dion", "on_market": True, **market}},
                           near=(), talker=SimpleNamespace(trait=lambda _n: 0.5))


class WordsTest(unittest.TestCase):
    def test_a_recipe_is_not_what_it_makes(self):
        for text, item in (("куплю рецепт сс д", 1), ("рецепт Soulshot D", 1), ("WTB recipe bsps d", 2), ("рецепт спс д", 6),
                           ("рецепт Great Sword", 3), ("рецепт Great Sword 60%", 4), ("рецепт Katana", None), ("куплю сс д", SHOT)):
            self.assertEqual(item_of(text, NAMES), item, text)
        offer, = parse_offer("куплю рецепт Great Sword 60% за 90к, Dion", NAMES, lambda _i: 80_000)
        self.assertEqual((offer.side, offer.item_id, offer.price), ("wtb", 4, 90_000))


class CommissionsTest(unittest.TestCase):
    def test_the_best_price_for_a_day_and_over_a_restart(self):
        with tempfile.TemporaryDirectory() as d:
            now, path = [1000.0], Path(d) / "a" / "x.json"
            c = Commissions(file_record(path), lambda: now[0])
            c.heard(1, "Ann", 5000, "Dion")
            c.heard(1, "Bob", 9000, "Gludin")
            again = Commissions(file_record(path), lambda: now[0])
            self.assertEqual((again.of(1).buyer, again.prices()), ("Bob", {1: 9000}))
            again.done(1, "Bob")
            self.assertEqual(again.of(1).buyer, "Ann")
            now[0] += KEPT_S
            self.assertEqual((again.of(1), again.prices()), (None, {}))


class TalkTest(unittest.TestCase):
    WANT = {"item_id": 1, "name": NAMES[1], "count": 1, "bid": 6000, "most": 9000, "value": 5000, "recipe": True}
    HAS = {"item_id": 1, "name": NAMES[1], "count": 1, "ask": 6000, "least": 4000, "value": 5000, "for": "Smith", "town": "Dion"}

    def test_the_ad(self):
        talk, smith = MarketTalk(random.Random(2)), link("Smith", wants=[self.WANT])
        lines = [t for i in range(300) if (t := talk.recipes.shout(smith, "Dion", 60.0 * i))]
        self.assertTrue(6 <= len(lines) <= 14, len(lines))
        for line in lines:
            self.assertEqual(classify(line)[0], TRADE, line)
            offer = parse_offer(line, NAMES, lambda _i: 5000)[0]
            self.assertEqual((offer.side, offer.item_id, offer.price), ("wtb", 1, 6000), line)
        self.assertFalse(any(talk.recipes.shout(link("Bob", wants=[{**self.WANT, "recipe": False}]), "Dion", 60.0 * i) for i in range(300)))

    def test_who_has_one_answers_the_ad_and_they_agree(self):
        """2026-12-30: "4128 - норм ціна" was the whole answer to an ad for a recipe, and the buyer made nothing of it."""
        for seed in range(40):
            seller, buyer = MarketTalk(random.Random(seed)), MarketTalk(random.Random(seed + 50))
            hunter, smith = link("Hunter", goods=[{**self.HAS, "for": ""}]), link("Smith", wants=[self.WANT])
            ad = next(t for i in range(300) if (t := buyer.shout(smith, 60.0 * i)))
            now = buyer.advertised["Smith"][2] + 1
            line = seller.whisper(hunter, "Smith", ad, now)
            sold, bought = seller.agreed(hunter, "Smith", now), None
            self.assertTrue(buyer.concerns(smith, "Hunter", line, now), line)
            for _ in range(8):
                answer = buyer.whisper(smith, "Hunter", line, now)
                bought = bought or buyer.agreed(smith, "Hunter", now)
                line = seller.whisper(hunter, "Smith", answer, now + 1) if answer else None
                sold = sold or seller.agreed(hunter, "Smith", now + 1)
                if not line:
                    break
                now += 2
            self.assertTrue(sold and bought, (seed, ad))

    def test_a_price_alone_is_about_the_one_thing_of_the_ad(self):
        buyer, smith = MarketTalk(random.Random(1)), link("Smith", wants=[self.WANT])
        self.assertFalse(buyer.concerns(smith, "Hunter", "5500 норм?", 0.0))
        next(t for i in range(300) if (t := buyer.shout(smith, 60.0 * i)))
        now = buyer.advertised["Smith"][2] + 1
        for text, about in (("5500 норм?", True), ("5.5к", True), ("я 25 рівень", False), ("буду за 5 хв", False), ("привіт", False)):
            self.assertEqual(buyer.concerns(smith, "Hunter", text, now), about, text)
        self.assertIsNotNone(buyer.whisper(smith, "Hunter", "5500 норм?", now))

    def test_the_news_waits_for_the_end_of_another_haggling(self):
        seller, hunter = MarketTalk(random.Random(3)), link("Hunter", goods=[self.HAS])
        seller.active = lambda *_: object()
        self.assertIsNone(seller.news(hunter, 100.0))
        del seller.active
        self.assertIsNotNone(seller.news(hunter, 200.0))

    def test_what_a_recipe_is_called(self):
        called = MarketTalk._called
        self.assertEqual(called({"item_id": 9, "name": "Recipe: High Grade Suede"}), "рецепт High Grade Suede")
        self.assertEqual(called({"item_id": 9, "name": "Recipe: Soulshot: S-Grade"})[:7], "рецепт ")
        for grade in "CBAS":  # no Ukrainian name: 2026-12-30 a TypeError here would have stopped the chat of all
            for shot in ("Soulshot", "Spiritshot", "Blessed Spiritshot"):
                self.assertIn(f"{grade}", called({"item_id": 9, "name": f"Recipe: {shot}: {grade}-Grade"}).upper().replace("РЕЦЕПТ", ""))

    def test_who_got_one_tells_the_buyer_and_they_agree(self):
        for seed in range(12):
            seller, buyer = MarketTalk(random.Random(seed)), MarketTalk(random.Random(seed + 50))
            hunter, smith = link("Hunter", goods=[self.HAS]), link("Smith", wants=[self.WANT])
            to, line = seller.news(hunter, 100.0)
            self.assertEqual(to, "Smith")
            self.assertIsNone(seller.news(hunter, 200.0))  # once
            now, sold, bought = 101.0, None, None
            for _ in range(8):
                answer = buyer.whisper(smith, "Hunter", line, now)
                bought = bought or buyer.agreed(smith, "Hunter", now)
                if not answer:
                    break
                line = seller.whisper(hunter, "Smith", answer, now + 1)
                sold = sold or seller.agreed(hunter, "Smith", now + 1)
                if not line:
                    break
                now += 2
            self.assertIsNotNone(sold, seed)
            self.assertIsNotNone(bought, seed)


class MissedShotsTest(unittest.TestCase):
    """2027-01-01: 53 of 59 buyers who followed an ad for shots found no store of who had written it."""

    def test_the_sellers_are_asked_one_after_the_other(self):
        want = {"item_id": SHOT, "name": "Soulshot: D-grade", "count": 1000, "bid": 12, "most": 16, "value": 13}
        buyer = link("Fighter", wants=[want], missed={"item_id": SHOT, "sellers": ["Smith", "Other"], "at": 100.0})
        talk = MarketTalk(random.Random(1))
        to, line = talk.asks_seller(buyer, 101.0)
        self.assertEqual(to, "Smith")
        self.assertTrue(line)
        self.assertIsNone(talk.asks_seller(buyer, 102.0))
        self.assertEqual(talk.asks_seller(buyer, 140.0)[0], "Other")
        self.assertIsNone(talk.asks_seller(buyer, 180.0))
        self.assertIsNone(MarketTalk(random.Random(1)).asks_seller(buyer, 400.0), "long ago")

    def test_who_told_of_them_last(self):
        where = WhereSold()
        for name, at in (("Old", 0.0), ("Smith", 1000.0), ("Other", 1100.0)):
            where.seen(SHOT, "Dion", at, name)
        self.assertEqual(where.heard(SHOT, 1200.0), ["Other", "Smith"])

    def test_no_store_in_the_ways_of_giran(self):
        self.assertTrue(no_store_zone(82400, 149400))
        self.assertTrue(no_store_zone(82800, 149000))
        self.assertFalse(no_store_zone(82300, 148600))


class DeskTest(CrafterCase):
    def crafter(self, *a, **kw):
        world = World()
        some = world.recipes
        world.recipes = lambda **asked: some(**asked) if asked else [SOULSHOT]
        return super().crafter(*a, world=world, **kw)

    def hears(self, desk, text, who="Smith"):
        desk.session.chat.append({"time": time.time() + 1, "own": False, "text": text, "name": who})
        desk.hear()

    def test_kept_for_who_asked(self):
        desk = self.crafter({RECIPE: 1}, known=False, level=0)
        desk.craft = None
        desk.stock.held_back = dict
        desk.stock.craft_level = lambda: 0
        self.assertNotIn("for", desk.goods()[0])
        self.hears(desk, "куплю рецепт сс д за 6к, Dion")
        order = desk.commissions.of(RECIPE)
        self.assertEqual((order.buyer, order.price, order.town), ("Smith", 6000, "Dion"))
        entry, = desk.goods()
        self.assertEqual((entry["for"], entry["ask"]), ("Smith", 6000))
        decision, = desk.plan()
        self.assertEqual((decision.path, decision.extra["talk"]), ("market_sell", False))  # who asked may never come
        self.assertIn(RECIPE, desk.gather.asked())

    def test_what_it_owes_is_not_for_the_store(self):
        desk = self.crafter({RECIPE: 5}, known=False, level=0)
        desk.craft = None
        desk.stock.held_back = dict
        desk.stock.craft_level = lambda: 0
        desk.plan()
        self.assertEqual([n for i, n, _ in desk.sell_items() if i == RECIPE], [5])
        desk.owed = lambda: {RECIPE: 3}
        self.assertEqual([n for i, n, _ in desk.sell_items() if i == RECIPE], [2])
        desk.owed = lambda: {RECIPE: 9}
        self.assertEqual([i for i, _, _ in desk.sell_items() if i == RECIPE], [])

    def test_the_store_closes_only_for_what_it_cannot_spare(self):
        desk = self.crafter({RECIPE: 5}, known=False, level=0)
        desk.shop.listed = [{"item_id": RECIPE, "count": 2, "price": 9}]
        desk.shop.sales = lambda _since=0.0: []
        for owed, over in (({}, False), ({RECIPE: 3}, False), ({RECIPE: 4}, True)):
            desk.owed = lambda o=owed: o
            self.assertEqual(desk.owes_of_store(), over, owed)

    def test_not_what_it_wants_itself(self):
        desk = self.crafter({}, known=False)
        self.assertIn(RECIPE, desk.craft.lacking())
        self.hears(desk, "куплю рецепт сс д за 6к, Dion")
        self.assertIsNone(desk.commissions.of(RECIPE))
        want = next(w for w in desk.wants() if w["item_id"] == RECIPE)
        self.assertTrue(want["recipe"])
        self.assertGreaterEqual(want["bid"], int(want["most"] * SHOT_RECIPE_BID))


if __name__ == "__main__":
    unittest.main()

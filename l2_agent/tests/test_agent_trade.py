"""
Agents that trade with each other over the chat only (``l2_agent.society.market_talk``): an ad, the haggling in
whispers, the way to the town the ad named, one deal both sides understand alike. No server: :mod:`tests.party_world`.

Run from ``l2_agent/``: ``python -m unittest tests.test_agent_trade``.
"""

import random
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent.knowledge import GRADED_SHOTS
from l2_agent.market.deal import OFF
from l2_agent.market.desk import MarketDesk
from l2_agent.market.places import MARKETS, nearest_market, town_in
from l2_agent.society.haggle import END, Haggle, numbers, parse_offer
from l2_agent.society.market_talk import MarketTalk
from l2_agent.society.router import skeleton
from tests.party_world import World

SKIN = 1867


def goods(ask=100, least=80, count=50):
    return {"item_id": SKIN, "name": "Animal Skin", "count": count, "ask": ask, "least": least, "value": 95}


def wants(bid=85, most=105, count=100):
    return {"item_id": SKIN, "name": "Animal Skin", "count": count, "bid": bid, "most": most, "value": 95}


class MarketEveningTest(unittest.TestCase):
    """A seller's ad finds its buyer."""

    def evening(self, seller, buyer, seed=1, at="town", minutes=20, adena=100_000, own_talk=False):
        with tempfile.TemporaryDirectory() as d:
            world = World(Path(d), [("Prodavets", 54, 25), ("Kupets", 1, 25), ("Inshyi", 7, 25)], seed, parties=False,
                          market_chat=True, own_talk=own_talk)
            world.market = {"Prodavets": {"goods": [seller]}, "Kupets": {"wants": [buyer]}}
            world.adena["Kupets"] = adena
            world.people["Kupets"]["at"] = at
            world.run(1.0, 1.0)
            world.society.market.shout_at = {"Prodavets": world.now, "Kupets": 1e12, "Inshyi": 1e12}
            world.run(minutes * 60.0, 4.0)
            return world

    def test_they_agree_meet_and_mean_the_same(self):
        done = 0
        for seed in range(12):
            world = self.evening(goods(), wants(), seed)
            for _, _, deal in world.deals:
                done += 1
                adena = next(i["count"] for side in deal.values() for i in side if i["item_id"] == 57)
                skins = next(i["count"] for side in deal.values() for i in side if i["item_id"] == SKIN)
                self.assertTrue(80 <= adena / skins <= 105, deal)
                self.assertLessEqual(skins, 50)
            self.assertEqual(world.offered, {}, f"one side came alone: {world.said}")
            self.assertEqual({s[1] for s in world.said} - {"Prodavets", "Kupets"}, set())
        self.assertGreaterEqual(done, 9)

    def test_no_deal_when_the_prices_do_not_meet(self):
        for seed in range(6):
            world = self.evening(goods(200, 180), wants(85, 105), seed)
            self.assertEqual((world.deals, world.offered), ([], {}))

    def test_a_poor_buyer_takes_what_it_can_pay(self):
        for seed in range(6):
            world = self.evening(goods(), wants(), seed, adena=2000)
            for _, _, deal in world.deals:
                self.assertLessEqual(next(i["count"] for side in deal.values() for i in side if i["item_id"] == 57), 2000)
            self.assertEqual(world.offered, {})

    def test_far_away_only_for_a_deal_worth_the_way(self):
        self.assertEqual(self.evening(goods(count=60), wants(count=20), at="Windy Hill").deals, [])
        self.assertTrue(any(self.evening(goods(count=500), wants(count=300), seed, at="Windy Hill").deals
                            for seed in range(4)))

    def test_an_ad_from_the_field_names_a_town_or_is_not_written(self):
        """2026-12-26: of 500 deals agreed on without a town 7 were done, the others never met."""
        def ad(**status):
            link = SimpleNamespace(name="Prodavets", talker=None, status={
                "market": {"goods": [goods(ask=100, count=500)], "wants": [], "town": ""}, "position": [18000, 140000, -3000],
                "party": [], **status})
            talk = MarketTalk(random.Random(2))
            talk.shout_at["Prodavets"] = 0.0
            return talk.shout(link, 100.0), talk.advertised.get("Prodavets")

        line, advertised = ad()
        self.assertTrue(line.endswith("Dion"), line)
        self.assertEqual(advertised[:2], ("wts", "Dion"))
        self.assertEqual(ad(party=[{"name": "X"}]), (None, None))
        self.assertEqual(ad(market={"goods": [goods(ask=100, count=10)], "town": ""}), (None, None))

    def test_shots_for_sale_are_told_at_once_and_again(self):
        """2026-12-27: two of 52 ads named shots, and the buyers went from town to town in vain."""
        shots = {"item_id": 1463, "name": "Soulshot: D-grade", "count": 3000, "ask": 11, "least": 9, "value": 11}
        link = SimpleNamespace(name="Gnom", talker=None, status={
            "market": {"goods": [goods(ask=100, count=500), shots], "wants": [], "town": "Gludin", "on_market": True}})
        talk = MarketTalk(random.Random(2))
        lines = [(t, line) for t in range(0, 3600, 30) if (line := talk.shout(link, float(t)))]
        told = [t for t, line in lines if "сс д" in line and line.endswith("Gludin")]
        self.assertEqual(told[0], 0)
        self.assertTrue(3 <= len(told) <= 7, told)
        self.assertIsNotNone(talk._shots_ad(link, 5000.0))
        shots["count"] += 500
        self.assertIsNone(talk._shots_ad(link, 5010.0))
        shots["count"] += 500
        self.assertIsNotNone(talk._shots_ad(link, 5020.0), "a new batch is told of at once")
        shots["count"] = 0
        self.assertIsNone(talk._shots_ad(link, 5030.0))
        shots["count"] = 2100
        self.assertIsNotNone(talk._shots_ad(link, 5040.0), "sold out, and a batch of the same size: news again")
        link.status["market"]["on_market"] = False
        self.assertIsNone(talk._shots_ad(link, 9000.0), "it is away: nobody would find it")
        link.status["market"]["on_market"] = True
        shots["count"] = 100
        self.assertIsNone(talk._shots_ad(link, 9000.0), "a handful waits its turn among the other goods")

    def test_who_is_out_of_shots_asks_for_them(self):
        """2026-12-28: 35 of 73 ended the hour without, nobody wrote a line about it, and a crafter kept 8763."""
        want = {"item_id": 1464, "name": "Soulshot: C-grade", "count": 2000, "bid": 15, "most": 22, "value": 18}
        link = SimpleNamespace(name="Voin", talker=None, status={
            "market": {"goods": [], "wants": [want], "town": ""}, "position": [116000, 76000, -2700], "party": [],
            "supplies": {"asks_for": 1464}})
        talk = MarketTalk(random.Random(2))
        line = talk.shout(link, 100.0)
        self.assertTrue(line.endswith("Hunters Village"), line)
        offer, = parse_offer(line)
        self.assertEqual((offer.side, offer.item_id), ("wtb", 1464))
        self.assertIsNone(talk._asks_for_shots(link, 130.0))
        self.assertIsNotNone(talk._asks_for_shots(link, 4000.0))
        link.status["party"] = [{"name": "X"}]
        self.assertIsNone(talk._asks_for_shots(link, 9000.0), "the party is asked")
        link.status.update(party=[], supplies={"asks_for": 0})
        self.assertIsNone(talk._asks_for_shots(link, 9000.0))

    def test_shots_of_every_grade_are_understood(self):
        """The ad for soulshots of B grade said "B-grade": nobody knew what was for sale."""
        kinds = {1463: "Soulshot", 2510: "Spiritshot", 3948: "Blessed Spiritshot"}
        names = {first + n: f"{kind}: {grade}-grade" for first, kind in kinds.items() for n, grade in enumerate("DCBAS")}
        self.assertEqual(set(names), GRADED_SHOTS)
        for item_id, name in names.items():
            link = SimpleNamespace(name="Gnom", talker=None, status={"market": {
                "goods": [{"item_id": item_id, "name": name, "count": 900, "ask": 60, "least": 50}], "town": "Giran", "on_market": True}})
            line = MarketTalk(random.Random(item_id)).shout(link, 0.0)
            self.assertEqual([(o.side, o.item_id) for o in parse_offer(line, names, lambda _i: 60)], [("wts", item_id)], line)

    def test_goods_sold_meanwhile_are_not_promised(self):
        """The seller's merchant took them while they haggled: it says so, no deal is opened."""
        for own in (goods(count=3), None):
            link = SimpleNamespace(name="Prodavets", talker=None,
                                   status={"market": {"goods": [goods()], "wants": [], "town": "Dion"}, "adena": 0})
            talk = MarketTalk(random.Random(2))
            self.assertTrue(talk.start(link, "Kupets", "wtb", SKIN, 20, None, 100.0))
            link.status["market"]["goods"] = [own] if own else []
            self.assertIn("нема", talk.whisper(link, "Kupets", "ок", 110.0))
            self.assertIsNone(talk.agreed(link, "Kupets", 111.0))
        self.assertIsNotNone(re.search(END, skeleton("відбій, вже нема")))

    def test_one_deal_at_a_time(self):
        """A buyer agreed with several sellers at once: each deal waited ten minutes for it, the later ones ran out."""
        link = SimpleNamespace(name="Prodavets", talker=None,
                               status={"market": {"goods": [goods(count=100)], "wants": [], "town": "Dion"}, "adena": 0})
        talk = MarketTalk(random.Random(2))
        for player in ("Kupets", "Druhyi"):
            self.assertTrue(talk.start(link, player, "wtb", SKIN, 20, None, 100.0))
        talk.whisper(link, "Kupets", "ок", 110.0)
        self.assertEqual(talk.agreed(link, "Kupets", 110.0)["kind"], "deal")
        refusal = talk.whisper(link, "Druhyi", "ок", 115.0)
        self.assertIsNotNone(OFF.search(refusal), "in words its side understands")
        self.assertIsNone(talk.agreed(link, "Druhyi", 115.0))
        self.assertEqual(talk.offers([link], "Tretii", "WTB шкури", 120.0), [])
        self.assertTrue(talk.whisper(link, "Tretii", "куплю шкури", 120.0))
        self.assertIsNone(talk.active("Prodavets", "Tretii", 120.0))
        talk.done("Prodavets", "Kupets")
        self.assertEqual(len(talk.offers([link], "Tretii", "WTB шкури", 130.0)), 1)
        link.status["directives"] = [{"kind": "deal", "args": {"player": "X"}}]  # one the model has begun itself
        self.assertEqual(talk.offers([link], "P4", "WTB шкури", 130.0), [])

    def test_the_talk_ends_with_own_talk_too(self):
        for seed in range(4):
            world = self.evening(goods(), wants(), seed, own_talk=True, minutes=30)
            self.assertLess(len(world.said), 40, world.said)


class HaggleBetweenTest(unittest.TestCase):
    """Two hagglers of any character end, and agree on the same count and price."""

    def test_same_words_same_deal(self):
        agreed = 0
        for seed in range(200):
            rng = random.Random(seed)
            traits = lambda: {k: rng.random() for k in ("agreeableness", "conscientiousness", "stability", "economy")}
            sells = Haggle(True, SKIN, "шкури", 50, rng.randint(90, 130), 80, traits(), rng, 95, 50)
            buys = Haggle(False, SKIN, "шкури", rng.randint(10, 80), rng.randint(60, 95), 105, traits(), rng, 95)
            line, who = buys.asks(), sells
            for _ in range(30):
                line = who.hear(line)
                if line is None:
                    break
                who = buys if who is sells else sells
            else:
                self.fail(f"seed {seed}: they never end")
            self.assertEqual(sells.status == "agreed", buys.status == "agreed", seed)
            if sells.status == "agreed":
                agreed += 1
                self.assertEqual((sells.count, sells.price), (buys.count, buys.price), seed)
        self.assertGreater(agreed, 120)

    def test_counts_and_prices_are_read_back(self):
        self.assertEqual(numbers("ок, 50 шт по 90. підходь, кину трейд", 95)[:2], (50, 90))
        self.assertEqual(numbers("домовились, 50 шт по 90, це 4.5к", 95)[:2], (50, 90))


class PlacesTest(unittest.TestCase):
    """The towns of the market."""

    def test_nearest_and_named(self):
        self.assertEqual(nearest_market(-81500, 150500)[0], "Gludin")
        self.assertEqual(nearest_market(18000, 145000)[0], "Dion")
        for town in MARKETS:
            self.assertEqual(town_in(skeleton(f"WTS шкури, нитки, пм, {town}")), town)
            self.assertEqual([o.item_id for o in parse_offer(f"WTS шкури, нитки, пм, {town}")], [SKIN, 1868])
        self.assertEqual(town_in(skeleton("WTS шкури, пм")), "")
        self.assertEqual(town_in(skeleton("куплю шкури, дам 500 адени")), "")
        self.assertEqual(town_in(skeleton("продам руну")), "")
        self.assertEqual(town_in(skeleton("WTS шкури, Аден")), "Aden")


class BargainTest(unittest.TestCase):
    """What a character wants in the stores it has looked into."""

    def desk(self, price, adena=10_000):
        desk = MarketDesk.__new__(MarketDesk)
        desk.session = SimpleNamespace(adena=adena, held=0, item_count=lambda _: desk.session.held)
        desk._paid = {}
        desk.wanting = {SKIN: wants()}
        desk.browser = SimpleNamespace(
            offers={7: (time.time(), [{"item_id": SKIN, "count": 500, "price": price}, {"item_id": 1, "count": 1, "price": 1}])},
            shops_near=lambda kind: [{"object_id": 7, "name": "Tetera"}], known=lambda *_: True)
        return desk

    def test_bought_at_its_price_and_not_with_all_its_adena(self):
        self.assertEqual(self.desk(100).bargains(), [("Tetera", SKIN, 40, 100)])
        self.assertEqual(self.desk(100, 1_000_000).bargains(), [("Tetera", SKIN, 100, 100)])
        self.assertEqual(self.desk(120).bargains(), [])
        self.assertEqual(self.desk(100, 10).bargains(), [])

    def shopping(self, stock, adena=10_000):
        """A desk that has ``adena``, before a store with ``stock`` skins at 100."""
        desk = self.desk(100, adena)
        desk.wanting[SKIN]["count"] = 1000
        goods_there = desk.browser.offers[7][1]
        goods_there[0]["count"] = stock

        def buy(_owner, wanted, _most):
            desk.session.held += wanted[SKIN]
            desk.session.adena -= 100 * wanted[SKIN]
            goods_there[0]["count"] -= wanted[SKIN]
            return dict(wanted)

        desk.session.shops = {7: {"name": "Tetera"}}
        desk.browser.buy, desk.prices, desk.gear, desk.craft = buy, SimpleNamespace(save=lambda: None), None, None
        return desk

    def test_one_purchase_a_visit_and_none_of_what_is_left_of_the_purse(self):
        desk = self.shopping(500)
        self.assertEqual(desk.buy_bargains(), 40)
        self.assertEqual((desk.bargains(), desk.buy_bargains()), ([], 0))
        desk.session.adena += 500  # it sold a trifle
        self.assertEqual(desk.bargains(), [])

    def test_more_once_the_purse_is_full_again_or_the_goods_are_used_up(self):
        desk = self.shopping(500)
        desk.buy_bargains()
        desk.session.adena = 30_000
        self.assertEqual(desk.bargains(), [("Tetera", SKIN, 96, 100)])
        desk = self.shopping(500)
        desk.buy_bargains()
        desk.session.held = 10
        self.assertEqual(desk.bargains(), [("Tetera", SKIN, 24, 100)])

    def test_another_store_fills_what_the_first_had_not(self):
        desk = self.shopping(5)
        self.assertEqual(desk.buy_bargains(), 5)
        desk.browser.offers[7][1][0]["count"] = 500
        self.assertEqual(desk.buy_bargains(), 35)
        self.assertEqual(desk.bargains(), [])


if __name__ == "__main__":
    unittest.main()

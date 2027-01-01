"""
What a player does with its enchant scrolls (:mod:`l2_agent.enchant.choice`, ``wish``, ``taste``, ``desk``) and what the market
makes of scrolls and enchanted pieces. The crowd of :mod:`l2_agent.testing.enchant_sim` keeps the personas apart.

Run from ``l2_agent/``: ``python -m unittest tests.test_enchant_choice``.
"""

import random
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from test_enchant import AM_D, C_SWORD, GLOVES, ITEMS, ROBE, SWORD, WP_D

from l2_agent.enchant import rules, worth
from l2_agent.enchant.choice import EnchantChoice
from l2_agent.enchant.desk import EnchantDesk
from l2_agent.enchant.taste import RiskTaste
from l2_agent.enchant.wish import ScrollWish
from l2_agent.gear import GearRater
from l2_agent.market.browse import ShopBrowser
from l2_agent.market.desk import MarketDesk
from l2_agent.market.prices import PriceBook
from l2_agent.market.stock import StockPolicy
from l2_agent.persona import Mood, Persona
from l2_agent.testing.enchant_sim import Table

WP_C = rules.PLAIN["C"][0]
ROWS = {**ITEMS, **{i: {"item_id": i, "name": f"scroll {i}", "type": "EtcItem", "crystal_type": None, "bodypart": None, "price": p,
                        "etcitem_type": k, "stats": None}
                    for i, p, k in ((WP_D, 50_000.0, "SCRL_ENCHANT_WP"), (WP_C, 110_000.0, "SCRL_ENCHANT_WP"),
                                    (AM_D, 6_000.0, "SCRL_ENCHANT_AM"))}}
PRICES = {SWORD: 2_000_000, GLOVES: 100_000, ROBE: 600_000, C_SWORD: 6_000_000, WP_D: 50_000, WP_C: 110_000, AM_D: 6_000}


def persona(**traits):
    p = Persona({t: 0.5 for t in ("extraversion", "agreeableness", "conscientiousness", "stability", "openness", "honesty", "risk")},
                {m: 0.5 for m in ("progress", "economy", "pvp", "status", "social", "teamplay", "exploration")})
    for name, value in traits.items():
        (p.traits if name in p.traits else p.motives)[name] = value
    return p


CAREFUL = {"risk": 0.1, "conscientiousness": 0.8}
GAMBLER = {"risk": 0.95, "conscientiousness": 0.2, "status": 0.95, "progress": 0.9}


class Player:
    """A character of level 24 with the entries (item id, plus, worn)."""

    def __init__(self, *entries, level=24, adena=0, seed="", **traits):
        items = [{"object_id": n, "item_id": i, "count": 1, "enchant": plus, "equipped": int(worn)}
                 for n, (i, plus, worn) in enumerate(entries, 1)]
        self.persona = persona(**traits)
        self.session = SimpleNamespace(
            char=SimpleNamespace(items=items, level=level, class_id=2, skills=[]), adena=adena, idle=lambda _s: None,
            knowledge=SimpleNamespace(item=ROWS.get, item_name=lambda i: ROWS[i]["name"], item_price=lambda i: PRICES.get(i, 0)),
            item_count=lambda i: sum(e["item_id"] == i for e in items), items_of=lambda i: [e for e in items if e["item_id"] == i])
        self.now = 1000.0
        self.taste = RiskTaste(self.persona, Mood(self.persona), clock=lambda: self.now, seed=seed)
        self.choice = EnchantChoice(self.session, GearRater(self.session), self.taste, lambda i: float(PRICES.get(i, 1000)))
        self.wish = ScrollWish(self.choice)

    def desk(self, rng, **more):
        return EnchantDesk(self.session, self.choice, Table(self.session, rng), self.wish, rng=random.Random(1), **more)


class Dice:
    """Rolls what it was told, the last one for ever."""

    def __init__(self, *rolls):
        self.rolls = list(rolls)

    def random(self):
        return self.rolls.pop(0) if len(self.rolls) > 1 else self.rolls[0]


class ChoiceTest(unittest.TestCase):
    """What is read, and how far."""

    def test_a_plus_costs_what_the_strength_costs(self):
        one = worth.of_pluses(ITEMS[SWORD], 1, 2_000_000, False)
        self.assertAlmostEqual(one, 2_000_000 * ((94 / 92) ** 1.6 - 1), delta=1)
        self.assertGreater(worth.of_pluses(ITEMS[SWORD], 4, 2e6, False) - worth.of_pluses(ITEMS[SWORD], 3, 2e6, False), 1.9 * one)
        self.assertEqual(worth.of_pluses(ITEMS[SWORD], 0, 2e6, False), 0.0)

    def test_the_safe_ones_are_read_and_the_careful_stop_there(self):
        bag = [(GLOVES, 0, True)] + [(AM_D, 0, False)] * 5
        player = Player(*bag, **CAREFUL)
        self.assertTrue(player.desk(Dice(0.0)).run("read"))
        self.assertEqual(player.session.char.items[0]["enchant"], 3)
        self.assertEqual(player.session.item_count(AM_D), 2)
        self.assertEqual(player.taste.raised, 3)

    def test_a_gambler_goes_on(self):
        seed = next(str(n) for n in range(50) if Player((SWORD, 0, True), seed=str(n), **GAMBLER).taste.gambles(1))
        player = Player((SWORD, 3, True), *[(WP_D, 0, False)] * 9, seed=seed, **GAMBLER)
        player.desk(Dice(0.0)).run("read")
        self.assertEqual(player.session.char.items[0]["enchant"], 3 + player.taste.over(True))
        self.assertGreaterEqual(player.taste.over(True), 4)

    def test_the_only_weapon_is_not_risked(self):
        scroll, entries = rules.SCROLLS[WP_D], [(SWORD, 3, True)]
        orderly = {**GAMBLER, "conscientiousness": 0.6}

        def dares(player):
            return player.choice.dares(scroll, player.session.char.items[0], ITEMS[SWORD], 3)

        self.assertFalse(dares(Player(*entries, **orderly)))
        self.assertTrue(dares(Player(*entries, (SWORD, 0, False), **orderly)))
        self.assertTrue(dares(Player(*entries, adena=3_000_000, **orderly)))
        self.assertTrue(dares(Player(*entries, **GAMBLER)))

    def test_after_a_break_it_leaves_it_for_a_day_or_goes_on_in_anger(self):
        said = []
        calm = Player((GLOVES, 3, True), (AM_D, 0, False), (AM_D, 0, False), risk=0.9, stability=0.9, status=1.0, extraversion=1.0)
        worn = []
        desk = calm.desk(Dice(0.99), wear=lambda: worn.append(1), say=said.append)
        self.assertFalse(desk.run("read"))
        self.assertEqual((calm.session.item_count(GLOVES), calm.session.item_count(AM_D), worn), (0, 1, [1]))
        self.assertEqual(len(said), 1)
        self.assertEqual(desk.options(True), [])
        self.assertTrue(calm.taste.resting())
        calm.now += 25 * 3600
        self.assertFalse(calm.taste.resting())
        hot = Player((GLOVES, 3, True), risk=0.9, stability=0.1)
        hot.taste.after("broken")
        self.assertTrue(hot.taste.angry)
        self.assertFalse(hot.taste.resting())

    def test_only_in_a_town_and_only_what_is_worth_it(self):
        player = Player((GLOVES, 0, True), (AM_D, 0, False))
        desk = player.desk(Dice(0.0))
        self.assertEqual(desk.options(False), [])
        self.assertEqual(desk.options(True)[0][0], ("enchant", "read"))
        trader = Player((SWORD, 0, True), (WP_D, 0, False), level=39, economy=0.95, progress=0.1, status=0.1)
        self.assertEqual(trader.desk(Dice(0.0)).options(True), [])  # the sword goes at 40, and the scroll has a price

    def test_the_rest_is_kept_over_a_restart(self):
        from l2_agent.store.files import file_record  # noqa: PLC0415

        with tempfile.TemporaryDirectory() as d:
            record = file_record(Path(d) / "x.json")
            RiskTaste(persona(stability=0.9), None, record, clock=lambda: 50.0).after("broken")
            again = RiskTaste(persona(), None, record, clock=lambda: 60.0)
            self.assertTrue(again.resting())
            self.assertEqual(again.broken, 1)


class WishTest(unittest.TestCase):
    """What is kept, sold and bought."""

    def test_kept_for_itself_and_for_the_next_grade(self):
        player = Player((GLOVES, 1, True), *[(AM_D, 0, False)] * 4, **CAREFUL)
        self.assertEqual(player.wish.keeps(), {AM_D: 2})
        soon = Player((SWORD, 3, True), (WP_C, 0, False), level=38, conscientiousness=0.9, stability=0.9)
        self.assertEqual(list(soon.wish.keeps()), [WP_C])
        self.assertEqual(Player((SWORD, 3, True), (WP_C, 0, False), level=24, **CAREFUL).wish.keeps(), {})

    def test_bought_for_less_than_they_bring(self):
        player = Player((GLOVES, 1, True), adena=200_000, **CAREFUL)
        count, most = player.wish.wants()[AM_D]
        self.assertEqual(count, 2)
        self.assertLessEqual(most, 1.2 * PRICES[AM_D])
        self.assertEqual(Player((GLOVES, 3, True), adena=200_000, **CAREFUL).wish.wants(), {})
        self.assertEqual(Player((GLOVES, 1, True), adena=100, **CAREFUL).wish.wants(), {})

    def test_the_bag_sells_the_others(self):
        stock = StockPolicy(ROWS.get)
        bag = [{"item_id": AM_D, "object_id": n, "count": 1} for n in range(3)] + [{"item_id": SWORD, "object_id": 9, "count": 1, "enchant": 4}]
        self.assertEqual([b.item_id for b in stock.batches(bag)], [SWORD])  # nobody told it what to do with scrolls
        stock.scrolls_kept = lambda: {AM_D: 1}
        out = stock.batches(bag)
        self.assertEqual([(b.item_id, b.kind, b.plus) for b in out], [(AM_D, "scroll", 0)] * 2 + [(SWORD, "gear", 4)])


class MarketTest(unittest.TestCase):
    """Scrolls and enchanted pieces among the players."""

    def book(self):
        book = PriceBook(SimpleNamespace(item_price=lambda i: PRICES.get(i, 0)), memory=1.0, gear=lambda i: i == SWORD)
        book.pluses = lambda i, plus: worth.paid(ITEMS[i], plus, book.value(i))
        return book

    def test_the_price_counts_the_pluses(self):
        book = self.book()
        plain, three, six = (book.value(SWORD, plus=n) for n in (0, 3, 6))
        self.assertLess(plain, three)
        self.assertLess(three + (three - plain), six)
        self.assertGreater(book.ask(SWORD, plus=6), six)

    def test_an_enchanted_piece_does_not_teach_the_price_of_the_plain_one(self):
        session = SimpleNamespace(shops={7: {"x": 0, "y": 0, "name": "Ann", "store": 1}}, position=(0, 0, 0), distance=lambda x, y: 0.0,
                                  send=lambda _p: None, wait_until=lambda f, _t: f(), store_list=None, adena=10**9)
        items = [{"item_id": SWORD, "object_id": n, "count": 1, "price": p, "enchant": e} for n, p, e in ((1, 5_000_000, 7), (2, 2_000_000, 0))]
        session.store_list = {"kind": "sell", "received": time.time() + 9, "store_id": 7, "items": items, "package": False}
        book = self.book()
        browser = ShopBrowser(session, lambda x, y: True, book)
        browser.look(7)
        self.assertEqual([r.price for r in book.seen[SWORD]], [2_000_000])
        self.assertEqual([i.get("plus") for i in browser.offers[7][1]], [7, None])
        sent = []
        session.transact = sent.append
        session.item_count = lambda _i: len(sent)
        self.assertEqual(browser.buy(7, {SWORD: 1}, {SWORD: 5_000_000}), {SWORD: 1})  # the dear one was chosen, and it alone
        self.assertEqual({r.price for r in book.seen[SWORD]}, {2_000_000})

    def test_three_scrolls_and_the_enchanted_sword_in_the_store(self):
        player = Player(*[(AM_D, 0, False)] * 3, (SWORD, 0, False), (SWORD, 4, False))
        desk = MarketDesk.__new__(MarketDesk)
        desk.session, put = player.session, []
        desk.session.settle_bag = lambda: None
        desk.shop = SimpleNamespace(slots=lambda _s: 8, open_sell=lambda order, title: put.append((order, title)) or True)
        desk._open_somewhere = lambda open_: open_()
        desk.open_sell([(AM_D, 1, 5), (AM_D, 1, 5), (SWORD, 1, 900, 4)], None or "x")
        self.assertEqual([oid for oid, _, _ in put[0][0]], [1, 2, 5])


if __name__ == "__main__":
    unittest.main()

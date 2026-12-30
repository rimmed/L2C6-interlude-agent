"""Tests of crystals as goods: what is broken for sale, what it asks, who buys them. No server."""

from __future__ import annotations

import dataclasses
import time
import unittest

from tests.test_crafter import BOOTS, CRYSTAL, ORE, SWORD, CrafterCase, World


class CrystalsForSaleTest(CrafterCase):
    def trade(self, bag=None, asked=0, **kw):
        desk = self.crafter(bag or {}, known=False, **kw)
        for who in range(asked):
            desk.demand.note(CRYSTAL, "asked", f"P{who}")
        return desk, desk.craft.crystals

    def test_a_request_in_the_chat_and_a_ring_broken_for_it(self):
        """2026-12-30: the request was not noted, and the crystals made for it were kept for shots to come."""
        desk = self.crafter({})
        trade = desk.craft.crystals
        self.assertIsNone(trade.piece())
        for n in range(4):
            desk.session.chat.append({"time": time.time() + 1 + n, "own": False, "text": "куплю кристали д, Gludin", "name": f"P{n}"})
            desk.hear()
        self.assertIsNotNone(trade.piece())
        self.assertEqual(self.crafter({CRYSTAL: 38}).goods(), [])  # nobody looks for them: kept for the shots
        desk.session.char.items.append({"item_id": CRYSTAL, "count": 38, "object_id": 77})
        self.assertGreater(trade.for_sale(CRYSTAL), 20)
        self.assertIsNone(trade.piece())
        goods, = desk.goods()
        self.assertGreaterEqual(goods["least"], 25080 / 38)  # not under what a new one costs
        self.assertIn("market_sell", {d.path for d in desk.plan() if d.batch.item_id == CRYSTAL})

    def test_a_scale_mail_keeps_no_crystals_from_the_summoners(self):
        """Five of them take 200: the dwarf in the game had 100, wanted another ring and sold none."""
        desk = self.crafter({CRYSTAL: 100})
        mail = dataclasses.replace(desk.craft.finals()[0], id=98, product_id=SWORD, ingredients=((CRYSTAL, 40),))
        finals = desk.craft.finals()
        desk.craft.finals = lambda: [*finals, mail]
        self.assertLessEqual(desk.craft.small_batch(CRYSTAL), 20)

    def test_what_the_merchant_would_get_is_broken(self):
        desk, trade = self.trade({BOOTS: 1})
        self.assertEqual([i["item_id"] for i in trade.to_break({BOOTS})], [BOOTS])
        self.assertEqual(trade.to_break(set()), [])  # it sells whole
        self.assertEqual(self.trade({BOOTS: 1}, crystallize=0)[1].to_break({BOOTS}), [])

    def test_a_merchants_piece_only_when_somebody_looks_for_crystals(self):
        self.assertIsNone(self.trade()[1].piece())
        desk, trade = self.trade(asked=4, world=World())
        ask = trade.ask(CRYSTAL)
        self.assertTrue(650 * 1.1 <= ask <= 650 * 1.25, ask)
        item_id, price, gain = trade.piece()
        self.assertEqual((item_id, price), (BOOTS, 25080))
        self.assertGreater(gain, 0)
        self.assertGreater(ask * 38, price * 1.08)
        self.assertIsNone(self.trade(asked=4, adena=30_000)[1].piece())
        self.assertIsNone(self.trade({CRYSTAL: 50}, asked=4)[1].piece())  # enough for sale

    def test_crystals_are_offered_not_given_to_the_merchant(self):
        desk, _ = self.trade({CRYSTAL: 38})
        goods, = desk.goods()
        self.assertEqual((goods["item_id"], goods["count"]), (CRYSTAL, 38))
        for _ in range(20):
            decision, = desk.plan()
            self.assertNotIn("npc_sell", decision.scores)
            self.assertEqual(decision.path, "market_sell")
        self.assertGreaterEqual(decision.price, 715)

    def test_who_needs_them_for_shots_keeps_them(self):
        self.assertEqual(self.crafter({CRYSTAL: 15, ORE: 60}).goods(), [])

    def test_a_summoner_pays_what_the_crafter_asks_and_says_so(self):
        _, trade = self.trade()
        summoner = self.crafter({}, known=False, level=0, crystallize=0)
        want, = (w for w in summoner.wants(lacks={CRYSTAL: 20}) if w["item_id"] == CRYSTAL)
        self.assertGreaterEqual(want["most"], trade.ask(CRYSTAL))
        self.assertTrue(want["craft"])

    def test_players_pieces_as_well(self):
        _, trade = self.trade(asked=4)
        self.assertTrue(20900 * 0.5 < trade.scrap_worth(BOOTS) < 20900 * 1.2, trade.scrap_worth(BOOTS))
        self.assertEqual(trade.scrap_worth(SWORD), 0)  # more crystals than it sells


if __name__ == "__main__":
    unittest.main()

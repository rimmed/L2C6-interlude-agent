"""
The scrolls of the Merchant of Mammon (:mod:`l2_agent.enchant.mammon`): prices against the datapack, what is bought, saved for,
kept and asked of others.

Run from ``l2_agent/``: ``python -m unittest tests.test_enchant_mammon``.
"""

import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent.enchant import rules
from l2_agent.enchant.mammon import ANCIENT_ADENA, BLANK_SCROLL, PRICES, MammonWish
from l2_agent.signs.mammon import MammonShop

DATA = Path(__file__).parents[2] / "L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data"
WP_D, AM_D = rules.PLAIN["D"]


def wish(worth, aa=0, blanks=0, adena=10_000_000):
    bag = {ANCIENT_ADENA: aa, BLANK_SCROLL: blanks}
    session = SimpleNamespace(bag=bag, item_count=lambda i: bag.get(i, 0), adena=adena,
                              knowledge=SimpleNamespace(item_price=lambda i: 500))
    return MammonWish(session, lambda i: worth.get(i, 0.0))


class MammonWishTest(unittest.TestCase):
    def test_prices_are_the_servers(self):
        theirs = {}
        for item in ET.parse(DATA / "multisell/311132501.xml").getroot().iter("item"):
            paid = {int(i.get("id")): int(i.get("count")) for i in item.iter("ingredient")}
            if BLANK_SCROLL in paid:
                theirs[int(item.find("production").get("id"))] = paid[ANCIENT_ADENA], paid[BLANK_SCROLL]
        self.assertEqual(theirs, PRICES)
        self.assertTrue(PRICES.keys() <= rules.SCROLLS.keys())

    def test_buys_only_what_is_worth_it(self):
        self.assertEqual(wish({AM_D: 8000}, 100_000, 200).buys(), [])  # 6000 and 12 Blank Scrolls at 250
        self.assertEqual(wish({AM_D: 12_000, WP_D: 200_000}, 100_000, 200).buys(), [WP_D, AM_D])
        self.assertEqual(wish({AM_D: 12_000}, 5000, 200).buys(), [])

    def test_saves_for_what_is_in_reach(self):
        worth = {AM_D: 12_000, WP_D: 200_000}
        self.assertEqual(wish(worth, 15_000, 30).saves(), 50_000)
        self.assertEqual(wish(worth, 3_000, 5).saves(), 6_000)
        self.assertEqual(wish(worth, 15_000, 0).saves(), 0)
        self.assertEqual(wish({}, 15_000, 30).saves(), 0)

    def test_blank_scrolls_kept_sold_or_asked_for(self):
        self.assertEqual(wish({AM_D: 12_000}, 0, 60).keeps(), {BLANK_SCROLL: 12})
        self.assertEqual(wish({}, 0, 60).keeps(), {})
        count, most = wish({AM_D: 12_000}, 9000, 4).wants()[BLANK_SCROLL]
        self.assertEqual((count, most), (8, 500))
        self.assertEqual(wish({AM_D: 12_000}, 1000, 4).wants(), {})

    def test_the_shop_buys_until_nothing_is_wanted(self):
        w = wish({AM_D: 12_000}, 20_000, 60)
        shop = MammonShop(w.session, mock.MagicMock(), None, mock.MagicMock())
        shop.wish = w

        def exchange(_npc, item, link):
            aa, blanks = PRICES[item]
            w.session.bag[ANCIENT_ADENA] -= aa
            w.session.bag[BLANK_SCROLL] -= blanks
            return True

        shop.trader.exchange.side_effect = exchange
        self.assertEqual(shop.buy_all(), 3)
        self.assertEqual(w.session.bag, {ANCIENT_ADENA: 2000, BLANK_SCROLL: 24})


if __name__ == "__main__":
    unittest.main()

"""
The offline store without a server: what is worth one at the end of a session, leaving with it, coming back.

Run from ``l2_agent/``: ``python -m unittest tests.test_offline``.
"""

import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent.craft.service import QUEUE
from l2_agent.market.disposition import LootDisposition, MarketView
from l2_agent.market.journal import MarketLog
from l2_agent.market.offline import OfflineShop, jobs_for
from l2_agent.market.prices import PriceBook
from l2_agent.market.stock import Batch
from l2_agent.mind.directives import parse_command
from l2_agent.store import file_record
from tests.test_market import Items, persona


class FakeSession:
    """The bag, the adena and the logout of a session."""

    def __init__(self, bag: dict[int, int], let_go: bool = True):
        self.bag = dict(bag)
        self.let_go = let_go
        self.left = False
        self.position = (-81000.0, 150000.0, -3040.0)
        self.conn = SimpleNamespace(character_name="Borvik")

    def item_count(self, item_id):
        return self.bag.get(item_id, 0)

    @property
    def adena(self):
        return self.bag.get(57, 0)

    def leave(self):
        self.left = self.let_go
        return self.let_go


class FakeShop:
    """The own store as far as OfflineShop sees it."""

    def __init__(self):
        self.listed = []
        self.closed = False
        self.refusal = ""

    def close(self):
        self.closed = True
        return True


class FakeDesk:
    """What OfflineShop uses of the MarketDesk."""

    def __init__(self, session, root: Path, goods=None, opens=True):
        self.session, self.shop, self.opens = session, FakeShop(), opens
        self.prices = PriceBook(Items())
        self.log = MarketLog("Borvik", root)
        self.goods = goods if goods is not None else [(1868, 10, 120)]
        self.opened = None

    def shelved(self, listed, hours, sold):
        self.shelf = (hours, sold)
        for item in listed:
            self.prices.on_shelf(item["item_id"], hours, item["item_id"] in sold)

    def plan(self, write=False, offline=False):
        self.planned_offline = offline
        return []

    def sell_items(self):
        return self.goods

    def market_spot(self):
        return (0, 0)

    def open_sell(self, items, title):
        if not self.opens or not items:
            return False
        self.opened = ("sell", items)
        self.shop.listed = [{"item_id": i, "object_id": 100 + i, "count": n, "price": p} for i, n, p in items]
        return True

    def open_buy(self, wanted, title):
        self.opened = ("buy", wanted)
        self.shop.listed = [{"item_id": i, "count": n, "price": p} for i, n, p in wanted]
        return True


class OfflineDecisionTest(unittest.TestCase):
    """At the end of a session there is no time to sit in a store, but an offline store costs none."""

    def test_offline_store_at_the_end_of_the_session(self):
        traits, motives = persona(economy=0.8)
        disposition = LootDisposition(PriceBook(Items()), traits, motives, random.Random(1))
        batch = Batch(1804, 2, 3, "Recipe", "recipe", 0.0)
        late = disposition.decide(batch, MarketView(True, 0, 5, 1000))
        self.assertNotIn("market_sell", late.scores)
        offline = disposition.decide(batch, MarketView(True, 0, 5, 1000, offline=True))
        self.assertEqual(offline.path, "market_sell")
        self.assertEqual(offline.minutes["market_sell"], 0.0)


class ShotRecipeTest(unittest.TestCase):
    """The recipe of a shot is for a dwarf who lacks it, not for the merchant nor the warehouse."""

    def test_it_is_put_up_for_sale(self):
        for economy in (0.2, 0.8):
            traits, motives = persona(economy=economy)
            disposition = LootDisposition(PriceBook(Items()), traits, motives, random.Random(1))
            got = disposition.decide(Batch(1804, 2, 1, "Recipe: Soulshot", "recipe", 0.05), MarketView(True, 0, 60, 50))
            self.assertEqual((got.path, set(got.scores) & {"npc_sell", "keep"}), ("market_sell", set()))
            mine = disposition.decide(Batch(1804, 2, 1, "Recipe: Soulshot", "recipe", 0.7), MarketView(True, 0, 60, 50))
            self.assertIn("keep", mine.scores)
            other = disposition.decide(Batch(1868, 2, 1, "Recipe: Boots", "recipe", 0.05), MarketView(True, 0, 60, 50))
            self.assertNotEqual(other.path, "market_sell")


class OfflineShopTest(unittest.TestCase):
    """Leaving with a store, the server keeping the character, coming back."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        self.path = self.root / "offline" / "Borvik.json"

    def tearDown(self):
        self.dir.cleanup()

    def test_leave_and_come_back(self):
        s = FakeSession({57: 1000, 1868: 16})
        desk = FakeDesk(s, self.root)
        shop = OfflineShop(desk, file_record(self.path))
        self.assertTrue(shop.wanted())
        self.assertTrue(desk.planned_offline)
        self.assertTrue(shop.leave())
        self.assertTrue(s.left)
        self.assertEqual(desk.opened, ("sell", [(1868, 10, 120)]))
        self.assertEqual(shop.left["bag"], {"1868": 16})
        # away: 7 sold at 120
        back = FakeSession({57: 1000 + 7 * 120, 1868: 9})
        desk.session = back
        got = shop.back()
        self.assertEqual(got["deals"], [{"item_id": 1868, "count": 7, "price": 120}])
        self.assertEqual(got["adena"], 840)
        self.assertIsNone(shop.left)
        self.assertAlmostEqual(desk.prices.market(1868, ("deal",)), 120)
        kinds = [line["kind"] for line in desk.log.read()]
        self.assertEqual(kinds, ["offline_leave", "offline_back"])
        self.assertIsNone(shop.back())  # once

    def test_buy_store_counts_what_came(self):
        s = FakeSession({57: 5000, 1870: 0})
        desk = FakeDesk(s, self.root)
        shop = OfflineShop(desk, file_record(self.path))
        self.assertTrue(shop.leave("buy", [(1870, 20, 150)]))
        desk.session = FakeSession({57: 5000 - 30 * 150, 1870: 30})  # more than asked: counted up to the order
        got = shop.back()
        self.assertEqual(got["deals"], [{"item_id": 1870, "count": 20, "price": 150}])

    def test_kept_in_the_game(self):
        s = FakeSession({57: 1000, 1868: 16}, let_go=False)
        desk = FakeDesk(s, self.root)
        shop = OfflineShop(desk, file_record(self.path))
        self.assertFalse(shop.leave())
        self.assertTrue(desk.shop.closed)
        self.assertIsNone(shop.left)

    def test_nothing_to_put_up(self):
        desk = FakeDesk(FakeSession({57: 10}), self.root, goods=[])
        shop = OfflineShop(desk, file_record(self.path))
        self.assertFalse(shop.wanted())
        self.assertFalse(shop.leave())
        self.assertIsNone(shop.left)

    def test_a_crafter_with_nothing_to_sell_works_for_others(self):
        desk = FakeDesk(FakeSession({57: 1000}), self.root, goods=[])
        stays = []
        desk.craft_shop = FakeShop()
        desk.service = SimpleNamespace(offers=lambda: [1], stayed=lambda seconds, jobs: stays.append(len(jobs)))

        def open_service():
            desk.craft_shop.listed = [{"recipe_id": 31, "item_id": 40, "price": 500}, {"recipe_id": 20, "item_id": 1463, "price": 300}]
            return True

        desk.open_service = open_service
        shop = OfflineShop(desk, file_record(self.path))
        self.assertFalse(shop.wanted())  # not without the switch
        shop.crafts = True
        self.assertTrue(shop.wanted())
        self.assertTrue(shop.leave())
        self.assertEqual(shop.left["kind"], "craft")
        desk.session = FakeSession({57: 1800})
        got = shop.back()
        self.assertEqual((got["store"], got["adena"], got["deals"], stays), ("craft", 800, [], [2]))
        desk.goods = [(1868, 10, 120)]
        self.assertTrue(shop.leave())
        self.assertEqual(shop.left["kind"], "sell")  # its goods come first


class JobsTest(unittest.TestCase):
    """How many worked with a crafter while it was away, by the fees."""

    def test_the_fewest_jobs_that_bring_the_adena(self):
        fees = [12_000, 4000, 250, 900]
        for earned, jobs in ((0, 0), (-5, 0), (250, 1), (12_000, 1), (1150, 2), (3000, QUEUE), (750, QUEUE)):
            self.assertEqual(jobs_for(earned, fees), jobs, earned)
        self.assertEqual(jobs_for(3000, [250]), QUEUE)  # one recipe on the list, many customers


class OfflineCommandTest(unittest.TestCase):
    """The mind's offline_shop command."""

    def test_command(self):
        self.assertEqual(parse_command({"kind": "offline_shop", "why": "t"}).kind, "offline_shop")
        parse_command({"kind": "offline_shop", "args": {"kind": "buy", "items": [{"item_id": 1868, "count": 5,
                                                                                  "price": 80}]}, "why": "t"})
        with self.assertRaises(ValueError):  # CommandError (a module reloaded by another test is another class)
            parse_command({"kind": "offline_shop", "args": {"kind": 3}, "why": "t"})


if __name__ == "__main__":
    unittest.main()

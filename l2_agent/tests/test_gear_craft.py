"""
Making gear out of parts (:mod:`l2_agent.craft.bill`, :mod:`l2_agent.craft.planner`), at the prices of the game. No
server.

Run from ``l2_agent/``: ``python -m unittest tests.test_gear_craft``.
"""

import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent.character import Character
from l2_agent.craft import Bill, Recipe, Step, Stockroom, Workshop
from l2_agent.craft.planner import GOODS_MOST
from l2_agent.craft.workshop import Made
from l2_agent.society.market_talk import MarketTalk
from l2_agent.store import file_record
from tests import test_crafter
from tests.test_crafter import CRYSTAL, RECIPE, SOULSHOT, CrafterCase, World, _row

DEVOTION, ENCHANTED, CHAIN, GOLD_CHAIN, MOLD, HEMP, COKES = 910, 911, 1899, 1900, 1886, 1878, 1879
STEM, VARNISH, COAL, CHARCOAL, SILVER, GEMSTONE = 1864, 1865, 1870, 1871, 1873, 2130
ITEMS = {**test_crafter.ITEMS, **{r["item_id"]: r for r in (
    _row(DEVOTION, "Necklace of Devotion", "Armor", price=35900, grade="D", crystals=65, bodypart="neck"),
    _row(ENCHANTED, "Enchanted Necklace", "Armor", price=56800, grade="D", crystals=103, bodypart="neck"),
    *(_row(i, name, etc="MATERIAL", price=price) for i, name, price in (
        (CHAIN, "Necklace of Devotion Chain", 1280), (GOLD_CHAIN, "Enchanted Necklace Chain", 1828),
        (MOLD, "Silver Mold", 13500), (HEMP, "Braided Hemp", 500), (COKES, "Cokes", 1200), (STEM, "Stem", 100),
        (VARNISH, "Varnish", 200), (COAL, "Coal", 200), (CHARCOAL, "Charcoal", 200), (SILVER, "Silver Nugget", 500),
        (GEMSTONE, "Gemstone D", 1000))))}}


def _recipe(number, product, mp, *ingredients, level=2):
    return {"id": number, "item_id": 9000 + number, "name": f"mk_{product}", "level": level, "dwarven": True,
            "success_rate": 100, "product_id": product, "product_count": 1, "mp": mp, "hp": 0,
            "ingredients": [{"item_id": i, "count": n} for i, n in ingredients]}


RECIPES = {r["id"]: r for r in (
    SOULSHOT, _recipe(28, HEMP, 10, (STEM, 5), level=1), _recipe(29, COKES, 10, (COAL, 3), (CHARCOAL, 3), level=1),
    _recipe(34, MOLD, 20, (HEMP, 5), (COKES, 5), (SILVER, 10)),
    _recipe(44, DEVOTION, 84, (CHAIN, 4), (MOLD, 1), (HEMP, 15), (VARNISH, 3), (GEMSTONE, 2)),
    _recipe(45, ENCHANTED, 96, (GOLD_CHAIN, 5), (MOLD, 1), (HEMP, 15), (VARNISH, 3), (CRYSTAL, 18), (GEMSTONE, 3)))}
PARTS = {28, 29, 34}
#: what one Necklace of Devotion takes of players' goods
GOODS = {CHAIN: 4, STEM: 100, COAL: 15, CHARCOAL: 15, SILVER: 10, VARNISH: 3}


class JewelWorld(World):
    def __init__(self, gear=True):
        super().__init__(gear=gear)
        self.sells.append(GEMSTONE)

    def item(self, item_id):
        return ITEMS.get(item_id)

    def item_name(self, item_id):
        return ITEMS[item_id]["name"]

    def item_price(self, item_id):
        return int(ITEMS[item_id]["price"]) if item_id in ITEMS else 0

    def recipes(self, ids=None, item_ids=None, products=None):
        return [r for r in RECIPES.values() if r["id"] in (ids or ()) or r["item_id"] in (item_ids or ())
                or r["product_id"] in (products or ())]


class GearCase(CrafterCase):
    def smith(self, bag, book=(44, *PARTS), **kwargs):
        desk = self.crafter(bag, world=kwargs.pop("world", None) or JewelWorld(), **kwargs)
        desk.session.recipe_books = {True: set(book)}
        return desk


class BillTest(unittest.TestCase):
    def bill(self, bag, runs=1, book=PARTS):
        recipes = {r["product_id"]: Recipe.of(r) for r in RECIPES.values() if r["id"] in book}
        return Bill.of(Recipe.of(RECIPES[44]), runs, recipes.get, lambda i: bag.get(i, 0))

    def steps(self, bill):
        return [(s.recipe.product_id, s.runs) for s in bill.steps]

    def test_down_to_the_raw_materials(self):
        bill = self.bill({})
        self.assertEqual(bill.lacks, {**GOODS, GEMSTONE: 2})
        self.assertEqual(self.steps(bill), [(HEMP, 20), (COKES, 5), (MOLD, 1), (DEVOTION, 1)])
        self.assertEqual((bill.mp, bill.taken), (354, {}))
        self.assertEqual(bill.parts, {HEMP: 20, COKES: 5, MOLD: 1})

    def test_the_bag_first(self):
        bill = self.bill({MOLD: 1, HEMP: 10, STEM: 7})
        self.assertEqual(bill.lacks, {CHAIN: 4, STEM: 18, VARNISH: 3, GEMSTONE: 2})
        self.assertEqual(bill.taken, {MOLD: 1, HEMP: 10, STEM: 7})
        self.assertEqual(self.steps(bill), [(HEMP, 5), (DEVOTION, 1)])

    def test_a_part_comes_before_what_it_goes_into(self):
        # the hemp of the bag is enough for the mold, not for the necklace: it is made after the mold was looked at
        self.assertEqual(self.steps(self.bill({HEMP: 5})), [(HEMP, 15), (COKES, 5), (MOLD, 1), (DEVOTION, 1)])

    def test_a_part_without_a_recipe_is_got(self):
        bill = self.bill({}, book={28})
        self.assertEqual(bill.lacks, {CHAIN: 4, MOLD: 1, STEM: 75, VARNISH: 3, GEMSTONE: 2})

    def test_what_a_run_makes_over_stays_for_the_next_part(self):
        cord = Recipe(1, 2, "cord", 1, True, 100, HEMP, 20, 10, 0, ((STEM, 25),))
        bill = Bill.of(Recipe.of(RECIPES[44]), 1, {HEMP: cord, MOLD: Recipe.of(RECIPES[34])}.get)
        self.assertEqual(bill.lacks[STEM], 25)  # 5 for the mold, 15 for the necklace: one run
        self.assertEqual(bill.taken, {})


class GearOrderTest(GearCase):
    def test_a_necklace_from_the_bag(self):
        craft = self.smith(GOODS).craft
        order = craft.order()
        self.assertEqual((order.recipe.product_id, order.runs, order.buy), (DEVOTION, 1, {GEMSTONE: 2}))
        self.assertLess(order.cost, order.price)
        self.assertLess(order.price, 35900 * 0.75)  # what players pay, not the merchant's price
        self.assertIsNone(craft.ready(order))  # the gemstones are not there yet
        done = self.smith({**GOODS, GEMSTONE: 2}).craft
        self.assertEqual(done.ready(done.order()).steps[-1].runs, 1)

    def test_nothing_without_the_goods(self):
        self.assertIsNone(self.smith({}).craft.order())

    def test_parts_are_not_for_sale(self):
        desk = self.smith({**GOODS, HEMP: 30, DEVOTION: 1})
        self.assertEqual(desk.craft.products(), {DEVOTION})
        self.assertEqual({g["item_id"] for g in desk.goods()}, {DEVOTION})
        self.assertGreaterEqual(desk.goods()[0]["least"], desk.craft.least(DEVOTION))

    def test_its_own_work_is_not_broken_for_crystals(self):
        craft = self.smith({ENCHANTED: 1}, book=(45, *PARTS)).craft
        self.assertEqual(craft.spare("D"), [])

    def test_a_full_shelf(self):
        self.assertIsNone(self.smith({**GOODS, DEVOTION: 2}).craft.order())


class GearWantsTest(GearCase):
    def goods(self, craft):
        """What it buys but the recipe of the shots."""
        return {i: w for i, w in craft.wants().items() if i != RECIPE}

    def test_what_it_buys_of_players(self):
        craft = self.smith({STEM: 40}).craft
        wants = self.goods(craft)
        self.assertEqual({i: n for i, (n, _) in wants.items()}, {**GOODS, STEM: 60})
        for item_id, (_, most) in wants.items():
            price = ITEMS[item_id]["price"]
            self.assertGreater(most, 0.6 * price)  # more than the merchant's half
            self.assertLess(most, 0.86 * price)
        paid = sum(most * GOODS[i] for i, (_, most) in wants.items()) + 2 * 1200
        self.assertLess(paid, craft.price(DEVOTION))

    def test_more_than_their_worth_when_the_piece_pays_for_it(self):
        """2026-12-30: 33 dwarves offered 87 % of the reference price, the stores asked 104-110 %: nobody made anything."""
        desk = self.smith({})
        usual = self.goods(desk.craft)
        for who in "abc":
            desk.prices.see(DEVOTION, 33000, "deal", who)
        more = self.goods(desk.craft)
        for item_id in usual:
            self.assertGreater(more[item_id][1], usual[item_id][1])
            self.assertLessEqual(more[item_id][1], desk.craft._worth(item_id) * GOODS_MOST)
        paid = sum(more[i][1] * n for i, n in GOODS.items()) + 2 * 1200
        self.assertLess(paid, desk.craft.price(DEVOTION))

    def test_no_goods_for_what_it_would_not_make(self):
        for interest in (0.1, 0.3, 0.6, 1.0):  # 2026-12-30: next to nobody about could wear the necklace
            empty, full = self.smith({}), self.smith({**GOODS, GEMSTONE: 2})
            empty.craft.interest = full.craft.interest = lambda _i, much=interest: much
            self.assertEqual(empty.craft.next_gear() is not None, full.craft.order() is not None, interest)
            if interest == 0.1:
                self.assertIsNone(empty.craft.next_gear())

    def test_first_what_it_can_get_the_goods_for(self):
        desk = self.smith({}, book=(44, 45, *PARTS))
        first = desk.craft.next_gear()[0].product_id
        other = {DEVOTION: ENCHANTED, ENCHANTED: DEVOTION}[first]
        chain = {DEVOTION: CHAIN, ENCHANTED: GOLD_CHAIN}[other]
        desk.prices.see(chain, ITEMS[chain]["price"] // 2, "ask", "Seller")
        craft = desk.craft
        self.assertTrue(craft._to_be_had(chain, 5, 1.0))
        self.assertFalse(craft._to_be_had({CHAIN: GOLD_CHAIN, GOLD_CHAIN: CHAIN}[chain], 5, 1.0))
        rest = [i for i in GOODS if i not in (CHAIN, GOLD_CHAIN)]
        craft.session.char.items += [{"item_id": i, "count": 1000, "object_id": 900 + i} for i in rest]
        self.assertEqual(craft.next_gear()[0].product_id, other)

    def test_crystals_for_the_dearer_one(self):
        wants = self.smith({}, book=(45, *PARTS)).craft.wants()
        self.assertEqual((wants[CRYSTAL][0], wants[GOLD_CHAIN][0]), (18, 5))
        self.assertNotIn(GEMSTONE, wants)  # the merchant has them

    def test_nobody_buys_it(self):
        desk = self.smith({})
        for who in "abc":  # the players give less than the goods bring at a merchant's
            desk.prices.see(DEVOTION, 12000, "deal", who)
        self.assertEqual(self.goods(desk.craft), {})

    def test_nothing_more_with_a_full_shelf(self):
        self.assertEqual(self.goods(self.smith({DEVOTION: 2}).craft), {})

    def test_the_desk_asks_for_them(self):
        wants = {w["item_id"]: w for w in self.smith({}).wants()}
        self.assertEqual(set(wants), {*GOODS, RECIPE})
        self.assertLessEqual(wants[STEM]["bid"], wants[STEM]["most"])


class BuyStoreTest(GearCase):
    def test_what_the_store_buys(self):
        desk = self.smith({})
        items = desk.buy_items()
        self.assertEqual(len(items), 4)  # the slots of the server for who is no dwarf
        self.assertEqual(items[0][:2], (STEM, 100))
        for item_id, _, price in items:
            self.assertGreater(price, ITEMS[item_id]["price"] / 2)  # more than the merchant
            self.assertLessEqual(price, desk.craft.gear_goods()[item_id][1])

    def test_no_more_than_the_purse(self):
        items = self.smith({}, adena=5000).buy_items()
        self.assertLessEqual(sum(n * p for _, n, p in items), 2000)
        self.assertEqual(self.crafter({}).buy_items(), [])  # shots only: crystals come from gear

    def test_what_was_bought_is_a_price_it_knows(self):
        desk = self.smith({})
        desk.open_buy = lambda *_: True
        desk.shop.sit = lambda *_: [{"item_id": STEM, "count": 60, "side": "bought"}]
        self.assertTrue(desk.market_buy([(STEM, 100, 70)]))
        self.assertAlmostEqual(desk.prices.market(STEM), 70, places=3)

    def test_the_ad(self):
        talk = MarketTalk(random.Random(1))
        view = {"goods": [], "wants": self.smith({}).wants(), "town": "Gludin", "on_market": True}
        link, ads = SimpleNamespace(name="Gnom", talker=None, status={"market": view, "adena": 500_000}), set()
        for n in range(1, 60):
            talk.shout_at["Gnom"] = 0.0
            ads.add(talk.shout(link, float(n)) or "")
        self.assertTrue([ad for ad in ads if "стебла" in ad and ad.endswith(", Gludin")])
        self.assertFalse([ad for ad in ads if "Soulshot" in ad or "Grade" in ad])


class StockroomTest(GearCase):
    def test_remembers(self):
        with tempfile.TemporaryDirectory() as d:
            path, trader = Path(d) / "a.json", SimpleNamespace()
            room = Stockroom(trader, None, file_record(path))
            self.assertIs(trader.stockroom, room)
            room.moved(STEM, 100)
            room.moved(STEM, -30)
            room.moved(COAL, -5)
            self.assertEqual(Stockroom(None, None, file_record(path)).counts, {STEM: 70})
            room.seen([{"item_id": COAL, "count": 3}])
            self.assertEqual(Stockroom(None, None, file_record(path)).counts, {COAL: 3})

    def test_a_look_into_the_warehouse(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "a.json"
            trader = SimpleNamespace(no_warehouse=set())
            trader.withdraw = lambda _npc, ids: trader.stockroom.seen([{"item_id": STEM, "count": 35}]) or sorted(ids)
            keeper = SimpleNamespace(nearest_type=lambda _, exclude: 1)
            room = Stockroom(trader, keeper, file_record(path))
            room.moved(COAL, 4)
            self.assertFalse(Stockroom(None, None, file_record(path)).known)  # what was there before the deposit is not
            self.assertTrue(room.look())
            kept = Stockroom(None, None, file_record(path))
            self.assertEqual((kept.known, kept.counts), (True, {STEM: 35}))
            trader.withdraw = lambda *_: []  # an empty one shows no list
            self.assertTrue(Stockroom(trader, keeper).look())
            nobody = SimpleNamespace(nearest_type=lambda _, exclude: None)
            self.assertFalse(Stockroom(trader, nobody).look())

    def test_the_next_warehouse_when_one_has_none_for_players(self):
        trader = SimpleNamespace(no_warehouse=set())
        trader.withdraw = lambda npc, ids: trader.no_warehouse.add(npc) or [] if npc == 1 else sorted(ids)
        traveller = SimpleNamespace(nearest_type=lambda _, exclude: 1 if 1 not in exclude else 2)
        self.assertEqual(Stockroom(trader, traveller).fetch({STEM}), [STEM])

    def test_goods_in_the_warehouse_count(self):
        desk = self.smith({i: n for i, n in GOODS.items() if i != STEM})
        self.assertIsNone(desk.craft.order())
        desk.stockroom.moved(STEM, 100)
        order = desk.craft.order()
        self.assertEqual(desk.craft.to_fetch(order), {STEM})
        self.assertIsNone(desk.craft.ready(order))  # it has to be fetched first
        self.assertNotIn(STEM, desk.craft.wants())


class DoCraftTest(GearCase):
    def test_from_the_warehouse_to_the_necklace(self):
        desk = self.smith({i: n for i, n in GOODS.items() if i != STEM})
        desk.stockroom.moved(STEM, 100)
        s, done, worn = desk.session, [], []

        def add(item_id, count):
            s.char.items.append({"object_id": 900 + item_id, "item_id": item_id, "count": count, "equipped": 0})

        def fetch(ids):
            for i in ids:
                add(i, desk.stockroom.count(i))
                desk.stockroom.moved(i, -desk.stockroom.count(i))
            return sorted(ids)

        desk.stockroom.fetch = fetch
        desk.shop.close = lambda: True
        player = SimpleNamespace(
            _tell_circle=lambda: None, market=desk, session=s, _market_stop=lambda: False, _work_stop=lambda _p: False, _almost_done=None,
            equipment=SimpleNamespace(stock=lambda buy: [add(i, n) for i, n in buy.items()],
                                      wear_best=lambda: worn.append(1)),
            workshop=SimpleNamespace(waited=0.0, work=lambda steps, _stop: done.extend(steps) or Made(1, 1, 1)))
        self.assertTrue(Character._do_craft(player))
        self.assertEqual([(step.recipe.product_id, step.runs) for step in done],
                         [(HEMP, 20), (COKES, 5), (MOLD, 1), (DEVOTION, 1)])
        self.assertEqual(worn, [1])  # it may be better than its own: that one is for sale then

    def test_nothing_is_made_when_the_merchant_had_nothing(self):
        desk = self.smith(GOODS)
        desk.shop.close = lambda: True
        player = SimpleNamespace(market=desk, session=desk.session, _market_stop=lambda: False, _work_stop=lambda _p: False, _almost_done=None,
                                 equipment=SimpleNamespace(stock=lambda _buy: {}))
        self.assertFalse(Character._do_craft(player))


class WorkTest(unittest.TestCase):
    def test_stops_at_an_unfinished_part(self):
        hemp, necklace = Recipe.of(RECIPES[28]), Recipe.of(RECIPES[44])
        shop = Workshop(None, SimpleNamespace())
        steps = [Step(hemp, 20), Step(necklace, 1)]
        with mock.patch.object(shop, "craft", side_effect=[Made(20, 7, 7, "interrupted")]) as craft:
            made = shop.work(steps)
        self.assertEqual((made.runs, made.stopped, craft.call_count), (0, "interrupted", 1))
        with mock.patch.object(shop, "craft", side_effect=[Made(20, 20, 20), Made(1, 1, 1)]):
            self.assertEqual(shop.work(steps).pieces, 1)


if __name__ == "__main__":
    unittest.main()

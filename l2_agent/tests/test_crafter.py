"""
A crafter on the market: what it makes, what it buys for it, what it sells (:mod:`l2_agent.craft.planner`,
:mod:`l2_agent.market.sources`), at the prices of the game. No server.

Run from ``l2_agent/``: ``python -m unittest tests.test_crafter``.
"""

import math
import random
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from l2_agent.character import Character
from l2_agent.craft import RecipeBook
from l2_agent.craft.workshop import Made
from l2_agent.equipment import KEEP
from l2_agent.market.desk import MarketDesk
from l2_agent.market.places import MARKETS
from l2_agent.society.market_talk import MarketTalk

SHOT, ORE, CRYSTAL, RECIPE, BOOTS, SWORD, SKIN = 1463, 1785, 1458, 1804, 40, 129, 1867
NAN = float("nan")


def _row(item_id, name, kind="EtcItem", etc=None, price=NAN, grade=None, crystals=None, bodypart=None):
    return {"item_id": item_id, "name": name, "type": kind, "etcitem_type": etc, "price": float(price),
            "crystal_type": grade, "crystal_count": crystals, "bodypart": bodypart, "armor_type": None,
            "weapon_type": None, "for_npc": None, "is_magic_weapon": None, "is_questitem": None, "is_tradable": None,
            "stats": None}


ITEMS = {r["item_id"]: r for r in (
    _row(SHOT, "Soulshot: D-grade", price=10), _row(ORE, "Soul Ore", etc="MATERIAL", price=250),
    _row(CRYSTAL, "Crystal: D-Grade", price=650), _row(RECIPE, "Recipe: Soulshot: D-Grade", etc="RECIPE", price=5000),
    _row(BOOTS, "Leather Boots", "Armor", price=20900, grade="D", crystals=38, bodypart="feet"),
    _row(SWORD, "Sword of Revolution", "Weapon", price=1_400_000, grade="D", crystals=2545, bodypart="rhand"),
    _row(SKIN, "Animal Skin", etc="MATERIAL", price=150))}
SOULSHOT = {"id": 20, "item_id": RECIPE, "name": "mk_soulshot_d", "level": 2, "dwarven": True, "success_rate": 100,
            "product_id": SHOT, "product_count": 156, "mp": 40, "hp": 0,
            "ingredients": [{"item_id": ORE, "count": 3}, {"item_id": CRYSTAL, "count": 1}]}


class World:
    """Gludin's merchant; ``shots``: whether it still sells them."""

    def __init__(self, shots=True, gear=True):
        self.sells = [ORE] + [SHOT] * shots + [BOOTS] * gear

    def item(self, item_id):
        return ITEMS.get(item_id)

    def item_name(self, item_id):
        return ITEMS[item_id]["name"]

    def item_price(self, item_id):
        return int(ITEMS[item_id]["price"]) if item_id in ITEMS else 0

    def sellers_of(self, item_id, _area=None):
        return [1] if item_id in self.sells else []

    def npcs_in(self, _area, _types=None):
        return [{"npc_id": 1}]

    def buylist_rows(self, item_ids=None, npc_ids=None):
        return [{"item_id": i, "price": None, "npc_ids": [1]} for i in self.sells]

    def givers(self, _item_ids, _level_min=0, _level_max=100):
        return []

    def skill_tree(self, class_id):
        rows = {53: ((172, 1, 5),), 56: ((172, 2, 20), (248, 1, 20), (172, 3, 28), (172, 4, 36))}.get(class_id, ())
        return [{"skill_id": i, "skill_level": level, "get_level": at} for i, level, at in rows]

    def recipes(self, ids=None, item_ids=None, products=None):
        return [SOULSHOT] if 20 in (ids or ()) or RECIPE in (item_ids or ()) or SHOT in (products or ()) else []


class CrafterCase(unittest.TestCase):
    def crafter(self, bag, known=True, level=2, crystallize=1, adena=500_000, own=0, world=None,
                char_level=30, class_id=56, goal=0):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        spot = MARKETS["Gludin"]
        items = [{"object_id": n, "item_id": i, "count": c, "equipped": 0} for n, (i, c) in enumerate(bag.items(), 1)]
        s = SimpleNamespace(
            settle_bag=lambda: None, bag_at=0.0, knowledge=world or World(), adena=adena, position=(spot.x, spot.y, spot.z), shops={}, chat=[], players={}, npcs={},
            players_sitting=set(), players_seated=set(),
            recipe_books={True: {20} if known else set()}, distance=lambda x, y: 0.0,
            item_count=lambda i: sum(x["count"] for x in items if x["item_id"] == i),
            char=SimpleNamespace(items=items, level=char_level, class_id=class_id, max_mp=300,
                                 skills=[{"id": 172, "level": level}, {"id": 248, "level": crystallize}]))
        s.items_of = lambda i: [x for x in items if x["item_id"] == i]
        desk = MarketDesk(s, "Test", {"conscientiousness": 0.5, "stability": 0.5, "honesty": 1.0, "risk": 0.5},
                          {"economy": 0.5}, keep=KEEP, root=Path(d.name))
        desk.prices.memory = 1.0
        desk.take_up(RecipeBook(s.knowledge, s), lambda: {SHOT: own} if own else {}, lambda: goal)
        return desk


class OrderTest(CrafterCase):
    def test_from_the_merchants(self):
        order = self.crafter({}).craft.order()
        self.assertEqual((order.recipe.id, order.runs, order.own), (20, 14, False))
        self.assertEqual(order.buy, {ORE: 42, BOOTS: 1})
        self.assertAlmostEqual(order.cost, (900 + 660) / 156, places=1)
        self.assertGreater(order.price, order.cost)
        self.assertLess(order.price, 12)  # the merchant's

    def test_the_materials_at_hand_first(self):
        order = self.crafter({ORE: 60, CRYSTAL: 20}).craft.order()
        self.assertEqual((order.runs, order.buy), (14, {}))

    def test_its_own_supply_first(self):
        order = self.crafter({SHOT: 100}, own=1000).craft.order()
        self.assertEqual((order.own, order.runs), (True, 6))

    def test_a_few_of_its_own_do_not_hold_up_the_work_for_sale(self):
        order = self.crafter({SHOT: 997}, own=1000).craft.order()
        self.assertEqual((order.own, order.runs), (False, 14))
        self.assertGreaterEqual(997 + order.runs * 156, 1000)
        self.assertTrue(self.crafter({SHOT: 400}, own=1000).craft.order().own)

    def test_enough_on_the_shelf(self):
        self.assertIsNone(self.crafter({SHOT: 20 * 156}).craft.order())

    def test_a_worn_piece_is_not_on_the_shelf(self):
        desk = self.crafter({BOOTS: 1})
        self.assertEqual(desk.craft.at_hand(BOOTS), 1)
        desk.session.char.items[0]["equipped"] = 1
        self.assertEqual((desk.craft.at_hand(BOOTS), desk.craft.have(BOOTS)), (0, 1))

    def test_how_full_the_shelf_is(self):
        self.assertEqual(self.crafter({}).craft.wares(), 0.0)
        self.assertEqual(self.crafter({SHOT: 100}, own=100).craft.wares(), 0.0)
        self.assertAlmostEqual(self.crafter({SHOT: 1660}, own=100).craft.wares(), 0.5)
        self.assertEqual(self.crafter({SHOT: 9000}).craft.wares(), 1.0)
        self.assertTrue(self.crafter({SHOT: 1660}, own=100).craft.busy(False), "goods to sell")
        self.assertFalse(self.crafter({SHOT: 100}, own=100).craft.busy(False), "on the hunt, with nothing to sell")

    def test_as_much_as_it_can_pay(self):
        self.assertLess(self.crafter({CRYSTAL: 20}, adena=10_000).craft.order().runs, 14)
        self.assertIsNone(self.crafter({}, adena=1000).craft.order())

    def test_it_makes_all_it_can_pay(self):
        # the boots to break first, then 660 for the ore of each run; at 0.4 of the purse 40 000 would not do for the boots
        for adena, runs, asked in ((30_000, 0, 1), (40_000, 0, 0), (40_000, 5, 1), (43_000, 7, 1), (500_000, 15, 1)):
            desk = self.crafter({}, adena=adena)
            if asked:
                desk.demand.note(SHOT, "asked", "Ann")
            order = desk.craft.order()
            self.assertEqual((adena, order.runs if order else 0), (adena, runs))

    def test_a_dearer_share_only_for_what_sells(self):
        craft = self.crafter({}).craft
        shots = craft.finals()[0]
        self.assertAlmostEqual(craft.spends(shots), 0.4)
        craft.demand.note(SHOT, "asked", "Ann")
        self.assertAlmostEqual(craft.spends(shots), 0.75)
        for _ in range(3):
            craft.demand.note(SHOT, "left", hours=3.0)
        self.assertAlmostEqual(craft.spends(shots), 0.4)
        craft.demand.note(SHOT, "sold out", hours=0.5)
        self.assertAlmostEqual(craft.spends(shots), 0.75)
        self.assertAlmostEqual(craft.spends(replace(shots, success_rate=60)), 0.4)  # may fail: as before

    def test_a_shelf_soon_bare_was_too_small(self):
        desk = self.crafter({})
        recipe, listed = desk.craft.finals()[0], [{"item_id": SHOT, "count": 400, "price": 11}]
        self.assertEqual(desk.craft.batch(recipe), 20)
        desk.shelved(listed, 0.5, {SHOT})
        self.assertEqual((desk.craft.batch(recipe), desk.craft.shelf(recipe)), (40, 20))
        desk.shelved(listed, 0.5, {SHOT})
        desk.shelved(listed, 9.0, {SHOT})  # a night is no hour
        self.assertEqual(desk.craft.batch(recipe), 60)
        self.assertGreater(desk.craft.order().runs, 30)
        desk.shelved(listed, 0.01, set())  # cut short at once
        self.assertEqual(desk.craft.batch(recipe), 60)
        desk.shelved(listed, 0.5, set())
        self.assertEqual(desk.craft.batch(recipe), 20)
        desk.shelved([{"item_id": SHOT, "count": 90, "price": 11}], 0.5, {SHOT})  # the rest of a batch
        self.assertEqual(desk.craft.batch(recipe), 20)
        full = self.crafter({SHOT: 1000})
        full.shelved(listed, 0.5, {SHOT})
        self.assertEqual(full.craft.batch(recipe), 20)

    def test_who_is_no_crafter_takes_its_shot_recipes_out(self):
        desk, asked = self.crafter({}), []
        desk.stowed = {RECIPE, SKIN}
        desk.traveller = SimpleNamespace(nearest_type=lambda *_a, **_k: 5)
        desk.trader = SimpleNamespace(no_warehouse=set(), deposit=lambda _npc, ids: sorted(ids),
                                      withdraw=lambda _npc, ids: asked.append(ids) or [RECIPE])
        desk.deposit({SKIN})
        self.assertEqual(asked, [])
        desk.craft = None
        desk.deposit({SKIN})
        desk.deposit({SKIN})
        self.assertEqual(asked, [{RECIPE}])
        self.assertIn("withdraw", [line["kind"] for line in desk.log.read()])
        self.assertEqual(desk.own_files.stowed.load(), [SKIN])
        desk.log.path.unlink()  # the log is not kept for ever
        self.assertEqual(desk._stowed_before(), {SKIN})
        desk.own_files.stowed.remove()  # an agent of the time before the record
        desk.log.write("deposit", item_id=RECIPE)
        desk.log.write("deposit", item_id=SKIN)
        desk.log.write("withdraw", item_id=RECIPE)
        self.assertEqual(desk._stowed_before(), {SKIN})

    def test_a_piece_bought_to_be_broken_is_broken(self):
        """Also one that is better than the worn; such a piece of the bag is no crystals for the order."""
        desk = self.crafter({})
        s, broken = desk.session, []
        desk.stock.to_wear = lambda: {BOOTS}
        desk.shop.close = desk.craft_shop.close = lambda: True

        def add(item_id, count):
            s.char.items.append({"object_id": 900 + item_id, "item_id": item_id, "count": count, "equipped": 0})

        def crystallize(item):
            broken.append(item["item_id"])
            s.char.items.remove(item)
            add(CRYSTAL, desk.sources.crystals_in(item["item_id"]))

        player = SimpleNamespace(
            _tell_circle=lambda: None, market=desk, session=s, _market_stop=lambda: False, _work_stop=lambda _p: False, _almost_done=None,
            equipment=SimpleNamespace(stock=lambda buy: [add(i, n) for i, n in buy.items()], not_for_sale=lambda: {BOOTS}),
            workshop=SimpleNamespace(waited=0.0, crystallize=crystallize, work=lambda *_: Made(1, 156, "")))
        self.assertTrue(Character._do_craft(player))
        self.assertEqual(broken, [BOOTS])
        add(BOOTS, 1)
        self.assertEqual((desk.craft.scraps(CRYSTAL, 500), len(desk.craft.scraps(CRYSTAL, 500, frozenset({BOOTS})))), ([], 1))

    def test_no_crystals_no_work(self):
        self.assertIsNone(self.crafter({}, world=World(gear=False)).craft.order())
        self.assertIsNone(self.crafter({BOOTS: 1}, crystallize=0).craft.order())

    def test_not_when_the_players_pay_less_than_it_costs(self):
        desk = self.crafter({})
        for who in "abc":
            desk.prices.see(SHOT, 6, "deal", who)
        self.assertIsNone(desk.craft.order())
        self.assertGreaterEqual(desk.craft.price(SHOT), desk.craft.least(SHOT))  # what it has is not given away

    def test_a_price_from_the_days_of_the_merchants_does_not_end_the_work(self):
        cost = self.crafter({}).craft.order().cost
        for shots, price, made in ((False, 0.9, True), (True, 0.9, False), (False, 0.7, False)):
            desk = self.crafter({}, world=World(shots=shots))
            for who in "abc":
                desk.prices.see(SHOT, round(cost * price), "deal", who)
            self.assertEqual(desk.craft.order() is not None, made, (shots, price))

    def test_without_shots_at_the_merchants(self):
        order = self.crafter({}, world=World(shots=False)).craft.order()
        self.assertIsNotNone(order)
        self.assertLess(order.price, 12)


    def test_a_poor_memory_of_the_price_stops_no_work(self):
        """2026-12-27: two who took the merchants' 10 for 9 found no shots worth making for an hour."""
        for seed in range(12):
            desk = self.crafter({}, world=World(shots=False))
            desk.prices.memory, desk.prices.seed = 0.0, f"P{seed}"
            self.assertIsNotNone(desk.craft.order(), desk.prices.reference(SHOT))


class CrystalsTest(CrafterCase):
    def test_a_big_sword_is_sold_whole(self):
        desk = self.crafter({SWORD: 1, BOOTS: 1})
        self.assertEqual([i["item_id"] for i in desk.craft.scraps(CRYSTAL, 20)], [BOOTS])
        self.assertEqual(desk.craft.scraps(CRYSTAL, 0), [])

    def test_out_of_the_town_while_it_counts(self):
        """2026-12-28: a crafter that ran past the border of two towns crashed on a piece without a price."""
        sources = self.crafter({}).sources
        here, asked = sources.scrap("D", 1), iter([sources.town()])
        sources.town = lambda: next(asked, "")
        self.assertIsNotNone(here)
        self.assertEqual(sources.scrap("D", 1), here)

    def test_a_piece_bought_for_it_is_broken(self):
        desk = self.crafter({SWORD: 1})
        self.assertEqual(len(desk.craft.scraps(CRYSTAL, 1, frozenset({SWORD}))), 1)

    def test_what_a_piece_in_a_store_is_worth(self):
        craft = self.crafter({}).craft
        self.assertGreater(craft.scrap_worth(BOOTS), 20900 * 0.5)  # more than the merchant gives
        self.assertLess(craft.scrap_worth(BOOTS), 20900 * 1.2)
        self.assertEqual(self.crafter({}, crystallize=0).craft.scrap_worth(BOOTS), 0)


class MarketTest(CrafterCase):
    def test_sells_what_it_makes_and_keeps_the_rest(self):
        desk = self.crafter({SHOT: 1600, ORE: 60, CRYSTAL: 30, SKIN: 40}, own=1000)
        goods = {g["item_id"]: g for g in desk.goods()}
        self.assertEqual(set(goods), {SHOT, SKIN})
        self.assertEqual(goods[SHOT]["count"], 600)
        self.assertGreaterEqual(goods[SHOT]["least"], desk.craft.least(SHOT))
        self.assertLessEqual({SHOT, ORE, CRYSTAL}, desk.held())  # nothing for the merchant
        for d in desk.plan(offline=True):
            if d.batch.item_id == SHOT:
                self.assertIn(d.path, ("market_sell", "sell_to_buyshop"))

    def test_its_work_goes_to_a_store_from_anywhere_in_town(self):
        desk = self.crafter({SHOT: 2150}, own=0)
        # away from the market spot the scores of the store and the merchant were as good as equal
        shots = [d for _ in range(30) for d in desk.plan() if d.batch.item_id == SHOT]
        self.assertGreaterEqual(len(shots), 24, "one time in a hundred it feels like keeping them")
        for shot in shots:
            self.assertEqual(shot.path, "market_sell")
            self.assertNotIn("npc_sell", shot.scores)

    def test_who_needs_shots_begins_near_its_price(self):
        desk = self.crafter({}, known=False)
        shot, = (w for w in desk.wants(shot_item=SHOT, shot_target=2000) if w["item_id"] == SHOT)
        self.assertGreaterEqual(shot["bid"], int(0.85 * shot["most"]))
        self.assertLessEqual(shot["bid"], shot["most"])

    def test_what_no_merchant_has_may_cost_more(self):
        rich, poor = (self.crafter({}, known=False, world=World(shots=s))._most_for_shots(SHOT) for s in (False, True))
        self.assertEqual(rich, 15)
        self.assertLess(poor, 12)

    def test_the_town_of_an_ad(self):
        desk = self.crafter({}, known=False)
        now = time.time()
        desk.session.chat = [{"time": now, "own": False, "name": "Smith", "text": "продам Soulshot: D-grade по 11, Діон"},
                             {"time": now, "own": False, "name": "Jones", "text": "куплю Soulshot: D-grade, Глудін"}]
        desk.hear()
        self.assertEqual(desk.where.known(SHOT, now), ["Dion"])

    def test_the_wants_made_anew_while_it_looks_around(self):
        desk, spot = self.crafter({}, known=False), SimpleNamespace(x=0, y=0)
        desk.market_spot, desk.prices.save = lambda: spot, lambda: None
        type(desk).on_market, before = property(lambda _s: True), type(desk).on_market
        self.addCleanup(setattr, type(desk), "on_market", before)
        desk.browse = lambda *_a, **_k: desk.wanting.clear()
        desk.bargains = lambda: [("Smith", SHOT, 300, 11)] if SHOT in desk.wanting else []
        desk.buy_from = lambda _who, _item, count, _price: count
        self.assertEqual(desk.buy_shots(SHOT, 1000), 300)
        self.assertEqual(desk.wanting[SHOT]["count"], 700)
        self.assertEqual(desk.buy_shots(SHOT, 200), 200)
        self.assertNotIn(SHOT, desk.wanting)

    def test_another_place_when_one_is_out_of_reach(self):
        desk, walked = self.crafter({}), []
        self.assertTrue(desk._go_to_place())
        self.assertEqual(walked, [])  # there is room where it stands
        here, room = tuple(desk.session.position[:2]), desk._room_at
        desk._room_at = lambda x, y, margin=0.0: (walked or (x, y) != here) and room(x, y, margin)
        desk._walk_to = lambda x, y, arrive=60.0: walked.append((x, y)) or len(walked) == 2
        self.assertTrue(desk._go_to_place())
        self.assertEqual(len(set(walked)), 2)

    def test_a_full_square(self):
        """2026-12-26: 324 stores were refused, 270 of them within 67 of another store."""
        desk = self.crafter({SHOT: 100})
        s, spot = desk.session, MARKETS["Gludin"]
        s.distance = lambda x, y: math.hypot(x - s.position[0], y - s.position[1])
        s.shops = {n: {"x": spot.x + 60 * (n % 15 - 7), "y": spot.y + 60 * (n // 15 - 7)} for n in range(225)}
        s.players_seated, s.players = {900}, {900: (spot.x + 600, spot.y)}
        taken = [(b["x"], b["y"]) for b in s.shops.values()] + [s.players[900]]

        def walk(x, y, arrive=60.0):  # it stops short of the place, as the server lets it
            s.position = (x - 0.7 * arrive, y - 0.7 * arrive, spot.z)
            return True
        desk._walk_to, opened = walk, []

        def open_sell(order, title):
            opened.append(s.position[:2])
            desk.shop.refusal = "no store here" if len(opened) < 3 else ""
            return len(opened) == 3
        desk.shop.open_sell = open_sell
        self.assertTrue(desk.open_sell([(SHOT, 100, 10)]))
        self.assertEqual(len(opened), 3)
        for n, at in enumerate(opened):  # none where one sits, none where it was refused
            self.assertGreater(min(math.dist(at, t) for t in taken + opened[:n]), 69.0)

    def test_the_store_after_a_sale_has_what_is_left(self):
        """2026-12-27: a dwarf sat 16 minutes with 2676 soulshots it had just sold; the server showed an empty store."""
        desk, offered = self.crafter({SHOT: 1600}), []
        desk._walk_to = lambda *_a, **_k: True
        desk.shop.open_sell = lambda order, _title: offered.append(order) or True
        desk.plan()

        def settle():
            desk.session.char.items[0]["count"], desk.session.bag_at = 900, time.time() + 1.0
        desk.session.settle_bag = settle
        self.assertTrue(desk.open_sell())
        self.assertEqual([count for _object, count, _price in offered[0]], [900])

    def test_a_crafter_does_not_buy_what_it_makes(self):
        self.assertEqual(self.crafter({}, own=1000).may_buy(SHOT, 3000), 0)
        self.assertEqual(self.crafter({}, known=False).may_buy(SHOT, 3000), 3000)
        # no adena for the materials, no crystals to be had: for its own use only, nothing to sell again
        self.assertEqual(self.crafter({SHOT: 200}, own=1000, adena=1000).may_buy(SHOT, 3000), 800)
        self.assertEqual(self.crafter({}, own=1000, world=World(gear=False)).may_buy(SHOT, 3000), 1000)
        full = self.crafter({SHOT: 20 * 156}, own=1000)  # nothing to make as its shelf is full
        self.assertEqual(full.may_buy(SHOT, 3000), 0)
        self.assertEqual([w for w in full.wants(SHOT, 9000) if w["item_id"] == SHOT], [])

    def test_the_seller_it_heard_of_first(self):
        """2026-12-27: a seller stood in the same town, but not among the nearest six stores."""
        desk, looked = self.crafter({}, known=False), []
        x, y, _ = desk.session.position
        desk.session.shops = {n: {"name": f"P{n}", "store": 1, "x": x + 10 * n, "y": y} for n in range(1, 31)}

        def look(object_id):
            looked.append(object_id)
            items = [{"item_id": SHOT, "count": 2640, "price": 10}] if object_id == 20 else []
            desk.browser.offers[object_id] = (time.time(), items)
            return {"kind": "sell", "items": items}
        desk.browser.look = look
        desk.session.idle = lambda _s: None
        desk.buy_from = lambda _who, _item, count, _price: count
        self.assertEqual(desk.buy_shots(SHOT, 1000), 1000)
        self.assertEqual(looked, list(range(1, 21)), "nobody was heard of: one after the other, no further than needed")
        looked.clear()
        desk.browser.looked.clear()
        desk.browser.offers.clear()
        desk.where.seen(SHOT, "Gludin", time.time(), "P20")
        self.assertEqual(desk.buy_shots(SHOT, 1000), 1000)
        self.assertEqual(looked, [20])

    def test_heard_on_the_way_it_goes_there_next(self):
        desk, looked = self.crafter({}, known=False), []
        x, y, _ = desk.session.position
        desk.session.shops = {n: {"name": f"P{n}", "store": 1, "x": x + 10 * n, "y": y} for n in range(1, 31)}
        desk.browser.look = lambda oid: looked.append(oid) or (
            desk.where.seen(SHOT, "Gludin", time.time(), "P20") if len(looked) == 3 else None)
        desk.session.idle = lambda _s: None
        desk.browse("sell", 5, first=lambda: desk.where.sellers(SHOT, time.time()))
        self.assertEqual(looked, [1, 2, 3, 20, 4])

    def test_the_store_while_it_waits_keeps_what_was_promised(self):
        desk, offered = self.crafter({SHOT: 2000}), []
        desk._walk_to = lambda *_a, **_k: True
        desk.shop.open_sell = lambda order, _title: offered.append(order) or True
        self.assertTrue(desk._sell_beside({SHOT: 700}))
        self.assertEqual(offered[0][0][1], 1300)
        offered.clear()
        self.assertFalse(desk._sell_beside({SHOT: 2000}))
        self.assertEqual(offered, [])

    def test_no_room_no_store(self):
        desk = self.crafter({SHOT: 100})
        s = desk.session
        s.shops = {n: {"x": s.position[0] + 80 * (n % 30 - 15), "y": s.position[1] + 80 * (n // 30 - 15)} for n in range(900)}
        desk._walk_to = lambda *a: True
        desk.shop.open_sell = lambda *a: self.fail("opened beside another store")
        self.assertFalse(desk.open_sell([(SHOT, 100, 10)]))

    def test_the_gear_to_break_is_not_for_sale(self):
        self.assertEqual({g["item_id"] for g in self.crafter({BOOTS: 1, SWORD: 1}).goods()}, {SWORD})
        self.assertEqual({g["item_id"] for g in self.crafter({BOOTS: 1, CRYSTAL: 20}).goods()}, {BOOTS})

    def test_it_asks_the_players_for_gear_to_break(self):
        c = self.crafter({ORE: 60})
        scrap = {w["item_id"]: w for w in c.wants() if w.get("scrap")}
        self.assertEqual({i: w["scrap"] for i, w in scrap.items()}, {BOOTS: "D"})  # the big sword is not asked for
        self.assertGreater(scrap[BOOTS]["most"], c.prices.npc_buys(BOOTS))
        self.assertFalse([w for w in self.crafter({ORE: 60, CRYSTAL: 40}).wants() if w.get("scrap")])

    def test_a_player_sells_its_gear_after_the_ad(self):
        buyer, seller = self.crafter({ORE: 60}), self.crafter({BOOTS: 1}, known=False)
        links = {}
        for name, desk in (("Gnom", buyer), ("Boyets", seller)):
            view = {"goods": desk.goods(), "wants": desk.wants(), "town": "Gludin", "on_market": True}
            links[name] = SimpleNamespace(name=name, talker=None, status={"market": view, "adena": 500_000})
        talk = MarketTalk(random.Random(3))
        talk.shout_at["Gnom"] = 0.0
        ad = ""
        for n in range(1, 40):
            talk.shout_at["Gnom"] = 0.0
            ad = talk.shout(links["Gnom"], float(n)) or ""
            if "речі" in ad:
                break
        self.assertIn("D-речі на кристали", ad)
        [(link, line)] = talk.offers([links["Boyets"]], "Gnom", ad, 50.0)
        self.assertEqual(link.name, "Boyets")
        speaker, hearer = "Boyets", "Gnom"
        deals = {}
        for n in range(20):
            line = talk.whisper(links[hearer], speaker, line, 51.0 + n)
            for name, other in (("Gnom", "Boyets"), ("Boyets", "Gnom")):
                deal = talk.agreed(links[name], other, 51.0 + n)
                if deal is not None:
                    deals[name] = deal["args"]
            if not line:
                break
            speaker, hearer = hearer, speaker
        self.assertEqual(deals["Gnom"]["take"], [{"item_id": BOOTS, "count": 1}])
        self.assertEqual(deals["Gnom"]["give"], deals["Boyets"]["take"])
        self.assertLessEqual(deals["Gnom"]["give"][0]["count"], buyer.craft.scrap_worth(BOOTS))

    def test_the_store_says_which_shots_it_has(self):
        c = self.crafter({SHOT: 2000})
        for _ in range(30):
            self.assertIn("SS D", c.title(["Soulshot: D-grade"], sell=True))
            self.assertIn("Crystal D", c.title(["Crystal: D-Grade"], sell=False))
            self.assertIn("SS NG", c.title(["Soulshot: No Grade"], sell=True))

    def test_shots_come_from_the_cheapest_store_first(self):
        c, bought = self.crafter({}, known=False, world=World(shots=False)), []
        c.go_to = lambda *_: True
        c.browse = lambda *_, **__: 0
        c.bargains = lambda: [("A", SHOT, 300, 10), ("B", SWORD, 1, 5), ("C", SHOT, 5000, 11)]
        c.buy_from = lambda seller, item, count, price: bought.append((seller, item, count, price)) or count
        self.assertEqual(c.buy_shots(SHOT, 1000), 1000)
        self.assertEqual(bought, [("A", SHOT, 300, 10), ("C", SHOT, 700, 11)])
        self.assertNotIn(SHOT, c.wanting)

    def test_others_never_sell_their_shots(self):
        desk = self.crafter({SHOT: 1600}, known=False)
        self.assertEqual(desk.goods(), [])

    def test_wants_crystals_or_the_recipe(self):
        wants = {w["item_id"]: w for w in self.crafter({}).wants()}
        self.assertEqual(set(wants), {CRYSTAL, BOOTS})
        self.assertLessEqual(wants[CRYSTAL]["most"], 661)
        self.assertEqual({w["item_id"] for w in self.crafter({}, known=False).wants()}, {RECIPE})
        self.assertEqual(self.crafter({}, known=False, level=1, class_id=54).wants(), [])  # a Scavenger
        self.assertEqual(self.crafter({RECIPE: 1}, known=False).wants(), [])

    def test_a_recipe_to_learn_is_not_sold(self):
        desk = self.crafter({RECIPE: 2}, known=False)
        self.assertEqual([r.id for r in desk.craft.to_learn()], [20])
        self.assertEqual([g["count"] for g in desk.goods()], [1])
        self.assertEqual(self.crafter({RECIPE: 2}).craft.to_learn(), [])

    def young(self, bag, char_level, goal=56, **kwargs):
        """A dwarf before its first class."""
        return self.crafter(bag, known=False, level=1, crystallize=0, char_level=char_level, class_id=53, goal=goal, **kwargs)

    def test_a_recipe_for_the_next_craft_skill_is_kept(self):
        """A dwarf of level 19 sold the recipe it could use from level 20 on."""
        for level in (15, 19, 24):
            desk = self.young({RECIPE: 2}, level)
            self.assertEqual([g["count"] for g in desk.goods()], [1], level)  # the second one goes
            self.assertEqual((desk.craft.to_learn(), desk.craft.stowed_recipes([RECIPE])), ([], {RECIPE}))
            self.assertIsNone(desk.craft.order())
        for sells in (self.young({RECIPE: 1}, 14), self.young({RECIPE: 1}, 19, goal=54)):  # too early; a Scavenger
            self.assertEqual([g["count"] for g in sells.goods()], [1])

    def test_it_looks_for_one_shortly_before(self):
        self.assertEqual(self.young({}, 17).wants(), [])
        self.assertEqual(self.young({}, 19, goal=54).wants(), [])
        want, = self.young({}, 18).wants()
        self.assertEqual(want["item_id"], RECIPE)
        self.assertLessEqual(want["most"], 10_000)
        self.assertEqual(self.young({}, 18, adena=5000).wants()[0]["most"], 2000)  # not all it has
        self.assertEqual(self.young({RECIPE: 1}, 18).wants(), [])

    def test_without_the_skill_trees_only_what_it_can_now(self):
        desk = self.young({RECIPE: 1}, 19)
        desk.session.knowledge.skill_tree = lambda _class_id: []
        self.assertEqual([g["count"] for g in desk.goods()], [1])

    def test_a_player_pays_what_the_crafter_asks(self):
        crafter = self.crafter({SHOT: 3000})
        ask = next(g["ask"] for g in crafter.goods() if g["item_id"] == SHOT)
        buyer = self.crafter({}, known=False, level=0, crystallize=0)
        most = next(w["most"] for w in buyer.wants(SHOT, 3000) if w["item_id"] == SHOT)
        self.assertGreaterEqual(most, ask)


if __name__ == "__main__":
    unittest.main()

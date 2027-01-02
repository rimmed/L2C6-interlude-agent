"""
Gear between players: what a character wants and pays (:mod:`l2_agent.market.gear_wish`), what the towns' merchants
sell (:mod:`~.town_shops`), what it believes sells (:mod:`~.demand`), the store and the chat over them. No server.

Run from ``l2_agent/``: ``python -m unittest tests.test_gear_market``.
"""

import random
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent.character import Character, Option
from l2_agent.equipment import Equipment
from l2_agent.gear import GearRater
from l2_agent.market.demand import DemandMemory
from l2_agent.market.desk import NO_SALE_S, ROUND, MarketDesk
from l2_agent.market.gear_wish import HEARD_S
from l2_agent.market.disposition import LootDisposition, MarketView
from l2_agent.market.places import FAR_MARKETS, MARKETS
from l2_agent.market.prices import NPC_TAX, PriceBook
from l2_agent.market.stock import Batch
from l2_agent.market.town_shops import TownShops
from l2_agent.society.market_talk import MarketTalk
from l2_agent.store import file_record
from l2_client import packets

WARRIOR, CLERIC = 1, 15
SHIRT, PLATE, FINE_PLATE, FULL, GAITERS, NECKLACE, ROBE, C_PLATE, SWORD, RARE_BOOTS = range(1, 11)
COAL = 1870


def _row(item_id, name, bodypart="chest", grade="D", price=20_000.0, armor="HEAVY", kind="Armor", weapon=None, **stats):
    return {"item_id": item_id, "name": name, "type": kind, "bodypart": bodypart, "crystal_type": grade, "price": price,
            "armor_type": armor, "weapon_type": weapon, "for_npc": None, "is_magic_weapon": False, "stats": stats,
            "etcitem_type": None, "is_questitem": None, "is_tradable": None}


ITEMS = {r["item_id"]: r for r in (
    _row(SHIRT, "Shirt", grade=None, price=1000.0, armor="LIGHT", pDef=30.0), _row(PLATE, "Plate", pDef=80.0),
    _row(FINE_PLATE, "Fine Plate", price=40_000.0, pDef=100.0),
    _row(FULL, "Full Plate", "onepiece", price=30_000.0, pDef=110.0),
    _row(GAITERS, "Gaiters", "legs", price=12_000.0, pDef=50.0),
    _row(NECKLACE, "Necklace", "neck", None, 8000.0, None, mDef=20.0), _row(ROBE, "Robe", armor="MAGIC", pDef=60.0),
    _row(C_PLATE, "Royal Plate", grade="C", price=90_000.0, pDef=160.0),
    _row(RARE_BOOTS, "Boots", "feet", None, 9000.0, None, pDef=20.0),
    _row(SWORD, "Sword", "rhand", None, 5000.0, None, "Weapon", "SWORD", pAtk=50.0))}
ITEMS[COAL] = {**_row(COAL, "Coal", "", None, 200.0, None, "EtcItem"), "etcitem_type": "MATERIAL"}
#: town -> what its one merchant sells (as in the game: Gludin less, Giran everything)
SELLS = {"Gludin": (SHIRT, SWORD), "Gludio": (SHIRT, SWORD, PLATE), "Dion": (SHIRT, SWORD, PLATE),
         "Giran": (SHIRT, SWORD, PLATE, FINE_PLATE, FULL, GAITERS, NECKLACE), **dict.fromkeys(FAR_MARKETS, ())}


class World:
    """The reference of a small world: a merchant in every market town."""

    ids = {town: 100 + n for n, town in enumerate(SELLS)}

    def item(self, item_id):
        return ITEMS.get(item_id)

    def item_name(self, item_id):
        return ITEMS[item_id]["name"]

    def item_price(self, item_id):
        return int(ITEMS[item_id]["price"]) if item_id in ITEMS else 0

    def gear_names(self):
        return {i: r["name"] for i, r in ITEMS.items() if r["type"] in ("Weapon", "Armor") and r["crystal_type"]}

    def recipes(self, **_kw):
        return []

    def sellers_of(self, item_id, _area=None):
        return [self.ids[t] for t, items in SELLS.items() if item_id in items]

    def npcs_in(self, area, _types=None):
        return [{"npc_id": self.ids[t]} for t, p in MARKETS.items() if area.contains(p.x, p.y)]

    def buylist_rows(self, item_ids=None, npc_ids=None):
        return [{"list_id": self.ids[t], "item_id": i, "price": float("nan"), "npc_ids": [self.ids[t]]}
                for t, items in SELLS.items() if self.ids[t] in npc_ids for i in items]


def character(class_id=WARRIOR, worn=(SHIRT, SWORD), bag=(), town="Gludin", adena=100_000, level=25):
    items = [{"item_id": i, "object_id": n, "equipped": n <= len(worn), "count": 1}
             for n, i in enumerate((*worn, *bag), 1)]
    spot = MARKETS[town]
    return SimpleNamespace(knowledge=World(), adena=adena, position=(float(spot.x), float(spot.y), -3000.0),
                           char=SimpleNamespace(class_id=class_id, level=level, items=items, skills=[], race=0),
                           shops={}, chat=[], item_count=lambda i: sum(x["item_id"] == i for x in items),
                           distance=lambda x, y: 0.0)


class Clock:
    now = 1_000_000.0

    def __call__(self):
        return self.now


def memory(seen=()):
    """The part of a store browser that tells which stores were looked into."""
    looked = set(seen)
    return {"known": lambda shop, _now=None: shop["object_id"] in looked, "visited": lambda shop: looked.add(shop["object_id"])}


class MarketCase(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)

    def desk(self, session, economy=0.5):
        desk = MarketDesk(session, "Test", {"conscientiousness": 0.5, "stability": 0.5, "honesty": 1.0, "risk": 0.5},
                          {"economy": economy}, root=Path(self._dir.name))
        desk.worn = []
        desk.prices.memory = 1.0  # knows the merchants' prices exactly
        desk.dress(GearRater(session), lambda: desk.worn.append(True))
        return desk


class RaterTest(unittest.TestCase):
    def test_the_grade_of_the_level(self):
        for level, wears in ((25, False), (40, True)):
            self.assertEqual(GearRater(character(level=level)).suits(ITEMS[C_PLATE]), wears)

    def test_what_the_class_wears(self):
        self.assertEqual(GearRater(character(CLERIC)).better(ITEMS[PLATE]), 0.0)
        self.assertGreater(GearRater(character(CLERIC)).better(ITEMS[ROBE]), 0.0)

    def test_one_piece_takes_the_gaiters_off(self):
        self.assertEqual(GearRater(character(worn=(PLATE, GAITERS))).better(ITEMS[FULL]), 0.0)
        self.assertGreater(GearRater(character(worn=(PLATE,))).better(ITEMS[FULL]), 0.0)


class TownShopsTest(unittest.TestCase):
    def test_towns_differ(self):
        shops = TownShops(World())
        self.assertIsNone(shops.price(PLATE, "Gludin"))
        self.assertEqual(shops.price(PLATE, "Gludio"), 20_000.0)
        self.assertEqual(shops.elsewhere(FINE_PLATE, "Gludio"), ("Giran", 40_000.0))
        self.assertIsNone(shops.elsewhere(C_PLATE, "Gludio"))

    def test_asked_again_when_the_reference_was_away(self):
        world = World()
        rows, world.buylist_rows = world.buylist_rows, lambda **_: []
        shops = TownShops(world)
        self.assertEqual(shops.gear("Giran"), {})
        world.buylist_rows = rows
        self.assertIn(PLATE, shops.gear("Giran"))


class TripTest(MarketCase):
    def test_no_trip_it_could_not_come_back_from(self):
        """2026-12-29: agents of level 5-12 sat in Gludin with 10 adena, nothing sold and nothing to hunt there."""
        def gain(level, fare, adena):
            session = character(town="Gludio", level=level, adena=adena)
            desk = self.desk(session)
            desk.traveller = SimpleNamespace(fare=lambda spot: fare)
            desk.gain, desk.other_market = lambda way: 50_000.0, lambda: "Gludin"
            return desk.trip_gain()
        self.assertEqual(gain(45, 3000, 5000), 0.0)
        self.assertGreater(gain(45, 3000, 6000), 0.0)
        self.assertGreater(gain(20, 3000, 5000), 0.0, "it can hunt there")
        self.assertGreater(gain(5, 0, 10), 0.0, "the gatekeepers take it home for nothing")


class GearWishTest(MarketCase):
    def test_only_what_is_better_and_fits(self):
        wanted = {w["item_id"] for w in self.desk(character()).wants()}
        self.assertEqual(wanted, {PLATE, FINE_PLATE, FULL, GAITERS, NECKLACE})
        self.assertEqual(self.desk(character(worn=(SWORD, FINE_PLATE, GAITERS, NECKLACE))).wants(), [])

    def test_no_more_than_the_merchant_here_but_the_way_elsewhere(self):
        """A rumour of a high price: in Gludio the merchant caps it, in Gludin the plate would have to be fetched."""
        limits = {}
        for town in ("Gludin", "Gludio"):
            desk = self.desk(character(town=town))
            for who in "ABC":
                desk.prices.see(PLATE, 40_000, "deal", who)
            limits[town] = desk.gear.limit(PLATE)
        self.assertLessEqual(limits["Gludio"], 20_000 * NPC_TAX)
        self.assertGreater(limits["Gludin"], limits["Gludio"])

    def test_the_shots_stay_affordable(self):
        for adena in (5_000, 15_000, 60_000):
            self.assertLessEqual(self.desk(character(adena=adena)).gear.limit(FINE_PLATE), max(adena - 10_000, 0))

    def test_a_much_stronger_weapon_of_a_player_before_what_it_saves_for(self):
        def limit(piece, worn):
            gear = self.desk(character(worn=worn)).gear
            gear.saved = gear.for_weapon = lambda: 100_000
            return gear.limit(piece)
        self.assertGreater(limit(SWORD, (SHIRT,)), 0)
        self.assertEqual(limit(PLATE, (SHIRT, SWORD)), 0)

    def test_the_merchant_gets_it_when_no_player_offers(self):
        desk = self.desk(character(town="Gludio"))
        wish, wish.clock = desk.gear, Clock()
        self.assertFalse(wish.from_merchant(ITEMS[PLATE]))  # not looked for yet
        desk.wants()
        self.assertFalse(wish.from_merchant(ITEMS[PLATE]))
        wish.clock.now += 3600.0
        self.assertTrue(wish.from_merchant(ITEMS[PLATE]))

    def test_the_equipment_asks_it(self):
        session = character(town="Gludio")
        traveller = SimpleNamespace(town=SimpleNamespace(contains=lambda x, y: x == MARKETS["Gludio"].x), nearest=min)
        e = Equipment(session, traveller, SimpleNamespace(price=lambda _n, p: int(p * 1.2)),
                      SimpleNamespace(reserve=1000))
        self.assertEqual(e.best_upgrade()["item"], PLATE)  # no market: the merchant at once
        traveller.nearest = lambda npcs: None  # the knowledge service went away meanwhile
        self.assertIsNone(e.best_upgrade())
        traveller.nearest = min
        e.wish = SimpleNamespace(from_merchant=lambda _item: False)
        self.assertIsNone(e.best_upgrade())


class HeardTest(MarketCase):
    """2026-12-28: no merchant sells B gear, and nobody knew that a player did."""

    def desk_that_heard(self, text="", title=""):
        session = character(level=40, adena=1_000_000, town="Aden")
        desk = self.desk(session)
        self.assertNotIn(C_PLATE, {w["item_id"] for w in desk.wants()})
        if text:
            session.chat.append({"time": time.time() + 1, "own": False, "name": "Gnom", "text": text})
        if title:
            session.shops[9] = {"object_id": 9, "store": 1, "title": title, "name": "Gnom", "x": session.position[0],
                                "y": session.position[1], "z": session.position[2], "seen": time.time()}
        desk.hear()
        return desk

    def test_an_ad(self):
        desk = self.desk_that_heard("WTS Royal Plate, шкури, Aden")
        self.assertIn(C_PLATE, {w["item_id"] for w in desk.wants()})
        self.assertEqual(desk.where.known(C_PLATE, time.time()), ["Aden"])
        self.assertEqual(desk.where.sellers(C_PLATE, time.time()), {"Gnom"})

    def test_who_buys_it_is_no_seller(self):
        self.assertEqual(self.desk_that_heard("WTB Royal Plate, Aden").gear.heard, {})

    def test_the_title_of_a_store(self):
        desk = self.desk_that_heard(title="WTS Royal Plate")
        self.assertIn(C_PLATE, {w["item_id"] for w in desk.wants()})
        self.assertEqual(desk._promising(), {"Gnom"})

    def test_the_seller_is_looked_at_first_whatever_its_title(self):
        desk = self.desk_that_heard("WTS Royal Plate, Aden", title="продам дешево")
        desk.wants()
        self.assertEqual(desk._promising(), {"Gnom"})

    def test_forgotten(self):
        desk = self.desk_that_heard("WTS Royal Plate, Aden")
        desk.gear.clock = lambda: time.time() + HEARD_S + 60
        self.assertNotIn(C_PLATE, {w["item_id"] for w in desk.wants()})


class NotSoldTest(MarketCase):
    """The better piece of the bag is put on, not sold."""

    def test_no_store_and_no_merchant_gets_it(self):
        session = character(bag=(PLATE, FINE_PLATE, RARE_BOOTS))
        desk = self.desk(session)
        self.assertEqual({b.item_id for b in desk.stock.batches(session.char.items)}, {PLATE})
        kept = []
        desk.traveller = SimpleNamespace(merchant=lambda _i: 100, town=None)
        desk.trader = SimpleNamespace(sell=lambda _npc, keep: kept.append(keep) or 7)
        self.assertEqual(desk.npc_sell({COAL}), 7)
        self.assertEqual(desk.worn, [True])  # dressed first; it could not put them on, so they stay in the bag
        self.assertLessEqual({COAL, FINE_PLATE, RARE_BOOTS}, kept[0])
        self.assertNotIn(PLATE, kept[0])

    def test_once_worn_the_old_one_may_go(self):
        session = character(worn=(FINE_PLATE, SWORD), bag=(SHIRT,))
        self.assertEqual(self.desk(session).stock.to_wear(), set())


class StoreTest(MarketCase):
    """A piece seen in another player's store."""

    def visit(self, price, **kw):
        session = character(**kw)
        desk = self.desk(session)
        session.shops = {7: {"name": "Tetera"}}
        desk.browser = SimpleNamespace(offers={7: (time.time(), [{"item_id": PLATE, "count": 1, "price": price},
                                                                 {"item_id": FULL, "count": 1, "price": price}])},
                                       buy=self.buy(session),
                                       shops_near=lambda kind: [{"object_id": 7, "name": "Tetera"}], known=lambda *_: True)
        return desk, session

    @staticmethod
    def buy(session):
        def buy(_owner, wanted, _most):
            for i in wanted:  # bought and put on, the old one off
                for item in session.char.items:
                    if ITEMS[item["item_id"]]["bodypart"] in ("chest", "onepiece"):
                        item["equipped"] = False
                session.char.items.append({"item_id": i, "object_id": 99, "equipped": True, "count": 1})
            return dict(wanted)
        return buy

    def test_bought_worn_and_only_one(self):
        desk, session = self.visit(15_000)
        self.assertEqual({b[1] for b in desk.bargains()}, {PLATE, FULL})
        self.assertEqual(desk.buy_bargains(), 1)
        self.assertEqual(desk.worn, [True])

    def test_too_dear(self):
        self.assertEqual(self.visit(60_000)[0].bargains(), [])
        self.assertEqual(self.visit(15_000, adena=12_000)[0].bargains(), [])


class DemandTest(MarketCase):
    def memory(self):
        clock = Clock()
        kind = lambda i: f"{ITEMS[i]['bodypart']}/{ITEMS[i]['crystal_type']}"
        return DemandMemory(kind, file_record(Path(self._dir.name) / "d.json"), clock), clock

    def test_the_unsold_and_the_asked_for(self):
        memory, clock = self.memory()
        self.assertAlmostEqual(memory.chance(PLATE, 0.7), 0.7)
        memory.note(PLATE, "left", hours=2.0)
        poor = memory.chance(PLATE, 0.7)
        self.assertLess(poor, 0.4)
        self.assertLess(memory.chance(FINE_PLATE, 0.7), 0.7)  # of its kind
        self.assertAlmostEqual(memory.chance(NECKLACE, 0.7), 0.7)
        for who in "ABC":
            memory.note(PLATE, "asked", who)
        self.assertGreater(memory.chance(PLATE, 0.7), poor)
        clock.now += 7 * 24 * 3600.0
        self.assertAlmostEqual(memory.chance(PLATE, 0.7), 0.7, delta=0.02)  # forgotten

    def test_one_wish_repeated_is_one_and_it_is_kept(self):
        memory, _ = self.memory()
        for _ in range(5):
            memory.note(PLATE, "asked", "Tetera")
        self.assertEqual(len(memory.seen), 1)
        memory.save()
        self.assertEqual(self.memory()[0].seen, memory.seen)

    def test_what_nobody_takes_goes_to_the_merchant(self):
        memory, _ = self.memory()
        for n in range(6):
            memory.note(PLATE, "left", hours=2.0)
        prices = PriceBook(World(), 0.5, 1.0, memory=1.0)
        batch = Batch(PLATE, 1, 1, "Plate", "gear")
        for demand, path in ((None, "market_sell"), (memory, "npc_sell")):
            book = LootDisposition(prices, {}, {"economy": 0.5}, random.Random(1), demand)
            for offline in (False, True):
                view = MarketView(on_market=True, offline=offline, minute_value=100.0)
                self.assertEqual(book.decide(batch, view).path, path)

    def test_a_wish_with_a_price_brings_the_ask_down(self):
        session = character(worn=(FINE_PLATE, SWORD), bag=(PLATE,))
        desk = self.desk(session)
        before = desk.prices.ask(PLATE)
        session.chat = [{"time": time.time() + 1.0, "own": False, "name": "Tetera", "text": "куплю Plate по 11к"}]
        desk.hear()
        self.assertGreater(before, desk.prices.ask(PLATE))
        self.assertGreater(desk.prices.ask(PLATE), 11_000)

    def test_the_desk_hears_and_sells(self):
        session = character(worn=(FINE_PLATE, SWORD), bag=(PLATE,))
        desk = self.desk(session)
        now = time.time() + 1.0
        session.chat = [{"time": now, "own": False, "name": "Tetera", "text": "куплю Plate, Gludio"},
                        {"time": now, "own": True, "name": "Test", "text": "куплю Plate"},
                        {"time": now, "own": False, "name": "Borvik", "text": "WTS Plate"}]
        desk.hear()
        desk.hear()
        self.assertEqual([(s[1], s[2], s[4]) for s in desk.demand.seen], [(PLATE, "asked", "Tetera")])
        desk.shelved([{"item_id": PLATE, "price": 1}, {"item_id": COAL, "price": 1}], 0.5, {COAL})
        self.assertEqual([s[2] for s in desk.demand.seen], ["asked", "left", "sold"])


class CommonGearTest(MarketCase):
    """Gear without a grade: put up at about its value, and for the merchant once it lay there in vain."""

    def paths(self, bag, asked=(), town="Gludin", offline=False):
        session = character(worn=(), bag=bag, town=town)
        desk = self.desk(session, economy=0.7)
        desk.stock.to_wear = set  # whatever is in the bag here is spare
        desk.demand.seen = []
        for who in asked:
            desk.demand.note(bag[0], "asked", who)
        for _ in range(5):
            for d in desk.plan(offline=offline):
                yield d

    def test_it_goes_to_the_merchant_after_an_hour_in_vain(self):
        for d in self.paths((NECKLACE, SWORD)):
            self.assertIn("market_sell", d.scores)
            self.assertNotIn("keep", d.scores, "nobody stows it away")
        session = character(worn=(), bag=(NECKLACE, SWORD))
        desk = self.desk(session, economy=0.7)
        desk.stock.to_wear = set
        desk.shelved([{"item_id": i, "price": 1} for i in (NECKLACE, SWORD)], 1.0, set())
        self.assertEqual({d.path for d in desk.plan()}, {"npc_sell"})

    def test_a_grade_or_one_no_merchant_sells_goes_up(self):
        for item in (FINE_PLATE, RARE_BOOTS):
            self.assertTrue(all("market_sell" in d.scores for d in self.paths((item,))))

    def test_somebody_asked_for_it(self):
        self.assertTrue(all("market_sell" in d.scores for d in self.paths((NECKLACE,), ("Tetera",))))

    def test_under_the_merchant_of_the_same_town(self):
        dear = 5 * ITEMS[PLATE]["price"]
        for town, capped in (("Gludio", True), ("Gludin", False)):  # Gludin's merchant has no Plate
            desk = self.desk(character(worn=(FINE_PLATE,), bag=(PLATE,), town=town), economy=1.0)
            desk.prices.ask = lambda *_a: dear
            [decision] = desk.plan()
            most = ITEMS[PLATE]["price"] * NPC_TAX * 0.95
            self.assertEqual(decision.price, int(most) if capped else dear, town)


class BrowseTest(MarketCase):
    """A wish and stores not seen yet: a look into them comes before the usual errands of a town."""

    def options(self, wanting=True, supplies=True, seen=False, kind="sell", offer=0, for_nothing=0, ago=0.0):
        session = character()
        desk = self.desk(session)
        desk.wanting = {PLATE: {"most": 20_000, "count": 1, "slot": "chest"}} if wanting else {}
        session.shops = {7: {"name": "Tetera", "x": session.position[0], "y": session.position[1],
                             "store": packets.STORE_SELL if kind == "sell" else packets.STORE_BUY}}
        if seen:
            desk.browser.looked[7] = time.time() - 60.0
        desk._for_nothing = (for_nothing, time.time() - ago)
        if offer:
            desk.browser.offers[7] = (time.time(), [{"item_id": PLATE, "count": 1, "price": offer}])
        player = SimpleNamespace(market=desk, session=session, persona=SimpleNamespace(
            economy=0.5, openness=0.5, conscientiousness=0.5), in_fight=False, handover=None, _asks_buffs=lambda: False, _must_shop=lambda: not supplies,
            traveller=SimpleNamespace(town=SimpleNamespace(contains=lambda *_: True)))
        return {o.step[0]: o.score for o in Character._market_options(player)}

    def test_first_with_a_wish(self):
        self.assertGreater(self.options()["browse_shops"], 0.95)

    def test_as_before_without_one(self):
        for kw in ({"wanting": False}, {"supplies": False}, {"kind": "buy"}):
            self.assertLess(self.options(**kw)["browse_shops"], 0.6, kw)

    def test_one_round_for_a_wish_and_no_more(self):
        """2026-12-27: most wished for jewels nobody sells and went from store to store, some 80 times in an hour."""
        self.assertGreater(self.options(for_nothing=ROUND - 1)["browse_shops"], 0.95)
        after = self.options(for_nothing=ROUND)["browse_shops"]
        self.assertLess(after, 0.3)
        self.assertLess(self.options(for_nothing=2 * ROUND)["browse_shops"], after)
        self.assertGreater(self.options(for_nothing=ROUND, ago=3601.0)["browse_shops"], 0.95, "later another one")

    def test_the_round_goes_first_where_the_title_says_so(self):
        desk = self.desk(character())
        desk.wanting = {PLATE: {"item_id": PLATE, "name": "Plate", "most": 20_000, "count": 1, "slot": "chest"}}
        shops = [{"object_id": n, "name": str(n), "title": "WTS plate cheap" if n == 7 else "WTS mats"} for n in range(9)]
        looked, found = [], []
        desk.browser = SimpleNamespace(**memory(), shops_near=lambda _k=None: shops,
                                       look=lambda oid: looked.append(oid) or {"items": [], "kind": "sell"})
        desk.session.idle, desk.bargains = lambda _s: None, lambda: found
        self.assertEqual((desk.go_round(), looked), (6, [7, 0, 1, 2, 3, 4]))
        self.assertEqual(desk.looked_for_nothing(), 6)
        found.append(("8", PLATE, 1, 15_000))
        self.assertEqual((desk.go_round(), desk.looked_for_nothing()), (3, 0), "it found something")

    def test_not_again_at_once(self):
        self.assertNotIn("browse_shops", self.options(seen=True))

    def test_what_suits_is_bought(self):
        self.assertGreater(self.options(seen=True, offer=15_000)["shop_buy"], 0.95)
        self.assertNotIn("shop_buy", self.options(seen=True, offer=90_000))

    def test_the_walk_over_the_stores(self):
        desk = self.desk(character())
        looked = []
        shops = [{"object_id": n, "name": str(n)} for n in range(10)]
        browser = SimpleNamespace(**memory(range(6)), shops_near=lambda _k=None: shops,
                                  look=lambda oid: looked.append(oid))  # none opens
        desk.browser, desk.session.idle = browser, lambda _s: None
        self.assertEqual(desk.browse(stop=lambda: True), 0)
        self.assertEqual(looked, [])
        desk.browse()
        self.assertEqual(looked, [6, 7, 8, 9])  # the farther ones too, after the near ones were seen
        desk.browse()
        self.assertEqual(looked, [6, 7, 8, 9])


class OtherMarketTest(MarketCase):
    def test_after_a_stay_in_vain_the_next_town(self):
        session = character(town="Gludio", level=45)
        desk = self.desk(session)
        self.assertEqual(desk.other_market(), "")
        desk._no_sale["Gludio"] = time.time()
        first = desk.other_market()
        self.assertNotIn(first, ("", "Gludio"))
        desk._no_sale[first] = time.time()
        self.assertNotIn(desk.other_market(), ("", "Gludio", first))
        desk._no_sale = {town: time.time() for town in MARKETS}
        self.assertEqual(desk.other_market(), "")
        desk._no_sale = {"Gludio": time.time() - NO_SALE_S - 1}
        self.assertEqual(desk.other_market(), "")

    def test_what_a_stay_must_sell(self):
        for sold, moves in ((0, True), (5, True), (20, False)):
            desk = self.desk(character(town="Gludio", level=45))
            listed = [{"item_id": PLATE, "count": 100, "price": 10}]
            deals = [{"item_id": PLATE, "count": sold, "time": 0.0, "side": "sold"}] if sold else []
            desk.session.settle_bag = lambda: None
            desk.open_sell = lambda *_: True
            desk.shop = SimpleNamespace(listed=listed, price=lambda _i: 10, sit=lambda *_: deals)
            with mock.patch("l2_agent.market.desk.VAIN_FROM_S", 0.0):
                desk.market_sell()
            self.assertEqual("Gludio" in desk._no_sale, moves, sold)


class SellingLikedTest(unittest.TestCase):
    """Goods worth a store win against a middling quest (0.55) and the hunt, whatever they bring."""

    def options(self, economy=0.5, on_market=True, gain=2000.0, order=None, lacks=(), sat_ago=1e9, wares=0.0,
                known=True, vain=0.0, sat=False, elsewhere=0.0, serves=(), ordered=None,
                breaks=(), piece=None, broken_off=(0, 0.0)):
        desk = SimpleNamespace(
            wanting={}, unseen=lambda *_: [], bargains=lambda: [], view=lambda: SimpleNamespace(minute_value=500.0),
            vain=lambda: vain, looked_for_nothing=lambda: 0,
            craft=SimpleNamespace(to_learn=lambda: [], order=lambda: order, wares=lambda: wares,
                                  crystals=SimpleNamespace(piece=lambda: piece)),
            service=SimpleNamespace(offers=lambda: list(serves), hoped=lambda _offers: 9000.0, vain=lambda: 0.0),
            orders=SimpleNamespace(ready=lambda: ordered), town="Gludin", stockroom=SimpleNamespace(known=known), plan=lambda **_: [1],
            minutes_left=lambda: 120.0, market_spot=lambda: (0, 0) if on_market else None,
            chosen=lambda way: [1] if way == "market_sell" else [], to_stow=set, gain=lambda _way: gain,
            trip_gain=lambda: elsewhere if on_market else gain, buy_items=lambda: list(lacks))
        player = SimpleNamespace(
            market=desk, session=SimpleNamespace(position=(0, 0, 0)), in_fight=False, handover=None, _asks_buffs=lambda: False,
            _kept_for_work=lambda: False, _to_break=lambda: list(breaks), _broken_off=broken_off, _must_shop=lambda: False,
            cfg=SimpleNamespace(craft_service=bool(serves)), _bought_at=time.time() - sat_ago, _sat=sat,
            persona=SimpleNamespace(economy=economy, openness=0.5, conscientiousness=0.5),
            traveller=SimpleNamespace(town=SimpleNamespace(contains=lambda *_: True)))
        return {o.step[0]: o.score for o in Character._market_options(player)}

    def test_a_crafter_looks_into_its_warehouse_once(self):
        self.assertGreater(self.options(known=False)["stockroom"], 0.7)
        self.assertNotIn("stockroom", self.options())

    def test_crystals_for_sale(self):
        self.assertFalse({"crystallize", "crystals"} & set(self.options()))
        self.assertGreater(self.options(breaks=[1])["crystallize"], 0.7)
        self.assertGreater(self.options(piece=(40, 25080, 3000.0))["crystals"], 0.0)

    def test_a_store_here(self):
        self.assertGreater(self.options()["market_sell"], 0.6)
        self.assertGreater(self.options(economy=1.0)["market_sell"], self.options(economy=0.0)["market_sell"])

    def test_not_again_at_once_after_a_stay_in_vain(self):
        """2026-12-27: whoever sold nothing in twenty minutes sat down again a minute later, four times in a row."""
        first, second, third = (self.options(vain=n)["market_sell"] for n in (0.0, 1.0, 2.0))
        self.assertLess(second, 0.5)  # the hunt's turn
        self.assertLess(third, second)
        self.assertGreater(self.options(vain=3.0, wares=1.0)["market_sell"], first)  # a crafter's work is to sell

    def test_the_way_to_a_market(self):
        self.assertGreater(self.options(on_market=False, gain=5000.0)["market_trip"], 0.6)
        self.assertLess(self.options(on_market=False, gain=200.0)["market_trip"], 0.5)

    def test_a_better_market_than_this_one(self):
        """2026-12-28: with a full shelf the store was at 1, the way at 0.85: no crafter ever moved on."""
        options = self.options(wares=1.0, gain=1e6, economy=0.6, elsewhere=1e6)
        self.assertGreater(options["market_trip"], options["market_sell"])
        self.assertGreater(options["market_sell"], 0.5)

    def test_work_for_sale(self):
        order = SimpleNamespace(own=False, gain=500.0, recipe=SimpleNamespace(id=20))
        self.assertGreater(self.options(order=order)["craft"], 0.6)
        after = self.options(order=order, sat=True, wares=0.5)  # it sat with half a shelf: now it makes the rest
        self.assertGreater(after["craft"], after["market_sell"])

    def test_a_batch_broken_off_goes_on(self):
        order = SimpleNamespace(own=False, gain=1.0, recipe=SimpleNamespace(id=20))
        plain = self.options(order=order, economy=0.2)["craft"]
        self.assertGreater(self.options(order=order, economy=0.2, broken_off=(20, time.time() - 60.0))["craft"], plain)
        for other in ((21, time.time()), (20, time.time() - 7200.0)):
            self.assertEqual(self.options(order=order, economy=0.2, broken_off=other)["craft"], plain)

    def test_a_full_shelf_does_not_keep_it_from_work(self):
        """2026-12-27: with 4000 soulshots over it sat twice, sold none, and made nothing in half an hour."""
        order = SimpleNamespace(own=False, gain=20_000.0, recipe=SimpleNamespace(id=20))
        before, after = (self.options(order=order, wares=1.0, gain=1e6, economy=0.6, sat=sat) for sat in (False, True))
        self.assertGreater(before["market_sell"], before["craft"])
        self.assertGreater(after["craft"], after["market_sell"] + 0.15)

    def test_a_crafter_with_a_full_shelf(self):
        few, full = (self.options(gain=100.0, wares=w)["market_sell"] for w in (0.0, 1.0))
        self.assertLess(few, 0.6)
        self.assertGreater(full, 0.7)  # over the quests and the work for sale of 2026-12-26

    def test_work_for_others(self):
        self.assertNotIn("craft_service", self.options())
        self.assertNotIn("craft_service", self.options(serves=[1], on_market=False))
        free, stocked = self.options(serves=[1]), self.options(serves=[1], wares=1.0)
        self.assertGreater(free["craft_service"], 0.6)
        self.assertGreater(stocked["market_sell"], stocked["craft_service"] + 0.25)  # what it made is sold first

    def test_a_piece_whose_goods_are_all_there(self):
        self.assertNotIn("craft_order", self.options())
        plan = SimpleNamespace(use="wear", worth=20_000, cost=8000, crafter=SimpleNamespace(town="Dion"))
        options = self.options(ordered=plan)
        self.assertGreater(options["craft_order"], options["market_sell"])

    def test_a_crafter_waits_for_what_it_lacks(self):
        lacks = [(1864, 100, 70)]
        self.assertGreater(self.options(lacks=lacks)["market_buy"], 0.55)
        for other in (self.options(), self.options(lacks=lacks, on_market=False), self.options(lacks=lacks, sat_ago=60.0)):
            self.assertNotIn("market_buy", other)


class ShotsFirstTest(unittest.TestCase):
    def test_out_of_shots_it_goes_for_them_at_once(self):
        """2026-12-27: one saw 1961 soulshots, opened its own store first, and the seller was gone after it."""
        for score, only in ((0.98, True), (0.7, False)):
            options = [Option(("shots",), score), Option(("market_sell",), 0.8), Option(("hunt",), 0.75)]
            me = SimpleNamespace(session=SimpleNamespace(journal=mock.Mock()), mind=None, rng=random.Random(1),
                                 mood=SimpleNamespace(noise=0.2, tilt=0.0, boredom=0.0, fatigue=0.0),
                                 _weighed=lambda options=options: options, _note_passed=lambda *_: None)
            self.assertEqual({Character._choose(me) for _ in range(60)} == {("shots",)}, only)


class AdTest(unittest.TestCase):
    def test_anybody_asks_for_gear_with_the_town(self):
        wants = [{"item_id": PLATE, "name": "Plate", "count": 1, "bid": 9000, "most": 15_000, "slot": "chest"}]
        for town, position in (("Dion", MARKETS["Dion"]), ("", MARKETS["Giran"])):
            talk, lines = MarketTalk(random.Random(3)), []
            link = SimpleNamespace(name="A", talker=None, status={
                "market": {"goods": [], "wants": wants, "town": town}, "position": [position.x, position.y, 0]})
            for hour in range(20):
                lines.append(talk.shout(link, 3600.0 * hour))
            said = [line for line in lines if line]
            self.assertTrue(said)
            self.assertTrue(all("Plate" in line and (town or "Giran") in line for line in said), said)


if __name__ == "__main__":
    unittest.main()

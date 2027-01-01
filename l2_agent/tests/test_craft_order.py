"""
The customer of a craft store: the crafters it knows (:mod:`l2_agent.market.crafters`), what it has made and gathers for
(:mod:`l2_agent.market.craft_wish`) and the order itself (:mod:`l2_agent.market.craft_client`). No server.

Run from ``l2_agent/``: ``python -m unittest tests.test_craft_order``.
"""

import struct
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent import likes
from l2_agent.craft.bill import Step
from l2_agent.craft.recipes import Recipe
from l2_agent.market.craft_client import CraftClient
from l2_agent.market.craft_wish import STUCK_S, CraftWish
from l2_agent.market.crafters import KNOWN_S, SITS_S, KnownCrafters
from l2_agent.store import file_record
from l2_client import packets
from tests.test_craft_shop import BOOTS_RECIPE, Workshops
from tests.test_crafter import BOOTS, SKIN, CrafterCase

SWORD, STEEL, COAL = 5001, 5002, 5003
SWORD_RECIPE = {"id": 40, "item_id": 9002, "name": "mk_sword", "level": 2, "dwarven": True, "success_rate": 60, "product_id": SWORD,
                "product_count": 1, "mp": 90, "hp": 0, "ingredients": [{"item_id": STEEL, "count": 2}, {"item_id": SKIN, "count": 5}]}
STEEL_RECIPE = {"id": 41, "item_id": 9003, "name": "mk_steel", "level": 1, "dwarven": True, "success_rate": 100, "product_id": STEEL,
                "product_count": 1, "mp": 30, "hp": 0, "ingredients": [{"item_id": COAL, "count": 5}]}
COSTS = {SKIN: 150, STEEL: 2000, COAL: 200}
WORTH = {BOOTS: 20_000, SWORD: 30_000}


class Clock:
    now = 1_000_000.0

    def __call__(self):
        return self.now


def wish_of(bag, better=None, risk=0.5, adena=100_000, merchant=(), path=None, clock=None, sells=0.0, **kw):
    clock = clock or Clock()
    prices = SimpleNamespace(npc_buys=lambda i: COSTS.get(i, 1000) // 4, value=lambda i: WORTH.get(i, 0))
    sources = SimpleNamespace(cost=lambda i: COSTS.get(i, 1000), worth=lambda i: WORTH.get(i, 0), prices=prices,
                              merchant=lambda i: COSTS[i] if i in merchant else None)
    s = SimpleNamespace(knowledge=Workshops((BOOTS_RECIPE, SWORD_RECIPE, STEEL_RECIPE)), adena=adena, char=SimpleNamespace(level=25))
    better = {BOOTS: 0.1} if better is None else better
    known = KnownCrafters(clock=clock)
    return CraftWish(s, known, lambda i: better.get(i, 0.0), sources, SimpleNamespace(chance=lambda _i, _base: sells),
                     lambda i: bag.get(i, 0), risk, record=path and file_record(path), clock=clock, **kw)


class CraftersTest(unittest.TestCase):
    def test_they_are_remembered(self):
        with tempfile.TemporaryDirectory() as d:
            clock, path = Clock(), Path(d) / "c.json"
            known = KnownCrafters(file_record(path), clock)
            known.seen("Ann", "Giran", {31: 5000}, 200)
            known = KnownCrafters(file_record(path), clock)
            ann, = known.all()
            self.assertEqual((ann.name, ann.town, ann.fees, known.recipes()), ("Ann", "Giran", {31: 5000}, {31}))
            self.assertTrue(known.sits(ann))
            known.put_off("Ann", 60.0)
            self.assertFalse(known.sits(ann))
            clock.now += 61.0
            self.assertTrue(known.sits(ann))
            clock.now += SITS_S
            self.assertFalse(known.sits(ann))  # not gone to, but what it makes is known still
            self.assertEqual(known.recipes(), {31})
            clock.now += KNOWN_S
            self.assertEqual(known.all(), [])


class WishTest(unittest.TestCase):
    def test_nothing_without_a_crafter_or_a_use(self):
        self.assertIsNone(wish_of({SKIN: 20}).plan())
        wish = wish_of({SKIN: 20}, better={})
        wish.known.seen("Ann", "Giran", {31: 5000}, 200)
        self.assertIsNone(wish.plan())

    def test_it_holds_back_the_goods_and_wants_the_rest(self):
        wish = wish_of({SKIN: 5})
        wish.known.seen("Ann", "Giran", {31: 5000}, 200)
        self.assertEqual(wish.plan().recipe.id, 31)
        self.assertEqual(wish.keeps(), {SKIN: 20})
        (count, most), = wish.lacking().values()
        self.assertEqual(count, 15)
        self.assertTrue(150 < most <= 225)  # it can give more than their worth, the piece bears it
        self.assertIsNone(wish.ready())

    def test_all_there(self):
        wish = wish_of({SKIN: 20})
        wish.known.seen("Ann", "Giran", {31: 5000}, 200)
        plan = wish.ready()
        self.assertEqual((plan.crafter.name, plan.fees, plan.cost, plan.use), ("Ann", 5000, 8000, "wear"))
        self.assertEqual(wish.lacking(), {})
        wish.known.put_off("Ann")
        self.assertIsNone(wish.ready())

    def test_the_rest_from_a_merchant_here(self):
        wish = wish_of({}, merchant=(SKIN,))
        wish.known.seen("Ann", "Giran", {31: 5000}, 200)
        self.assertEqual(wish.to_buy(wish.ready()), {SKIN: 20})
        self.assertEqual(wish.lacking(), {})
        poor = wish_of({}, merchant=(SKIN,), adena=10_000)
        poor.known.seen("Ann", "Giran", {31: 5000}, 200)
        self.assertIsNone(poor.ready())  # 3000 for the goods and the fee: over its share of the purse

    def test_the_cheaper_crafter_and_no_dear_one(self):
        wish = wish_of({SKIN: 20})
        wish.known.seen("Ann", "Giran", {31: 16_000}, 200)
        self.assertIsNone(wish.plan())  # with the skins 19 000: the merchant's boots are as good
        wish.known.seen("Bob", "Giran", {31: 4000}, 60)
        wish.look_again()
        self.assertIsNone(wish.plan())  # has not the MP for it, ever

    def test_a_recipe_that_fails_is_for_the_bold(self):
        bag, better = {STEEL: 2, SKIN: 5}, {SWORD: 0.3}
        for risk, wanted in ((0.4, None), (0.8, 40)):
            wish = wish_of(bag, better, risk)
            wish.known.seen("Ann", "Giran", {40: 5000}, 200)
            plan = wish.plan()
            self.assertEqual(plan and plan.recipe.id, wanted)
        self.assertAlmostEqual(plan.cost, (4750 + 5000) / 0.6)

    def test_the_parts_first(self):
        wish = wish_of({COAL: 10, SKIN: 5}, {SWORD: 0.3}, risk=0.8)
        wish.known.seen("Ann", "Giran", {40: 5000, 41: 300}, 200)
        plan = wish.ready()
        self.assertEqual([(s.recipe.id, s.runs) for s in plan.bill.steps], [(41, 2), (40, 1)])
        self.assertEqual((plan.fees, plan.goods), (5600, {COAL: 10, SKIN: 5}))

    def test_it_does_not_change_its_mind_for_a_little(self):
        better = {BOOTS: 0.1}
        wish = wish_of({SKIN: 5}, better, risk=0.8)
        wish.known.seen("Ann", "Giran", {31: 5000, 40: 3000}, 200)
        self.assertEqual(wish.plan().recipe.id, 31)
        better[SWORD] = 0.13
        wish.look_again()
        self.assertEqual(wish.plan().recipe.id, 31)
        better[SWORD] = 0.6
        wish.look_again()
        self.assertEqual(wish.plan().recipe.id, 40)

    def test_a_hopeless_one_is_given_up(self):
        clock, bag = Clock(), {SKIN: 5}
        with tempfile.TemporaryDirectory() as d:
            wish = wish_of(bag, path=Path(d) / "w.json", clock=clock)
            wish.known.seen("Ann", "Giran", {31: 5000}, 200)
            self.assertIsNotNone(wish.plan())
            clock.now += STUCK_S - 60.0
            bag[SKIN] = 6
            self.assertIsNotNone(wish.plan())
            clock.now += STUCK_S - 60.0
            self.assertIsNotNone(wish.plan())  # it got on half a day ago
            clock.now += 120.0
            self.assertEqual((wish.plan(), wish.keeps()), (None, {}))
            again = wish_of(bag, path=Path(d) / "w.json", clock=clock)
            again.known.seen("Ann", "Giran", {31: 5000}, 200)
            self.assertIsNone(again.plan())

    def test_a_thing_to_sell(self):
        wish = wish_of({SKIN: 20}, better={}, sells=0.8)
        wish.known.seen("Ann", "Giran", {31: 5000}, 200)
        self.assertEqual((wish.plan(), wish.keeps(), wish.ready().use), (None, {}, "sale"))
        wish = wish_of({SKIN: 20}, better={}, sells=0.2)
        wish.known.seen("Ann", "Giran", {31: 5000}, 200)
        self.assertIsNone(wish.ready())

    def test_not_what_it_makes_itself(self):
        wish = wish_of({SKIN: 20}, makes=lambda i: i == BOOTS)
        wish.known.seen("Ann", "Giran", {31: 5000}, 200)
        self.assertIsNone(wish.ready())


class CrafterStore:
    """The session of a customer and the store it clicks: ``works``, what each run comes to."""

    def __init__(self, bag, fee=5000, mp=200, works=(1,), adena=50_000, answer=0):
        self.bag, self.fee, self.mp, self.works, self.adena, self.answer = dict(bag), fee, mp, list(works), adena, answer
        self.craft_jobs, self.system_messages, self.sent, self.settled = [], [], [], 0
        self.shops = {7: {"name": "Ann"}}

    def look(self, _object_id):
        return {"kind": "craft", "mp": self.mp, "max_mp": 200, "items": [{"recipe_id": 31, "price": self.fee}]}

    def item_count(self, item_id):
        return self.bag.get(item_id, 0)

    def send(self, packet):
        self.sent.append(packet[2])

    def transact(self, packet):
        self.sent.append(packet[2])
        if self.answer:
            self.system_messages.append((time.time(), self.answer))
            return
        self.bag[SKIN] -= 20
        self.adena -= self.fee
        self.craft_jobs.append({"time": time.time(), "side": "by", "with": "Ann", "item_id": BOOTS, "count": self.works.pop(0), "fee": self.fee})

    def idle(self, _seconds):
        self.mp += 50

    def goods_gone(self, _now):
        pass

    def settle_bag(self):
        self.settled += 1

    def wait_until(self, predicate, _timeout, step=0.1):
        return bool(predicate())


class ClientTest(unittest.TestCase):
    def order(self, s, runs=1, fee=5000, stop=None):
        self.lines = []
        client = CraftClient(s, s, SimpleNamespace(write=lambda kind, **f: self.lines.append((kind, f))))
        return client.order(7, [Step(Recipe.of(BOOTS_RECIPE), runs)], {31: fee}, stop)

    def test_the_packets(self):
        self.assertEqual(packets.build_recipe_shop_make_info(7, 31)[2:], b"\xb5" + struct.pack("<ii", 7, 31))
        self.assertEqual(packets.build_recipe_shop_make_item(7, 31)[2:], b"\xb6" + struct.pack("<iii", 7, 31, 0))

    def test_an_order(self):
        s = CrafterStore({SKIN: 40}, works=(1, 1))
        got = self.order(s, runs=2)
        self.assertEqual((got.status, got.fees, got.count, len(got.jobs), s.sent, s.settled), ("done", 10_000, 2, 2, [0xB5, 0xB6] * 2, 1))
        (kind, line), = self.lines
        self.assertEqual((kind, line["with"], line["status"], line["fees"]), ("craft_order", "Ann", "done", 10_000))

    def test_a_run_that_fails_costs_the_fee(self):
        got = self.order(CrafterStore({SKIN: 40}, works=(0, 1)), runs=2)
        self.assertEqual((got.status, got.fees, got.count, len(got.jobs)), ("failed", 5000, 0, 1))

    def test_nothing_is_sent_for_another_fee_or_without_the_goods(self):
        for s, why in ((CrafterStore({SKIN: 20}, fee=9000), "dearer"), (CrafterStore({SKIN: 19}), "no goods"),
                       (CrafterStore({SKIN: 20}, adena=100), "no adena")):
            self.assertEqual((self.order(s).status, s.sent), (why, []))

    def test_only_what_is_on_the_list(self):
        s = CrafterStore({SKIN: 20})
        s.look = lambda _o: {"kind": "craft", "mp": 200, "max_mp": 200, "items": [{"recipe_id": 20, "price": 1}]}
        self.assertEqual((self.order(s).status, s.sent), ("not offered", []))  # the server would make it for nothing

    def test_it_waits_for_the_mp(self):
        self.assertEqual(self.order(CrafterStore({SKIN: 20}, mp=10)).status, "done")
        self.assertEqual(self.order(CrafterStore({SKIN: 20}, mp=10), stop=lambda: True).status, "no mp")

    def test_the_server_refuses(self):
        self.assertEqual(self.order(CrafterStore({SKIN: 20}, answer=24)).status, "no mp")


class DeskTest(CrafterCase):
    def desk(self, bag):
        desk = self.crafter(bag, world=Workshops())
        desk.craft = desk.service = None  # a fighter
        desk.stock.products, desk.stock.held_back = set, dict
        desk.session.store_list = None
        desk.order_out()
        desk.orders.better = lambda i: 0.2 if i == BOOTS else 0.0
        desk.crafters.seen("Ann", "Gludin", {31: 2000}, 200)
        return desk

    def test_the_goods_are_not_sold(self):
        desk = self.desk({SKIN: 25})
        self.assertEqual({b.item_id: b.count for b in desk.stock.batches(desk.session.char.items)}, {SKIN: 5})
        self.assertIn(SKIN, desk.held())

    def test_the_rest_is_bought_and_hunted_for(self):
        desk = self.desk({SKIN: 5})
        want = next(w for w in desk.wants() if w["item_id"] == SKIN)
        self.assertEqual((want["count"], want.get("craft")), (15, True))
        self.assertEqual(desk._own_order(), {SKIN: want["most"]})

    def test_an_order(self):
        desk = self.desk({SKIN: 20})
        desk.session.shops = {7: {"name": "Ann", "store": packets.STORE_MANUFACTURE, "x": desk.session.position[0], "y": desk.session.position[1]}}
        desk.close_stores = lambda: True
        worn, ordered = [], []
        desk.wear = lambda: worn.append(1)
        status = ["done"]
        desk.client.order = lambda owner, steps, fees, stop, name: ordered.append((owner, steps[-1].recipe.id, fees)) or SimpleNamespace(
            status=status[0], count=int(status[0] == "done"))
        self.assertTrue(desk.order_craft(desk.orders.ready(), lambda _buy: None))
        self.assertEqual((ordered, worn), ([(7, 31, {31: 2000})], [1]))
        status[0] = "no mp"
        self.assertFalse(desk.order_craft(desk.orders.ready(), lambda _buy: None))
        self.assertIsNone(desk.orders.ready())  # not at once again

    def test_the_crafter_is_gone(self):
        desk = self.desk({SKIN: 20})
        desk.close_stores = lambda: True
        lines = []
        desk.client.log = SimpleNamespace(write=lambda kind, **f: lines.append((kind, f["with"], f["status"])))
        self.assertFalse(desk.order_craft(desk.orders.ready(), lambda _buy: None))
        self.assertIsNone(desk.orders.ready())
        self.assertEqual(lines, [("craft_order", "Ann", "gone")])

    def test_another_fee_is_weighed_at_once(self):
        for fee, still in ((2500, True), (900_000, False)):
            desk = self.desk({SKIN: 20})
            x, y = desk.session.position[:2]
            desk.session.shops = {7: {"name": "Ann", "store": packets.STORE_MANUFACTURE, "x": x, "y": y}}
            desk.close_stores = lambda: True

            def dearer(*_args, desk=desk, fee=fee):
                desk.session.store_list = {"kind": "craft", "store_id": 7, "max_mp": 200, "items": [{"recipe_id": 31, "price": fee}]}
                return SimpleNamespace(status="dearer", count=0)

            desk.client.order = dearer
            self.assertFalse(desk.order_craft(desk.orders.ready(), lambda _buy: None))
            self.assertEqual(desk.orders.ready() is not None, still)

    def test_craft_stores_come_first_on_a_round(self):
        desk, asked = self.desk({}), []
        desk.browse = lambda kind=None, limit=6, stop=None, first=set: asked.append(kind) or 1
        self.assertEqual((desk.go_round(), asked), (2, ["craft", None]))

    def test_a_craft_store_is_looked_into_again_sooner(self):
        desk = self.desk({})
        for kind, known in (("craft", False), ("sell", True)):
            shop = {"object_id": 7, "kind": kind, "title": "t", "x": 1, "y": 1}
            desk.browser.visited(shop, 1000.0)
            self.assertEqual(desk.browser.known(shop, 1000.0 + 700.0), known)


class LikesTest(unittest.TestCase):
    def test_its_own_piece_before_all(self):
        p = SimpleNamespace(economy=0.5)
        self.assertGreater(likes.order(p, "wear", 5000, 500, True), likes.order(p, "wear", 5000, 500, False))
        self.assertGreater(likes.order(p, "wear", 5000, 500, False), likes.order(p, "sale", 5000, 500, True))


if __name__ == "__main__":
    unittest.main()

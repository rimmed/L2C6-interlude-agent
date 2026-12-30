"""
The craft store: its packets, the store of a crafter (:mod:`l2_agent.craft.shop`), its fees (:mod:`l2_agent.craft.service`) and
the look into another one's. No server.

Run from ``l2_agent/``: ``python -m unittest tests.test_craft_shop``.
"""

import struct
import time
import unittest
from types import SimpleNamespace

from l2_agent import likes
from l2_agent.craft import CraftService
from l2_agent.craft.service import NOBODY_CAME, SHARE, Offer
from l2_agent.craft.shop import CraftShop
from l2_agent.market.browse import ShopBrowser
from l2_agent.session import Session
from l2_client import packets

from tests.test_crafter import BOOTS, SHOT, SKIN, SOULSHOT, CrafterCase, World

#: a pair of boots out of skins: worth 20 900, the skins for it 3000
BOOTS_RECIPE = {"id": 31, "item_id": 9001, "name": "mk_leather_boots", "level": 2, "dwarven": True, "success_rate": 100,
                "product_id": BOOTS, "product_count": 1, "mp": 84, "hp": 0, "ingredients": [{"item_id": SKIN, "count": 20}]}


class Workshops(World):
    def __init__(self, rows=(SOULSHOT, BOOTS_RECIPE), **kw):
        super().__init__(**kw)
        self.rows = rows

    def recipes(self, ids=None, item_ids=None, products=None):
        return [r for r in self.rows if r["id"] in (ids or ()) or r["item_id"] in (item_ids or ()) or r["product_id"] in (products or ())]


class Server:
    """Answers the store packets at once, as the server does; one customer orders each time the crafter waits."""

    def __init__(self, book=(20, 31), customers=(), here=True):
        self.char = SimpleNamespace(private_store_type=0, cur_mp=200)
        self.recipe_books, self.craft_jobs, self.system_messages = {True: set(book)}, [], []
        self.position, self.customers, self.here = (0, 0, 0), list(customers), here
        self.sent, self.title, self.listed = [], "", []

    def send(self, packet):
        op, body = packet[2], packet[3:]
        self.sent.append(op)
        if op == 0xB1:
            self.title = body.decode("utf-16le").rstrip("\0")
        elif op == 0xB2:
            count = struct.unpack_from("<i", body)[0]
            self.listed = [struct.unpack_from("<ii", body, 4 + 8 * i) for i in range(count)]
            if self.here:
                self.char.private_store_type = packets.STORE_MANUFACTURE
            else:
                self.system_messages.append((time.time(), 1297))
        elif op == 0xB3:
            self.char.private_store_type = 0

    transact = send

    def idle(self, _seconds):
        pass

    def wait_until(self, predicate, _timeout, step=0.1):
        return bool(predicate())

    def pump(self, _seconds):
        if self.customers:
            self.craft_jobs.append({"time": time.time(), "side": "for", "with": self.customers.pop(0), "item_id": BOOTS,
                                    "count": 1, "fee": 5000})


class PacketsTest(unittest.TestCase):
    def test_requests(self):
        self.assertEqual(packets.build_recipe_shop_list([(20, 500), (31, 7000)])[2:],
                         b"\xb2" + struct.pack("<iiiii", 2, 20, 500, 31, 7000))
        self.assertEqual(packets.build_recipe_shop_quit()[2:], b"\xb3")
        self.assertEqual(packets.build_recipe_shop_msg("x" * 40)[2:], b"\xb1" + ("x" * 29 + "\0").encode("utf-16le"))

    def test_the_store_of_another(self):
        body = b"\xd9" + struct.pack("<iiiii", 77, 120, 200, 5000, 2) + struct.pack("<iiiiii", 20, 0, 500, 31, 0, 7000)
        self.assertEqual(packets.parse_recipe_shop_sell_list(body),
                         {"store_id": 77, "mp": 120, "max_mp": 200, "adena": 5000,
                          "items": [{"recipe_id": 20, "price": 500}, {"recipe_id": 31, "price": 7000}]})

    def test_the_jobs(self):
        s = SimpleNamespace(craft_jobs=[])
        for msg_id, params in ((1145, ["Ann", BOOTS, 5000]), (1147, ["Ann", 156, SHOT, 500]), (1149, ["Ann", BOOTS, 5000]),
                               (1146, ["Bob", BOOTS, 5000]), (1150, ["Bob", BOOTS, 5000]), (1146, ["Bob"]), (559, ["Bob", 1, 2])):
            Session._note_job(s, {"msg_id": msg_id, "params": params}, 1.0)
        self.assertEqual([(j["side"], j["with"], j["item_id"], j["count"], j["fee"]) for j in s.craft_jobs], [
            ("for", "Ann", BOOTS, 1, 5000), ("for", "Ann", SHOT, 156, 500), ("for", "Ann", BOOTS, 0, 5000),
            ("by", "Bob", BOOTS, 1, 5000), ("by", "Bob", BOOTS, 0, 5000)])


def offers(*rows):
    return [Offer(SimpleNamespace(id=i, product_id=p), fee) for i, p, fee in rows]


class CraftShopTest(unittest.TestCase):
    def test_a_stay(self):
        s = Server(customers=["Ann", "Bob"])
        lines = []
        shop = CraftShop(s, SimpleNamespace(write=lambda kind, **f: lines.append((kind, f))))
        self.assertTrue(shop.open(offers((31, BOOTS, 5000)), "крафт Leather Boots"))
        self.assertEqual((s.title, s.listed, shop.is_open), ("крафт Leather Boots", [(31, 5000)], True))
        jobs = shop.sit(1.0, lambda: not s.customers)
        self.assertEqual([j["with"] for j in jobs], ["Ann", "Bob"])
        self.assertFalse(shop.is_open)
        self.assertEqual([k for k, _ in lines], ["store_open", "craft_service", "craft_service", "store_close"])
        self.assertEqual(lines[-1][1]["jobs"], 2)

    def test_only_what_is_in_the_book(self):
        s = Server(book=(31,))
        shop = CraftShop(s)
        self.assertFalse(shop.open(offers((20, SHOT, 500)), "x"))  # the server punishes it
        self.assertEqual(s.sent, [])
        self.assertTrue(shop.open(offers((20, SHOT, 500), (31, BOOTS, 5000)), "x"))
        self.assertEqual(s.listed, [(31, 5000)])

    def test_no_store_here(self):
        shop = CraftShop(Server(here=False))
        self.assertFalse(shop.open(offers((31, BOOTS, 5000)), "x"))
        self.assertEqual(shop.refusal, "no store here")


class ServiceTest(CrafterCase):
    def service(self, bag=None, **kw):
        desk = self.crafter(bag or {}, world=Workshops(), **kw)
        desk.session.recipe_books = {True: {20, 31}}
        return desk, desk.service

    def test_the_fee_is_a_part_of_what_the_customer_saves(self):
        _, service = self.service()
        boots = next(r for r in service.planner.book.known() if r.id == 31)
        saving, fee = service.saving(boots), service.fee(boots)
        self.assertGreater(saving, 10_000)
        self.assertTrue(SHARE[0] * saving * 0.9 <= fee <= SHARE[1] * saving)
        self.assertEqual(fee % 100, 0)  # two digits and zeros

    def test_no_offer_nobody_gains_by(self):
        dear = {**BOOTS_RECIPE, "ingredients": [{"item_id": SKIN, "count": 400}]}
        desk = self.crafter({}, world=Workshops((SOULSHOT, dear)))
        desk.session.recipe_books = {True: {31}}
        self.assertEqual(desk.service.offers(), [])

    def test_not_what_it_cannot_make(self):
        desk, service = self.service()
        self.assertIn(31, [o.recipe.id for o in service.offers()])
        desk.session.char.max_mp = 60
        self.assertNotIn(31, [o.recipe.id for o in service.offers()])

    def test_its_own_work_is_the_floor(self):
        _, service = self.service()
        boots = next(r for r in service.planner.book.known() if r.id == 31)
        self.assertGreater(service.fee(boots, mp_worth=120.0), service.fee(boots))
        self.assertEqual(service.fee(boots, mp_worth=1000.0), 0)  # more than anybody would save by it

    def test_an_empty_stay_lowers_the_fees_and_the_wish(self):
        _, service = self.service()
        boots = next(r for r in service.planner.book.known() if r.id == 31)
        before = service.fee(boots)
        service.stayed(60.0, [])  # called away at once: says little
        self.assertEqual((service.rate, round(service.vain(), 1)), (1.0, 0.1))
        service.stayed(1200.0, [])
        self.assertEqual(service.rate, NOBODY_CAME)
        self.assertLess(service.fee(boots), before)
        service.stayed(1200.0, [{}] * 4)
        self.assertEqual(service.vain(), 0.0)
        self.assertGreater(service.rate, NOBODY_CAME * 1.05)

    def test_it_hopes_for_more_when_somebody_asks(self):
        desk, service = self.service()
        found = service.offers()
        before = service.hoped(found)
        self.assertLess(before, 0.5 * max(o.fee for o in found))
        for name in ("Ann", "Bob"):
            desk.demand.note(BOOTS, "asked", name)
        self.assertGreater(service.hoped(found), 2 * before)

    def test_what_is_asked_for_comes_first(self):
        desk, service = self.service()
        self.assertEqual(service.offers()[0].recipe.id, 31)  # the dearest work gives the store its title
        service.fee = lambda recipe, _mp_worth=0.0: {20: 500, 31: 700}[recipe.id]
        for name in ("Ann", "Bob", "Cid", "Dan"):
            desk.demand.note(SHOT, "asked", name)
        self.assertEqual(service.offers()[0].recipe.id, 20)

    def test_a_stay_on_the_market(self):
        desk, service = self.service()
        opened = []
        desk._go_to_place = lambda: True
        desk.craft_shop.open = lambda found, title: opened.append((found, title)) or True
        desk.craft_shop.sit = lambda _minutes, _stop: [{"item_id": BOOTS, "with": "Ann", "count": 1, "fee": 5000}]
        self.assertTrue(desk.serve())
        (found, title), = opened
        self.assertEqual({o.recipe.id for o in found}, {o.recipe.id for o in service.offers()})
        self.assertLessEqual(len(title), packets.STORE_MSG_MAX)
        self.assertTrue(desk.demand.asked(BOOTS))

    def test_another_place_when_none_is_allowed_here(self):
        desk, _ = self.service()
        tried = []

        def refused(_offers, _title):
            tried.append(1)
            desk.craft_shop.refusal = "no store here"
            return False

        desk._go_to_place = lambda: True
        desk.craft_shop.open = refused
        self.assertFalse(desk.serve())
        self.assertEqual(len(tried), 3)

    def test_out_of_both_stores(self):
        desk, _ = self.service()
        closed = []
        desk.shop.close = lambda: closed.append("shop")
        desk.craft_shop.close = lambda: closed.append("craft") or True
        desk.close_stores()
        self.assertEqual(closed, ["shop", "craft"])

    def test_who_is_no_crafter(self):
        desk = self.crafter({})
        desk.service = None
        self.assertFalse(desk.serve())


class LikesTest(unittest.TestCase):
    def test_its_own_goods_first(self):
        p = SimpleNamespace(economy=0.5)
        self.assertGreater(likes.serve(p, 15_000, 500), likes.browse(SimpleNamespace(economy=0.5, openness=0.5)))
        self.assertLess(likes.serve(p, 15_000, 500, wares=1.0), likes.sell(p, 15_000, 500, wares=1.0))
        self.assertLess(likes.serve(p, 15_000, 500, vain=2.0), 0.2)


class LookTest(unittest.TestCase):
    def test_into_a_craft_store(self):
        shop = {"store": packets.STORE_MANUFACTURE, "name": "Ann", "x": 0, "y": 0, "title": "крафт"}
        s = SimpleNamespace(shops={7: shop}, position=(0, 0, 0), distance=lambda x, y: 0.0, store_list=None, idle=lambda _s: None)
        got = {"store_id": 7, "mp": 90, "max_mp": 200, "adena": 1, "items": [{"recipe_id": 31, "price": 5000}], "kind": "craft"}
        s.send = lambda _p: setattr(s, "store_list", {**got, "received": time.time()})
        s.wait_until = lambda predicate, _timeout: bool(predicate())
        seen, lines = [], []
        browser = ShopBrowser(s, lambda *_: True, SimpleNamespace(see=lambda *a: seen.append(a)),
                              SimpleNamespace(write=lambda kind, **f: lines.append((kind, f["store"], f["items"]))))
        self.assertEqual(browser.look(7)["items"], got["items"])
        self.assertEqual((seen, lines), ([], [("store_seen", "craft", got["items"])]))
        self.assertTrue(browser.known({"object_id": 7, **shop}))


if __name__ == "__main__":
    unittest.main()

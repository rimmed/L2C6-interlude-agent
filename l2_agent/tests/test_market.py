"""
The market without a server: the private store packets (built as the server's Java writes and reads them), the store
state of the session, prices, the bag's batches and the loot decisions.

Run from ``l2_agent/``: ``python -m unittest tests.test_market``.
"""

import math
import random
import struct
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from l2_agent.market.browse import ShopBrowser
from l2_agent.market.disposition import LootDisposition, MarketView
from l2_agent.market.journal import MarketLog
from l2_agent.market.shop import PrivateShop
from l2_agent.market.prices import PriceBook
from l2_agent.market.stock import Batch, StockPolicy
from l2_agent.mind.directives import CommandError, parse_command
from l2_agent.store import file_record
from l2_client import packets


def _s(text: str) -> bytes:
    return text.encode("utf-16-le") + b"\x00\x00"


class Writer:
    """The server's WritableBuffer: little-endian ints, shorts, bytes, doubles, UTF-16 strings."""

    def __init__(self, opcode: int):
        self.b = bytearray([opcode])

    def i(self, *v):
        for x in v:
            self.b += struct.pack("<i", x)
        return self

    def h(self, *v):
        for x in v:
            self.b += struct.pack("<H", x)
        return self

    def c(self, *v):
        self.b += bytes(v)
        return self

    def f(self, *v):
        for x in v:
            self.b += struct.pack("<d", x)
        return self

    def s(self, text):
        self.b += _s(text)
        return self


def char_info(name="Borvik", title="", sitting=True, store=packets.STORE_SELL, pvp=0, karma=0) -> bytes:
    """CharInfo as CharInfo.writeImpl writes it (Interlude)."""
    w = Writer(0x03).i(-80800, 149700, -3040, 0, 268500001).s(name).i(4, 0, 54)
    w.i(*range(12))  # paperdoll
    w.h(0, 0, 0, 0).i(0).h(*[0] * 12).i(0).h(0, 0, 0, 0)
    w.i(pvp, karma, 333, 300, pvp, karma, 120, 80, 50, 50, 0, 0, 0, 0).f(1.0, 1.0, 9.0, 18.0).i(1, 2, 3).s(title)
    w.i(0, 0, 0, 0).i(0).c(0 if sitting else 1, 1, 0, 0, 0, 0, store)
    w.h(0).c(0).i(0).c(0).h(0).i(54).i(500, 500).c(0, 0).i(0).c(0, 0, 0).i(0, 0, 0).i(0xFFFFFF, 0, 0, 0, 0xECF9A2, 0)
    return bytes(w.b)


class PacketTest(unittest.TestCase):
    """Client packets against the server's readImpl, server packets from its writeImpl."""

    def test_set_store_list_sell(self):
        body = packets.build_private_store_list_sell([(101, 5, 300), (102, 1, 9000)])[2:]
        self.assertEqual(body[0], 0x74)
        package, count = struct.unpack_from("<ii", body, 1)
        self.assertEqual((package, count), (0, 2))
        self.assertEqual(len(body) - 9, count * 12)  # BATCH_LENGTH 12: (count * 12) == remaining()
        self.assertEqual(struct.unpack_from("<iii", body, 9), (101, 5, 300))

    def test_set_store_list_buy(self):
        body = packets.build_private_store_list_buy([(1868, 20, 80)])[2:]
        self.assertEqual(body[0], 0x91)
        self.assertEqual(struct.unpack_from("<i", body, 1)[0], 1)
        self.assertEqual(struct.unpack_from("<iHHii", body, 5), (1868, 0, 0, 20, 80))  # id, enchant?, -, count, price
        self.assertEqual(len(body), 5 + 16)

    def test_store_buy_and_sell_requests(self):
        body = packets.build_private_store_buy(7, [(101, 2, 300)])[2:]
        self.assertEqual((body[0], *struct.unpack_from("<iiiii", body, 1)), (0x79, 7, 1, 101, 2, 300))
        body = packets.build_private_store_sell(7, [(55, 1868, 3, 80)])[2:]
        self.assertEqual(body[0], 0x96)
        self.assertEqual(len(body) - 9, 20)  # BATCH_LENGTH 20
        self.assertEqual(struct.unpack_from("<ii", body, 1), (7, 1))

    def test_store_request_sell_fields(self):
        body = packets.build_private_store_sell(7, [(55, 1868, 3, 80)])[2:]
        oid, item_id, _, _, count, price = struct.unpack_from("<iiHHii", body, 9)
        self.assertEqual((oid, item_id, count, price), (55, 1868, 3, 80))

    def test_message_is_cut(self):
        body = packets.build_private_store_msg(True, "продам " + "x" * 40)[2:]
        self.assertEqual(body[0], 0x77)
        text, _ = packets._read_utf16le_string(body, 1)
        self.assertEqual(len(text), packets.STORE_MSG_MAX)
        self.assertEqual(packets.build_private_store_msg(False, "WTB")[2], 0x94)

    def test_manage_and_quit(self):
        self.assertEqual(packets.build_private_store_manage(True)[2:], b"\x73")
        self.assertEqual(packets.build_private_store_manage(False)[2:], b"\x90")
        self.assertEqual(packets.build_private_store_quit(True)[2:], b"\x76")
        self.assertEqual(packets.build_private_store_quit(False)[2:], b"\x93")

    def test_list_sell(self):
        w = Writer(0x9B).i(268500001, 0, 12345, 2)
        for oid, item_id, count, price, ref in ((101, 1868, 10, 90, 100), (102, 1870, 3, 250, 200)):
            w.i(5, oid, item_id, count).h(0, 0, 0).i(0).i(price, ref)
        got = packets.parse_private_store_list_sell(bytes(w.b))
        self.assertEqual((got["store_id"], got["package"], got["adena"]), (268500001, False, 12345))
        self.assertEqual([(i["object_id"], i["item_id"], i["count"], i["price"], i["reference"]) for i in got["items"]],
                         [(101, 1868, 10, 90, 100), (102, 1870, 3, 250, 200)])

    def test_list_buy(self):
        w = Writer(0xB8).i(268500002, 500, 1)
        w.i(55, 1868).h(0).i(7, 100).h(0).i(0).h(5).i(80, 20)
        got = packets.parse_private_store_list_buy(bytes(w.b))
        self.assertEqual(got["store_id"], 268500002)
        self.assertEqual(got["items"][0], {"object_id": 55, "item_id": 1868, "enchant": 0, "count": 7, "reference": 100,
                                           "price": 80, "wanted": 20})

    def test_manage_lists(self):
        w = Writer(0x9A).i(1, 0, 900, 1).i(5, 101, 1868, 10).h(0, 0, 0).i(0, 0).i(1).i(5, 101, 1868, 10).h(0, 0, 0).i(0, 90, 100)
        got = packets.parse_private_store_manage_list_sell(bytes(w.b))
        self.assertEqual((got["items"][0]["item_id"], got["listed"][0]["price"]), (1868, 90))
        w = Writer(0xB7).i(1, 900, 1).i(1868).h(0).i(10, 100).h(0).i(0).h(5).i(1).i(1870).h(0).i(4, 200).h(0).i(0).h(5).i(150, 200)
        got = packets.parse_private_store_manage_list_buy(bytes(w.b))
        self.assertEqual(got["items"][0]["count"], 10)
        self.assertEqual(got["listed"][0], {"item_id": 1870, "count": 4, "reference": 200, "price": 150})

    def test_msg(self):
        got = packets.parse_private_store_msg(bytes(Writer(0x9C).i(42).s("WTS mats").b))
        self.assertEqual(got, {"object_id": 42, "text": "WTS mats"})

    def test_char_info_store(self):
        got = packets.parse_char_info_store(char_info(title="Spoiler", store=packets.STORE_BUY))
        self.assertEqual(got, {"title": "Spoiler", "sits": True, "store": packets.STORE_BUY, "clan_id": 0,
                               "ally_id": 0, "pvp": False, "karma": 0, "rec_have": 0})
        got = packets.parse_char_info_store(char_info(name="Каврон", sitting=False, store=0))
        self.assertEqual((got["sits"], got["store"]), (False, 0))
        got = packets.parse_char_info_store(char_info(name="Каврон", pvp=1, karma=240))
        self.assertEqual((got["pvp"], got["karma"]), (True, 240))

    def test_opcodes_do_not_alias(self):
        names = [p.name for p in packets.GameServerPacket] + [p.name for p in packets.GameClientPacket]
        self.assertIn("PRIVATE_STORE_LIST_BUY", names)
        self.assertIn("REQUEST_PRIVATE_STORE_SELL", names)


class SessionStoreTest(unittest.TestCase):
    """The session keeps the stores in sight, the lists, the deals."""

    def setUp(self):
        from l2_agent.session import Session

        s = Session.__new__(Session)
        s.world = SimpleNamespace(char=SimpleNamespace(object_id=1))
        s.players, s.player_info, s.players_sitting, s.players_seated, s.npcs = {}, {}, set(), set(), {}
        s.shops, s.store_list, s.store_manage, s.own_store_title = {}, None, None, ""
        s.store_deals, s.system_messages = __import__("collections").deque(maxlen=10), []
        s.player_targets, s.chat, s.party = {}, [], None
        s.tracker = SimpleNamespace(heights={})
        self.s = s

    def test_shop_comes_and_goes(self):
        s = self.s
        s._handle(char_info(store=packets.STORE_SELL), 1.0)
        s._handle(bytes(Writer(0x9C).i(268500001).s("WTS mats").b), 1.1)
        self.assertEqual(s.shops[268500001]["title"], "WTS mats")
        self.assertEqual(s.shops[268500001]["store"], packets.STORE_SELL)
        s._handle(char_info(store=0), 2.0)
        self.assertNotIn(268500001, s.shops)

    def test_only_chat_types_of_players(self):
        s = self.s
        s._handle(bytes(Writer(0x4A).i(7, 3).s("Seliora").s("привіт").b), 1.0)
        s._handle(bytes(Writer(0x4A).i(0, 11).s("\u0321").s("\u03d6").b), 1.1)  # the boat's NpcString at login
        self.assertEqual([(c["channel"], c["name"]) for c in s.chat], [("party", "Seliora")])

    def test_deals(self):
        s = self.s
        sold = Writer(0x64).i(380, 3).i(0).s("Kavron").i(3).i(1868).i(1).i(4)
        s._handle(bytes(sold.b), 1.0)
        bought = Writer(0x64).i(559, 2).i(0).s("Borvik").i(3).i(2370)
        s._handle(bytes(bought.b), 2.0)
        self.assertEqual([(d["side"], d["with"], d["item_id"], d["count"]) for d in s.store_deals],
                         [("sold", "Kavron", 1868, 4), ("bought", "Borvik", 2370, 1)])

    def test_the_bag_is_counted_anew_after_a_sale(self):
        """The server shows the seller the buyer's new stack as its own (2742 soulshots that were gone, 2026-12-27)."""
        s, sent = self.s, []
        s.send = sent.append
        s._handle(bytes(Writer(0x64).i(559, 2).i(0).s("Borvik").i(3).i(2370).b), 1.0)
        s._count_bag(9.0)
        self.assertEqual(sent, [], "a purchase needs no look")
        for at in (10.0, 10.3):
            s._handle(bytes(Writer(0x64).i(380, 3).i(0).s("Kavron").i(3).i(1463).i(1).i(4).b), at)
        s._count_bag(10.6)
        self.assertEqual(sent, [], "the purchase may not be over yet")
        s._count_bag(10.9)
        s._count_bag(12.0)
        self.assertEqual(sent, [packets.build_request_item_list()])
        s._handle(bytes([packets.GameServerPacket.ITEM_LIST, 0, 0, 0, 0]), 13.0)
        self.assertEqual(s.bag_at, 13.0)

    def test_goods_given_in_a_trade_too(self):
        s, G = self.s, packets.GameServerPacket
        for own, due in (([], 0.0), ([{"item_id": 1463}], 5.5)):
            s.trade = SimpleNamespace(own=own, other=[])
            s._handle(bytes(Writer(int(G.TRADE_DONE)).i(1).b), 5.0)
            self.assertEqual(s._bag_due, due)


class StoreListTest(unittest.TestCase):
    def test_what_was_sold_on_the_way_is_not_put_up(self):
        """2026-12-27: an earring sold in the chat on the way to the market stood in the list and ended the agent."""
        items = [{"object_id": 1, "item_id": 5437}, {"object_id": 2, "item_id": 5158, "equipped": True}]
        shop = PrivateShop(SimpleNamespace(char=SimpleNamespace(items=items)))
        shop.slots = lambda _sell: 1
        opened = []
        shop._open = lambda sell, title, packet, listed: opened.append(listed) or True
        self.assertTrue(shop.open_sell([(268599771, 1, 7802), (1, 1, 6810), (2, 1, 4564)], "t"))
        self.assertEqual([[i["item_id"] for i in listed] for listed in opened], [[5437]])
        self.assertFalse(shop.open_sell([(268599771, 1, 7802)], "t"))


class Items:
    """A small item table."""

    def __init__(self):
        rows = [
            (57, "Adena", "EtcItem", None, 1, None, None),
            (1060, "Lesser Healing Potion", "EtcItem", "POTION", 20, None, None),
            (1868, "Thread", "EtcItem", "MATERIAL", 100, None, None),
            (1870, "Coal", "EtcItem", "MATERIAL", 200, None, None),
            (1804, "Recipe: Soulshot: D-Grade", "EtcItem", "RECIPE", 5000, None, None),
            (10, "Dagger", "Weapon", None, 138, None, None),
            (1146, "Squire's Shirt", "Armor", None, 26, None, None),
            (7000, "Quest Thing", "EtcItem", None, 0, True, None),
            (7001, "Bound Thing", "EtcItem", "MATERIAL", 300, None, False),
        ]
        self.items = pd.DataFrame(rows, columns=["id", "name", "type", "etcitem_type", "price", "is_questitem",
                                                 "is_tradable"]).set_index("id", drop=False)

    def item_price(self, item_id):
        return int(self.items.at[item_id, "price"]) if item_id in self.items.index else 0

    def item(self, item_id):
        return self.items.loc[item_id].to_dict() if item_id in self.items.index else None


class PriceBookTest(unittest.TestCase):
    """Prices from the NPC floor, the market seen and the persona."""

    def setUp(self):
        self.k = Items()

    def test_floor_and_unseen(self):
        book = PriceBook(self.k, memory=1.0)  # a perfect memory knows the merchant's prices exactly
        self.assertEqual(book.npc_buys(1870), 100)
        self.assertEqual(book.value(1870), 160)  # 0.8 of the reference until seen
        self.assertGreater(book.ask(1870), book.value(1870))
        self.assertGreater(book.bid(1870), book.npc_buys(1870))
        self.assertLess(book.bid(1870), book.ask(1870))

    def test_market_moves_the_value_and_fades(self):
        book, now = PriceBook(self.k, memory=1.0), time.time()
        for _ in range(6):
            book.see(1870, 400, "ask", "Borvik", now=now)
        self.assertAlmostEqual(book.value(1870, now), 220)  # asks alone: not over 1.1 of the reference
        book.see(1870, 380, "deal", "Borvik", now=now)
        self.assertGreater(book.value(1870, now), 330)  # a deal shows the price is real
        later = now + 120 * 24 * 3600  # forgotten (an own deal lasts the longest)
        self.assertEqual(book.value(1870, later), 160)
        self.assertIsNone(book.market(1870, now=later))

    def test_persona_greed(self):
        honest = PriceBook(self.k, economy=0.3, honesty=0.9)
        sly = PriceBook(self.k, economy=0.9, honesty=0.1)
        self.assertGreater(sly.ask(1870), honest.ask(1870))
        self.assertLess(sly.bid(1870), honest.bid(1870))

    def test_best_bid_and_never_below_npc(self):
        book, now = PriceBook(self.k), time.time()
        book.see(1868, 70, "bid", "Kavron", 20, now)
        book.see(1868, 90, "bid", "Dorn", 5, now)
        self.assertEqual(book.best_bid(1868, now).who, "Dorn")
        self.assertGreaterEqual(book.least(1868), book.npc_buys(1868))

    def test_saved(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "p.json"
            book = PriceBook(self.k, record=file_record(path))
            book.see(1870, 300, "deal", "X")
            book.save()
            self.assertEqual(PriceBook(self.k, record=file_record(path)).seen[1870][0].price, 300)

    def test_npc_cap(self):
        book = PriceBook(self.k, sold_by_npc=lambda i: i == 1060)
        for _ in range(5):
            book.see(1060, 500, "ask", "X")
        self.assertLessEqual(book.most(1060), book.npc_sells(1060))


class BrowserTest(unittest.TestCase):
    def test_a_store_that_sold_out_keeps_its_name_in_the_deal(self):
        """The server closes the store with the last piece, so the owner is no longer among the stores after the deal."""
        shots, seen, bag = 1463, [], {}
        s = SimpleNamespace(shops={7: {"name": "Borvik", "x": 0, "y": 0}}, adena=100_000,
                            item_count=lambda i: bag.get(i, 0), wait_until=lambda ready, _s: ready())

        def deal(_body):
            bag[shots] = 859
            s.shops.clear()

        s.transact = deal
        prices = SimpleNamespace(see=lambda *a: seen.append(a))
        browser = ShopBrowser(s, lambda *_: True, prices)
        browser.look = lambda _o: {"kind": "sell", "package": False,
                                   "items": [{"object_id": 1, "item_id": shots, "count": 859, "price": 11}]}
        self.assertEqual(browser.buy(7, {shots: 2000}, {shots: 11}), {shots: 859})
        self.assertEqual(seen, [(shots, 11, "deal", "Borvik", 859)])


    def test_a_store_it_did_not_get_to_is_not_clicked(self):
        """2026-12-26: 8 of 107 looks ended in "did not open": the click came from a thousand units off."""
        sent = []
        s = SimpleNamespace(shops={7: {"name": "vosaigal", "x": 2000, "y": 0}}, position=(0, 0, 0), store_list=None,
                            distance=lambda x, y: math.hypot(x, y), send=sent.append, wait_until=lambda ready, _s: ready())
        self.assertIsNone(ShopBrowser(s, lambda *_: False, SimpleNamespace()).look(7))
        self.assertEqual(sent, [])
        s.shops[7]["x"] = 200  # beside a store in a crowd
        ShopBrowser(s, lambda *_: False, SimpleNamespace()).look(7)
        self.assertEqual(len(sent), 2)


class StockTest(unittest.TestCase):
    """What may go and what stays."""

    def test_batches(self):
        policy = StockPolicy(Items().item, keep={1060}, craft_level=lambda: 2)
        bag = [{"item_id": 57, "object_id": 1, "count": 9000}, {"item_id": 1060, "object_id": 2, "count": 20},
               {"item_id": 1868, "object_id": 3, "count": 10}, {"item_id": 1804, "object_id": 4, "count": 1},
               {"item_id": 10, "object_id": 5, "count": 1, "equipped": True}, {"item_id": 1146, "object_id": 6, "count": 1},
               {"item_id": 7000, "object_id": 7, "count": 1}, {"item_id": 7001, "object_id": 8, "count": 1}]
        batches = {b.item_id: b for b in policy.batches(bag)}
        self.assertEqual(set(batches), {1868, 1804, 1146})
        self.assertEqual(batches[1868].kind, "material")
        self.assertGreater(batches[1868].need, StockPolicy(Items().item, craft_level=lambda: 1).need(1868, "material"))
        self.assertEqual(batches[1146].kind, "gear")

    def test_wanted(self):
        self.assertEqual(StockPolicy.wanted({1463: 200}, {1463: 1000, 1060: 10}), {1463: 800, 1060: 10})


def persona(**kw):
    traits = {"conscientiousness": 0.5, "stability": 0.5, "risk": 0.5, "honesty": 0.5}
    motives = {"economy": 0.5}
    for k, v in kw.items():
        (motives if k == "economy" else traits)[k] = v
    return traits, motives


class DispositionTest(unittest.TestCase):
    """The four ways and the persona's pull."""

    def setUp(self):
        self.k = Items()

    def decide(self, batch, view, book=None, seed=1, **kw):
        traits, motives = persona(**kw)
        book = book or PriceBook(self.k, motives["economy"], traits["honesty"])
        return LootDisposition(book, traits, motives, random.Random(seed)).decide(batch, view)

    def test_small_junk_goes_to_the_merchant(self):
        d = self.decide(Batch(1146, 6, 1, "Squire's Shirt", "gear"), MarketView(True, 0, 120, 1000))
        self.assertEqual(d.path, "npc_sell")
        self.assertEqual(set(d.scores), {"npc_sell", "market_sell", "keep"})

    def test_a_good_buy_store_wins_for_the_impatient(self):
        book, now = PriceBook(self.k), time.time()
        book.see(1870, 190, "bid", "Kavron", 500, now)
        d = self.decide(Batch(1870, 3, 200, "Coal", "material", 0.1), MarketView(True, 0, 120, 1000), book,
                        conscientiousness=0.1, stability=0.1)
        self.assertEqual(d.path, "sell_to_buyshop")
        self.assertEqual((d.target, d.price), ("Kavron", 190))

    def test_a_crafter_keeps_materials(self):
        d = self.decide(Batch(1870, 3, 200, "Coal", "material", 0.6), MarketView(True, 0, 120, 1000))
        self.assertEqual(d.path, "keep")

    def test_a_trader_sits_with_valuable_goods(self):
        d = self.decide(Batch(1804, 4, 3, "Recipe", "recipe", 0.0), MarketView(True, 0, 120, 100, offline=True), economy=0.9,
                        conscientiousness=0.8, stability=0.8, risk=0.9)
        self.assertEqual(d.path, "market_sell")
        self.assertGreater(d.price, PriceBook(self.k).npc_buys(1804))

    def test_no_store_at_the_end_of_the_session(self):
        d = self.decide(Batch(1804, 4, 3, "Recipe", "recipe"), MarketView(True, 0, 5, 100), economy=0.9)
        self.assertNotIn("market_sell", d.scores)

    def test_people_differ(self):
        batch, view = Batch(1870, 4, 40, "Coal", "recipe", 0.1), MarketView(True, 1, 120, 300, offline=True)
        paths = {self.decide(batch, view, seed=i, economy=e, conscientiousness=c, stability=c, risk=r).path
                 for i, (e, c, r) in enumerate([(0.9, 0.9, 0.9), (0.1, 0.1, 0.9), (0.2, 0.9, 0.05)])}
        self.assertGreaterEqual(len(paths), 2)

    def test_line_and_plan(self):
        traits, motives = persona()
        disposition = LootDisposition(PriceBook(self.k), traits, motives, random.Random(3))
        batches = [Batch(1870, 4, 40, "Coal", "material"), Batch(1868, 3, 50, "Thread", "material")]
        decisions = disposition.plan(batches, MarketView(True, 0, 120, 100))
        line = decisions[0].line()
        self.assertEqual(line["item_id"], 1870)
        self.assertIn(line["path"], line["scores"])
        with tempfile.TemporaryDirectory() as d:
            log = MarketLog("Test", Path(d))
            log.write("decision", **line)
            self.assertEqual(log.read()[0]["path"], line["path"])


class CommandTest(unittest.TestCase):
    """The mind's market commands."""

    def test_shop_commands(self):
        ok = parse_command({"kind": "shop_open", "args": {"kind": "buy", "items": [{"item_id": 1868, "count": 20,
                                                                                    "price": 80}]}, "why": "t"})
        self.assertEqual(ok.kind, "shop_open")
        parse_command({"kind": "shop_open", "args": {"kind": "sell"}, "why": "t"})
        parse_command({"kind": "offline_shop", "args": {}, "why": "t"})
        parse_command({"kind": "deal", "args": {"player": "X", "give": [{"item_id": 57, "count": 5}]}, "why": "t"})
        for bad in (["57"], [57], [{"item_id": 57}]):
            with self.assertRaises(CommandError):
                parse_command({"kind": "deal", "args": {"player": "X", "give": bad}, "why": "t"})
        with self.assertRaises(CommandError):  # as the model wrote it once
            parse_command({"kind": "offline_shop", "args": {"kind": "ss", "items": [5001]}, "why": "t"})
        parse_command({"kind": "shop_sell_to", "args": {"buyer": "Kavron", "item_id": 1868}, "why": "t"})
        parse_command({"kind": "deposit", "args": {"item_ids": [1868]}, "why": "t"})
        for bad in ({"kind": "trade"}, {"kind": "buy"}, {"kind": "buy", "items": [{"item_id": 1, "count": 0, "price": 5}]},
                    {"kind": "sell", "minutes": 999}):
            with self.assertRaises(CommandError):
                parse_command({"kind": "shop_open", "args": bad, "why": "t"})


if __name__ == "__main__":
    unittest.main()


class LogParserTest(unittest.TestCase):
    """The server's STORE lines and ``| store`` block, as the parser reads them."""

    def test_store_lines(self):
        from l2_NN.tools import playeraction_v2 as v2

        line = ("2026.12.20 13:20:01.100 Borvik STORE deal sold Thread[1868] x4 @90 with Kavron store sell"
                " | store sell n2; Thread[1868] x6 @90; Coal[1870] x3 @250 | me L28 hp 900/900 mp 300/300 cp 600/600"
                " @-80800,149700,-3040 h0 wt12.0 sit")
        m = v2.LINE.match(line)
        self.assertEqual(m.group("event"), "STORE")
        payload, blocks = v2.split_tail(m.group("rest"))
        event = v2.parse_store_event(payload)
        self.assertEqual((event["event"], event["side"], event["item_id"], event["count"], event["price"], event["with"]),
                         ("deal", "sold", 1868, 4, 90, "Kavron"))
        store = v2.parse_store(blocks["store"])
        self.assertEqual((store["type"], store["size"], store["items"][1]["price"]), ("sell", 2, 250))
        opened = v2.parse_store_event("open buy offline msg WTB mats, coal")
        self.assertEqual((opened["type"], opened["offline"], opened["title"]), ("buy", True, "WTB mats, coal"))
        self.assertEqual(v2.parse_store_event("close sell empty")["reason"], "empty")
        self.assertIsNone(v2.parse_store_event("deal sold nonsense"))

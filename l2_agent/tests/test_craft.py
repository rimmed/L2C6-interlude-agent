"""
Learning recipes, breaking gear and crafting (:mod:`l2_agent.craft`) against a small copy of the server's rules.

Run from ``l2_agent/``: ``python -m unittest tests.test_craft``.
"""

import struct
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent.craft import RecipeBook, Workshop
from l2_agent.craft.workshop import TRIES
from l2_agent.journal import FAILED, INTERRUPTED, OK, REFUSED, Journal
from l2_agent.testing import craft_test
from l2_client import packets

SCROLL, SHOT, ORE, CRYSTAL, SWORD = 1804, 1463, 1785, 1458, 129
ROW = {"id": 20, "item_id": SCROLL, "name": "mk_soulshot_d", "level": 2, "dwarven": True, "success_rate": 100,
       "product_id": SHOT, "product_count": 156, "mp": 40, "hp": 0,
       "ingredients": [{"item_id": ORE, "count": 3}, {"item_id": CRYSTAL, "count": 1}]}


class Knowledge:
    def recipes(self, ids=None, item_ids=None, products=None):
        return [ROW] if SCROLL in (item_ids or ()) or SHOT in (products or ()) else []

    def item(self, item_id):
        return {SWORD: {"type": "Weapon", "crystal_type": "D"}, 1: {"type": "Weapon", "crystal_type": None},
                2: {"type": "Armor", "crystal_type": "C"}}.get(item_id)


class Server:
    """A session whose server answers at once, by the rules of RecipeManager and RequestCrystallizeItem."""

    def __init__(self, bag, craft=2, crystallize=1, mp=200, known=(), journal=None):
        self.knowledge, self.journal = Knowledge(), journal or Journal()
        self.char = SimpleNamespace(items=[{"object_id": 100 + i, "item_id": i, "count": n} for i, n in bag.items()],
                                    skills=[{"id": 172, "level": craft}, {"id": 248, "level": crystallize}],
                                    cur_mp=mp, max_mp=200)
        self.radar = {}
        self.world = SimpleNamespace(sitting=False, dead=False,
                                     char=SimpleNamespace(radar=SimpleNamespace(entries=self.radar)))
        self.system_messages, self.fighting = [], False
        self.recipe_books, self.book = {}, set(known)
        self.fails = self.deaf = False
        self.cheated = 0
        self.asked = 0
        self.rests = self.sat = 0

    def item_count(self, item_id):
        return sum(i["count"] for i in self.items_of(item_id))

    def items_of(self, item_id):
        return [i for i in self.char.items if i["item_id"] == item_id]

    def add(self, item_id, count):
        rows = self.items_of(item_id)
        if rows:
            rows[0]["count"] += count
        else:
            self.char.items.append({"object_id": 100 + item_id, "item_id": item_id, "count": count})
        self.char.items = [i for i in self.char.items if i["count"] > 0]

    def wait_until(self, predicate, timeout, step=0.1):
        return bool(predicate())

    def idle(self, seconds):
        if self.world.sitting:
            self.rests += 1
            self.char.cur_mp = min(self.char.cur_mp + 10, self.char.max_mp)

    def transact(self, packet):
        self.send(packet)

    def send(self, packet):
        op, args = packet[2], packet[3:]
        if op == 0x45:
            self.world.sitting = not self.world.sitting
            self.sat += self.world.sitting
        elif self.deaf:
            return
        elif op == 0xAC:
            self.recipe_books[struct.unpack_from("<i", args)[0] == 0] = set(self.book)
        elif op == 0x14:
            self.add(SCROLL, -1)
            self.book.add(20)
        elif op == 0x72:
            item = next(i for i in self.char.items if i["object_id"] == struct.unpack_from("<i", args)[0])
            self.add(item["item_id"], -1)
            self.add(CRYSTAL, 9)
        elif op == 0xAF:
            if self.asked:  # a trade or a party somebody asks for
                self.asked -= 1
            elif self.fighting:
                self.system_messages.append((time.time(), 1135))
            elif struct.unpack_from("<i", args)[0] not in self.book:
                self.cheated += 1
            elif self.char.cur_mp >= 40 and self.item_count(ORE) >= 3 and self.item_count(CRYSTAL):
                self.char.cur_mp -= 40
                self.add(ORE, -3)
                self.add(CRYSTAL, -1)
                self.add(SHOT, 0 if self.fails else 156)


def hands(s):
    book = RecipeBook(s.knowledge, s)
    return book, Workshop(book, s), book.by_item(SCROLL)


class PacketsTest(unittest.TestCase):
    def test_book(self):
        body = b"\xd6" + struct.pack("<iiiiiii", 0, 200, 2, 20, 1, 317, 2)
        self.assertEqual(packets.parse_recipe_book(body), {"dwarven": True, "max_mp": 200, "recipes": [20, 317]})
        self.assertEqual(packets.parse_recipe_book(b"\xd6" + struct.pack("<iii", 1, 200, 0))["dwarven"], False)

    def test_requests(self):
        self.assertEqual(packets.build_recipe_book_open(False)[2:], b"\xac" + struct.pack("<i", 1))
        self.assertEqual(packets.build_recipe_make_self(20)[2:], b"\xaf" + struct.pack("<i", 20))


class RecipeBookTest(unittest.TestCase):
    def test_learns_from_the_bag_once(self):
        s = Server({SCROLL: 2})
        book, _, recipe = hands(s)
        self.assertTrue(book.learn(recipe))
        self.assertTrue(book.learn(recipe))
        self.assertEqual((s.item_count(SCROLL), book.knows(recipe)), (1, True))

    def test_a_scavenger_keeps_the_recipe(self):
        s = Server({SCROLL: 1}, craft=1)
        book, _, recipe = hands(s)
        self.assertFalse(book.learn(recipe))
        self.assertEqual(s.item_count(SCROLL), 1)
        self.assertIn("needs 2", book.refusal(recipe))

    def test_what_makes_a_soulshot(self):
        book, _, recipe = hands(Server({}))
        self.assertEqual(book.making(SHOT), [recipe])
        self.assertEqual(recipe.ingredients, ((ORE, 3), (CRYSTAL, 1)))


class WorkshopTest(unittest.TestCase):
    def test_from_the_sword_to_the_shots(self):
        s = Server({SCROLL: 1, ORE: 100, SWORD: 1})
        book, shop, recipe = hands(s)
        self.assertTrue(book.learn(recipe))
        self.assertEqual(shop.crystallize(s.items_of(SWORD)[0]), 9)
        self.assertEqual(shop.possible(recipe), 9)
        made = shop.craft(recipe, 9)
        self.assertEqual((made.runs, made.pieces, made.stopped), (9, 9 * 156, ""))
        self.assertEqual((s.item_count(SHOT), s.item_count(ORE), s.item_count(CRYSTAL)), (9 * 156, 73, 0))
        self.assertFalse(s.world.sitting)
        self.assertEqual(s.sat, 1)  # one long rest, not one before each run

    def test_never_asks_for_a_recipe_it_does_not_know(self):
        s = Server({ORE: 9, CRYSTAL: 3})
        _, shop, recipe = hands(s)
        self.assertEqual((shop.craft(recipe).stopped, s.cheated), ("recipe not known", 0))

    def test_stops_when_the_materials_are_gone(self):
        s = Server({ORE: 7, CRYSTAL: 5}, known={20})
        _, shop, recipe = hands(s)
        made = shop.craft(recipe, 5)
        self.assertEqual((made.runs, made.stopped), (2, "no materials"))

    def test_a_monster_ends_the_rest(self):
        s = Server({ORE: 30, CRYSTAL: 10}, known={20}, mp=50)
        _, shop, recipe = hands(s)
        made = shop.craft(recipe, 5, interrupted=lambda: s.rests >= 3)
        self.assertEqual((made.runs, made.stopped, s.world.sitting), (1, "interrupted", False))

    def test_the_interruption_as_a_plain_argument(self):
        s = Server({ORE: 30, CRYSTAL: 10}, known={20})
        _, shop, recipe = hands(s)
        self.assertEqual(shop.craft(recipe, 2, lambda: False).runs, 2)  # as Character._do_craft gives it

    def test_a_store_while_it_rests(self):
        for sold_out in (False, True):
            s = Server({ORE: 30, CRYSTAL: 10}, known={20}, mp=50)
            _, shop, recipe = hands(s)
            kept, server_idle = [], s.idle
            s.char.private_store_type = 0

            def stall(open_, s=s, kept=kept):
                kept.append(open_)
                s.char.private_store_type, s.world.sitting = int(open_), open_
                return open_

            def idle(seconds, s=s, server_idle=server_idle, sold_out=sold_out):
                server_idle(seconds)
                if sold_out and s.char.private_store_type:  # the server closes it and the character stands up
                    s.char.private_store_type, s.world.sitting = 0, False

            shop.stall, s.idle = stall, idle
            made = shop.craft(recipe, 5)
            self.assertEqual((made.runs, kept[:2], len(kept) % 2), (5, [True, False], 0), made.stopped)
            self.assertEqual(s.sat > 0, sold_out)  # it sits down for the rest of the rest

    def test_the_store_closes_when_its_goods_are_promised(self):
        s = Server({ORE: 30, CRYSTAL: 10}, known={20}, mp=50)
        _, shop, recipe = hands(s)
        kept = []

        def stall(open_):
            kept.append(open_)
            s.char.private_store_type, s.world.sitting = int(open_), open_
            return open_

        shop.stall, shop.stall_over = stall, lambda: s.rests >= 2
        self.assertEqual(shop.craft(recipe, 5).runs, 5)
        self.assertEqual(kept[:2], [True, False])
        self.assertGreater(s.sat, 0)  # the rest of the rest without one

    def test_an_attack_ends_the_rest(self):
        s = Server({ORE: 30, CRYSTAL: 10}, known={20}, mp=50)
        _, shop, recipe = hands(s)

        def monster_comes():
            if s.rests >= 3:
                s.radar[1] = {"attacking_me_until": time.time() + 5}
            return False

        made = shop.craft(recipe, 5, interrupted=monster_comes)
        self.assertEqual((made.runs, made.stopped, s.world.sitting), (1, "in combat", False))
        self.assertLessEqual(s.rests, 4)

    def test_what_killed_it_far_away_does_not_hold_up_the_work_in_town(self):
        s = Server({ORE: 30, CRYSTAL: 10}, known={20})
        s.distance = lambda x, y: float(x)
        _, shop, recipe = hands(s)
        for away, runs in ((40_000, 2), (300, 0)):
            s.radar[1] = {"attacking_me_until": time.time() + 5, "x": away, "y": 0}
            self.assertEqual(shop.craft(recipe, 2).runs, runs)

    def test_the_server_refuses_in_combat(self):
        s = Server({ORE: 30, CRYSTAL: 10}, known={20})
        s.fighting = True  # hit a moment ago: nothing attacks any more, but the server still counts it as combat
        _, shop, recipe = hands(s)
        made = shop.craft(recipe, 2)
        self.assertEqual((made.runs, made.stopped, s.item_count(ORE)), (0, "in combat", 30))

    def test_somebody_asks_for_a_trade_meanwhile(self):
        for asked, runs, why in ((TRIES - 1, 2, ""), (TRIES, 0, "no answer")):
            s = Server({ORE: 30, CRYSTAL: 10}, known={20})
            s.asked = asked
            _, shop, recipe = hands(s)
            made = shop.craft(recipe, 2)
            self.assertEqual((made.runs, made.stopped), (runs, why))

    def test_a_failed_attempt_costs_the_materials(self):
        s = Server({ORE: 6, CRYSTAL: 2}, known={20})
        s.fails = True
        _, shop, recipe = hands(s)
        made = shop.craft(recipe, 2)
        self.assertEqual((made.runs, made.pieces, s.item_count(ORE)), (2, 0, 0))

    def test_a_recipe_that_takes_nearly_the_whole_bar(self):
        s = Server({ORE: 6, CRYSTAL: 2}, known={20}, mp=0)
        s.char.max_mp = 40
        _, shop, recipe = hands(s)
        self.assertEqual(shop.craft(recipe, 2).runs, 2)
        s.char.max_mp = 39
        self.assertIn("39 at most", shop.craft(recipe).stopped)

    def test_what_it_can_break(self):
        s = Server({SWORD: 1, 1: 1, 2: 1})
        _, shop, _ = hands(s)
        crystal = {i["item_id"]: shop.crystal_of(i) for i in s.char.items}
        self.assertEqual(crystal, {SWORD: CRYSTAL, 1: None, 2: None})  # no grade; C grade is too much for level 1
        self.assertIsNone(shop.crystal_of({**s.items_of(SWORD)[0], "equipped": True}))
        s.char.skills = []
        self.assertIsNone(shop.crystal_of(s.items_of(SWORD)[0]))

    def test_the_journal_tells_why(self):
        def status(s, interrupted=lambda: False, runs=2):
            _, shop, recipe = hands(s)
            lines = []
            s.journal.write = lines.append
            shop.craft(recipe, runs, interrupted=interrupted)
            return lines[-1]["status"]

        full = {ORE: 30, CRYSTAL: 10}
        self.assertEqual(status(Server(full, known={20})), OK)
        self.assertEqual(status(Server(full)), REFUSED)
        self.assertEqual(status(Server(full, known={20}), lambda: True), INTERRUPTED)
        deaf = Server(full, known={20})
        deaf.recipe_books, deaf.deaf = {True: {20}}, True
        self.assertEqual(status(deaf), FAILED)


class ConverterTest(unittest.TestCase):
    def test_xml(self):
        import xml.etree.ElementTree as ET

        from l2_NN.tools.recipe_xml2parquet import parse_recipe

        xml = ('<item id="20" recipeId="1804" name="mk_soulshot_d" craftLevel="2" type="dwarven" successRate="100">'
               '<ingredient id="1785" count="3" /><ingredient id="1458" count="1" /><production id="1463" count="156" />'
               '<statUse name="MP" value="40" /></item>')
        self.assertEqual(parse_recipe(ET.fromstring(xml)), ROW)

    def test_a_data_folder_without_recipes(self):
        from l2_agent.kbservice.store import KbStore
        from l2_agent.kbservice.tables import KbTables

        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(KbStore(KbTables(Path(d))).recipes(products=[SHOT]), [])


class TeachTest(unittest.TestCase):
    """``craft_test teach``: the rights last for one command, and only for who has no recipe."""

    def teach(self, s, broken=False):
        s.adena, s.char.level, s.close = 1000, 25, lambda: None
        self.access, self.given = [0], []

        def sql(query):
            if query.startswith("UPDATE"):
                self.access.append(0)
            return "Gnom" if "char_name FROM" in query else str(self.access[-1])

        def command(_s, text, _wait):
            self.given.append((self.access[-1], text))
            if broken:
                raise ConnectionError
            s.add(SCROLL, 1)

        with mock.patch.multiple(craft_test, _session=lambda *_: s, command=command, time=mock.Mock()), \
                mock.patch.multiple(craft_test.server, sql=sql,
                                    set_access=lambda _n, level: self.access.append(level) or True):
            return craft_test.teach("ptlr131", "soulshot", 0, "")

    def test_given_and_learned_as_a_player(self):
        out = self.teach(Server({}))
        self.assertEqual(self.given, [(craft_test.MASTER, f"create_item {SCROLL} 1")])
        self.assertEqual((out["given"], out["learned"], out["book"], out["in_bag"]), (True, True, [20], 0))
        self.assertEqual(self.access[-1], 0)

    def test_nothing_is_given_to_who_has_it_or_can_not_use_it(self):
        for s, learned in ((Server({}, known=[20]), True), (Server({SCROLL: 1}), True), (Server({}, craft=1), False)):
            out = self.teach(s)
            self.assertEqual((out["learned"], out["given"], self.given, self.access), (learned, False, [], [0]))

    def test_the_rights_go_when_it_breaks(self):
        with self.assertRaises(ConnectionError):
            self.teach(Server({}), broken=True)
        self.assertEqual(self.access, [0, craft_test.MASTER, 0])


if __name__ == "__main__":
    unittest.main()

"""
Which recipes get a place in the book (:mod:`l2_agent.craft.shelf`), at the prices of the game. No server.

Run from ``l2_agent/``: ``python -m unittest tests.test_recipe_shelf``.
"""

import time
import unittest
from dataclasses import replace
from types import SimpleNamespace

from l2_agent.character import Character
from l2_agent.craft import Recipe, RecipeBook
from l2_agent.craft.shelf import SPARE
from l2_client import packets
from tests.test_crafter import _row
from tests.test_gear_craft import DEVOTION, ENCHANTED, HEMP, PARTS, RECIPES, STEM, GearCase, JewelWorld

NECKLACE, OTHER = 44, 45


def item(recipe_id):
    return RECIPES[recipe_id]["item_id"]


class Shop(JewelWorld):
    """The recipes are things of the bag as well."""

    papers = {r["item_id"]: _row(r["item_id"], f"Recipe {n}", etc="RECIPE", price=5000) for n, r in RECIPES.items()}

    def item(self, item_id):
        return self.papers.get(item_id) or super().item(item_id)

    def item_name(self, item_id):
        return self.item(item_id)["name"]

    def item_price(self, item_id):
        return 5000 if item_id in self.papers else super().item_price(item_id)


class ShelfCase(GearCase):
    def shelf(self, bag=(), book=(), places=50, level=3, **kwargs):
        desk = self.smith({item(i): 1 for i in bag}, book=book, level=level, world=Shop(), **kwargs)
        desk.session.storage = {"dwarf_recipes": places + SPARE}
        return desk

    def choice(self, *args, **kwargs):
        c = self.shelf(*args, **kwargs).craft.recipe_choice()
        return {r.id for r in c.learn}, [r.id for r in c.forget], c.spare


class ChoiceTest(ShelfCase):
    def test_what_earns_is_learned_while_there_is_room(self):
        self.assertEqual(self.choice((NECKLACE, *PARTS)), ({NECKLACE, *PARTS}, [], set()))

    def test_what_nobody_would_pay_for_is_not(self):
        desk = self.shelf((NECKLACE,), PARTS)
        now = time.time()
        for n in range(4):  # it is sold for less than it costs
            desk.prices.see(DEVOTION, 3000, "deal", f"P{n}", now=now)
        self.assertEqual(desk.craft.to_learn(), [])
        self.assertEqual(desk.craft.spare_recipes(), {item(NECKLACE)})
        self.assertLess(desk.stock.need(item(NECKLACE), "recipe"), 0.1)

    def test_a_piece_is_not_left_without_its_parts(self):
        """With room for one the parts go together with the necklace, not one after the other."""
        books = self.shelf((), (NECKLACE, *PARTS)).craft.places.value.of(map(Recipe.of, RECIPES.values()))
        ids = {NECKLACE, *PARTS}
        self.assertEqual(books.alone_for(NECKLACE, books.users(ids)), ids)
        self.assertEqual(books.alone_for(34, books.users(ids)), {34, 29})  # the hemp goes into the necklace as well
        self.assertEqual(books.alone_for(NECKLACE, books.users(ids | {OTHER})), {NECKLACE})

    def test_a_part_is_worth_what_it_saves(self):
        craft = self.shelf((), (NECKLACE, *PARTS)).craft
        books = craft.places.value.of(craft.book.known())
        whole = books.total({NECKLACE, *PARTS})
        self.assertGreater(whole, books.total({NECKLACE, 28, 29}))
        self.assertGreater(whole, 0.0)

    def test_of_two_recipes_of_one_thing_the_surer_is_learned(self):
        craft = self.shelf((), PARTS).craft
        sure = Recipe.of(RECIPES[NECKLACE])
        unsure = replace(sure, id=944, item_id=9944, success_rate=60)
        for offered in ([sure, unsure], [unsure, sure]):
            c = craft.places._choose(craft.book.known(), offered)
            self.assertEqual(([r.id for r in c.learn], c.spare), ([NECKLACE], {9944}))
        self.assertGreater(craft.cost(unsure), 1.6 * craft.cost(sure))

    def test_the_one_whose_copies_are_to_be_had(self):
        """Each run uses a copy up: the cheaper work is no good when monsters give only the other recipe."""
        cheap, dear = 9944, 9945
        papers = {i: _row(i, f"Recipe {i}", etc="RECIPE", price=100) for i in (cheap, dear)}
        necklace = Recipe.of(RECIPES[NECKLACE])
        both = [replace(necklace, id=number, item_id=i, ingredients=((HEMP, 15), (STEM, stems), (i, 1)))
                for number, i, stems in ((944, cheap, 1), (945, dear, 3))]
        for given, seen, learned in (([dear], False, 945), ([dear], True, 944), ([cheap, dear], False, 944),
                                     ([], False, 944)):
            craft = self.shelf(places=1).craft
            world = craft.session.knowledge
            world.item_price = lambda i, usual=world.item_price: 100 if i in papers else usual(i)
            world.papers = {**Shop.papers, **papers}
            world.givers = lambda ids, given=given: [{"item_id": i} for i in ids if i in given]
            if seen:
                craft.sources.prices.see(cheap, 100, "ask", "Ann", now=time.time())
            self.assertEqual([r.id for r in craft.places._choose(craft.book.known(), both).learn], [learned], (given, seen))
            craft.session.storage = {"dwarf_recipes": 50}
            learn = craft.places._choose(craft.book.known(), both).learn
            self.assertEqual([r.id for r in learn], [944, 945], "with room for both it works by the one it has a copy of")

    def test_rivals_lower_the_value(self):
        craft = self.shelf((), (NECKLACE, *PARTS)).craft
        before = craft.places.value.of(craft.book.known()).total({NECKLACE, *PARTS})
        price = int(craft._brings(DEVOTION))
        for who in ("Ann", "Bob"):
            craft.sources.prices.see(DEVOTION, price, "ask", who, now=time.time())
        self.assertLess(craft.places.value.of(craft.book.known()).total({NECKLACE, *PARTS}), before)

    def test_the_skill_comes_first(self):
        self.assertEqual(self.choice((NECKLACE,), level=1), (set(), [], set()))  # kept for later, not for sale


class FullBookTest(ShelfCase):
    def values(self, desk, earns, users=None):
        """Books in which each recipe earns ``earns`` by itself."""
        books = SimpleNamespace(total=lambda ids: float(sum(earns.get(i, 0) for i in ids)),
                                users=lambda ids: users or {i: set() for i in ids})
        books.alone_for = lambda i, by: {i} | {j for j, of in by.items() if of and of <= {i}}
        desk.craft.places.value.of = lambda _recipes: books
        c = desk.craft.recipe_choice()
        return {r.id for r in c.learn}, [r.id for r in c.forget]

    def test_only_a_much_better_one_takes_a_place(self):
        base = {28: 9e6, 29: 9e6, 20: 1e6}
        for earns, expected in ((1.1e6, (set(), [])), (1.6e6, ({OTHER}, [20]))):
            desk = self.shelf((OTHER,), (28, 29, 20), places=3)
            self.assertEqual(self.values(desk, {**base, OTHER: earns}), expected)

    def test_the_parts_go_with_their_piece(self):
        desk = self.shelf((20, OTHER), (NECKLACE, 34, 28), places=3)
        earns = {NECKLACE: 1e5, 34: 3e6, 28: 3e6, 20: 9e6, OTHER: 9e6}
        learn, forget = self.values(desk, earns, {NECKLACE: set(), 34: {NECKLACE}, 28: {NECKLACE}, 20: set(), OTHER: set()})
        self.assertEqual((learn, set(forget)), ({20, OTHER}, {NECKLACE, 34, 28}))

    def test_nothing_is_forgotten_for_nothing(self):
        self.assertEqual(self.choice((), (20, 28, 29), places=1), (set(), [], set()))

    def test_a_full_book_is_not_tried(self):
        desk = self.shelf((28,), (20,), places=1 - SPARE)
        s = desk.session
        s.storage, s.journal, sent = {"dwarf_recipes": 1}, SimpleNamespace(hint=lambda *a: None), []
        s.send = sent.append
        book = RecipeBook(s.knowledge, s)
        self.assertFalse(RecipeBook.learn.__wrapped__(book, Recipe.of(RECIPES[28])))
        self.assertEqual(sent, [])

    def test_one_goes_for_each_that_came(self):
        done = []
        player = SimpleNamespace(
            _tell_circle=lambda: None,
            recipes=SimpleNamespace(learn=lambda r: r == "a", forget=lambda r: done.append(r)),
            market=SimpleNamespace(craft=SimpleNamespace(
                recipe_choice=lambda: SimpleNamespace(learn=["a", "b"], forget=["x", "y"]))))
        self.assertTrue(Character._do_recipe(player))
        self.assertEqual(done, ["x"])


class ForgetTest(ShelfCase):
    def test_the_server_shows_the_book_without_it(self):
        s, sent = self.shelf((), (20, 28)).session, []

        def send(packet):
            sent.append(packet)
            s.recipe_books[True] = {20, 28} if packet == packets.build_recipe_book_open(True) else {20}

        s.send, s.wait_until = send, lambda done, _s: done()
        book = RecipeBook(s.knowledge, s)
        self.assertTrue(RecipeBook.forget.__wrapped__(book, Recipe.of(RECIPES[28])))
        self.assertEqual(sent[1], packets.build_recipe_book_destroy(28))


class LackingTest(ShelfCase):
    def test_the_parts_and_what_is_asked_for(self):
        desk = self.shelf((), (NECKLACE,))
        self.assertLessEqual({item(28), item(34)}, desk.craft.wants().keys())
        self.assertNotIn(item(OTHER), desk.craft.wants())
        asked = self.shelf((), (NECKLACE, *PARTS))
        for n in range(3):
            asked.demand.note(ENCHANTED, "asked", f"P{n}")
        self.assertIn(item(OTHER), asked.craft.places.lacking())
        self.assertGreater(asked.craft.places.lacking()[item(OTHER)], 0)

    def test_what_is_in_the_bag_is_not_looked_for(self):
        self.assertNotIn(item(34), self.shelf((34,), (NECKLACE,)).craft.places.lacking())


if __name__ == "__main__":
    unittest.main()

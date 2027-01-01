"""
Dwarves of all levels on servers of all levels choose the recipes of their book out of the game's own
(:mod:`tests.recipe_bench`), and the memory of who is about that they go by (:mod:`l2_agent.market.clientele`).

Run from ``l2_agent/``: ``python -m unittest tests.test_recipe_levels``.
"""

import logging
import tempfile
import time
import unittest
from pathlib import Path

from l2_agent.craft.shelf import SPARE
from l2_agent.market.clientele import KEPT, SEEN_S, Clientele
from l2_agent.store import file_record
from tests.recipe_bench import GRADES, Bench
from tests.test_crafter import _row
from tests.test_gear_craft import DEVOTION, ENCHANTED, RECIPES
from tests.test_recipe_shelf import ShelfCase

DAGGER, SWORD, BLADE, BOOTS, SHOT = 1, 2, 3, 4, 5
ITEMS = {i: _row(i, name, kind, price=price, grade=grade) for i, name, kind, price, grade in (
    (DAGGER, "D dagger", "Weapon", 200_000, "D"), (SWORD, "D sword", "Weapon", 1_400_000, "D"),
    (BLADE, "S blade", "Weapon", 50_000_000, "S"), (BOOTS, "D boots", "Armor", 20_000, "D"),
    (SHOT, "S shot", "EtcItem", 100, "S"))}


class ClienteleTest(unittest.TestCase):
    def crowd(self, *weapons, path=None, clock=time.time):
        c = Clientele(ITEMS.get, lambda i: ITEMS[i]["price"], path and file_record(path), clock)
        c.look({n: {"name": f"P{n}", "weapon": w} for n, w in enumerate(weapons)})
        return c

    def test_nobody_seen_says_nothing(self):
        c = self.crowd()
        self.assertEqual([c.interest(i) for i in (SWORD, BLADE, SHOT)], [1.0] * 3)

    def test_a_grade_nobody_wears_does_not_sell(self):
        c = self.crowd(*[SWORD] * 50)
        self.assertEqual(c.interest(BOOTS), 1.0)
        self.assertLess(max(c.interest(BLADE), c.interest(SHOT)), 0.01)

    def test_few_players_are_no_proof(self):
        self.assertGreater(self.crowd(SWORD, DAGGER).interest(BLADE), 0.3)

    def test_what_they_can_not_pay_for(self):
        c = self.crowd(*[DAGGER] * 50)
        self.assertLess(c.interest(SWORD), 0.01)
        self.assertEqual(c.interest(BOOTS), 1.0)

    def test_empty_hands_and_shields_are_left_out(self):
        self.assertEqual(self.crowd(0, None, BOOTS, 999).seen, {})

    def test_it_fades_and_is_kept(self):
        now = [1000.0]
        with tempfile.TemporaryDirectory() as d:
            c = self.crowd(SWORD, DAGGER, path=Path(d) / "a" / "x.json", clock=lambda: now[0])
            c.save()
            again = Clientele(ITEMS.get, lambda i: 0, c.record, c.clock)
            self.assertEqual(again.seen, c.seen)
        now[0] += SEEN_S
        c.look({n: {"name": f"N{n}", "weapon": SWORD} for n in range(KEPT + 9)})
        self.assertEqual(len(c.seen), KEPT)
        self.assertNotIn("P0", c.seen)


class HeardTest(ShelfCase):
    def shelf(self, *args, **kwargs):
        desk = super().shelf(*args, **kwargs)
        desk.session.knowledge.recipes = lambda **_: list(RECIPES.values())
        return desk

    def test_a_crafter_notes_what_it_could_make(self):
        desk = self.shelf((), ())
        desk.session.chat = [
            {"time": time.time() + 1, "own": False, "name": "Ann", "text": "куплю Enchanted Necklace"}]
        desk.hear()
        self.assertEqual([(i, what) for _, i, what, _, _ in desk.demand.seen], [(ENCHANTED, "asked")])

    def test_not_what_is_over_its_skill(self):
        desk = self.shelf((), (), level=1)
        self.assertNotIn(DEVOTION, desk._makeable())
        self.assertIn(DEVOTION, self.shelf((), ())._makeable())


class LevelsTest(unittest.TestCase):
    """The estimates of the bench are rough: only what must hold on any server is asked for."""

    @classmethod
    def setUpClass(cls):
        logging.disable(logging.CRITICAL)
        cls.addClassCleanup(logging.disable, logging.NOTSET)
        bench = Bench()
        cls.books = {(dwarf, server): bench.fill(dwarf, server)
                     for dwarf, server in ((20, 25), (36, 25), (36, 70), (55, 40), (70, 25), (70, 40), (70, 70))}
        bench.doCleanups()

    def middle(self, *case) -> float:
        """The mean grade of the things in the book: D is 0, S is 4."""
        grades = [GRADES.index(g) for g in self.books[case].grades.elements() if g in GRADES]
        return sum(grades) / len(grades)

    def test_the_book_is_full_and_within_the_skill(self):
        for (dwarf, _), book in self.books.items():
            self.assertLessEqual(len(book.learned), 50 - SPARE)
            self.assertGreaterEqual(len(book.learned), 40)
        self.assertEqual(self.books[20, 25].share("C", "B", "A", "S"), 0.0)

    def test_a_great_smith_on_a_young_server_works_for_the_young(self):
        self.assertEqual(self.books[70, 25].share("B", "A", "S"), 0.0)
        self.assertGreater(self.books[70, 70].share("B", "A", "S"), 0.5)

    def test_the_book_follows_the_server(self):
        self.assertLess(self.middle(70, 25), self.middle(70, 40))
        self.assertLess(self.middle(70, 40), self.middle(70, 70))
        self.assertLess(self.middle(36, 25), self.middle(36, 70))

    def test_it_earns_more_than_without_looking_at_the_players(self):
        bench = Bench()
        self.addCleanup(bench.doCleanups)
        for case in ((70, 25), (36, 70)):
            blind = bench.fill(*case, heard=0, met=0)
            self.assertGreater(self.books[case].income, 1.3 * blind.income, case)

    def test_a_dwarf_that_grows_gives_the_old_recipes_up(self):
        bench = Bench()
        self.addCleanup(bench.doCleanups)
        young, _, old = bench.grow([(28, 25), (49, 45), (70, 70)], things=60)
        self.assertEqual(young.forgot, [])
        self.assertTrue(old.forgot)
        self.assertLessEqual(len(old.learned), 50 - SPARE)
        self.assertGreater(old.share("B", "A", "S"), 0.4)
        self.assertLess(old.share("D", "none"), 0.2)


if __name__ == "__main__":
    unittest.main()

"""Tests of the hourly income, the purposes adena is put aside for and what a crafter saves for its work."""

from __future__ import annotations

import dataclasses
import unittest
from types import SimpleNamespace

from l2_agent.craft.saving import WorkSaving
from l2_agent.income import ADENA, GAP_S, HOUR_PER_LEVEL, KEPT_H, LOOK_MOST, LOOK_S, Income
from l2_agent.savings import Savings
from tests.test_crafter import BOOTS, CRYSTAL, CrafterCase


class IncomeTest(unittest.TestCase):
    def setUp(self):
        self.now, self.out, self.kept, self.bag = 1000.0, True, [], {ADENA: 5000}
        s = SimpleNamespace(char=SimpleNamespace(level=20, items=[]))
        self.session = s
        self.income = Income(s, lambda _i: 10, lambda: self.out, self.kept, lambda: self.now)

    def look(self, seconds=LOOK_S, **_):
        self.now += seconds
        self.session.char.items = [{"item_id": i, "count": n} for i, n in self.bag.items()]
        self.income.tick()

    def test_a_guess_until_it_knows(self):
        self.look()
        self.bag[ADENA] += 100
        self.look()
        self.assertEqual(self.income.an_hour(), HOUR_PER_LEVEL * 20)

    def test_adena_and_loot_not_what_is_used_up(self):
        self.bag[9] = 50
        self.look()
        for _ in range(400):
            self.bag[ADENA] += 100
            self.bag[7] = self.bag.get(7, 0) + 1
            self.bag[9] = max(self.bag[9] - 1, 0)
            self.look()
        self.assertAlmostEqual(self.income.an_hour(), 110 * 360, delta=1)

    def test_no_trade_no_town_no_absence(self):
        self.look()
        self.bag[ADENA] += int(LOOK_MOST * 20) + 1  # a trade
        self.look()
        self.out = False
        self.bag[ADENA] += 100  # sold to a merchant
        self.look()
        self.out = True
        self.look()
        self.bag[ADENA] += 100
        self.look(GAP_S + 1)
        self.assertEqual(self.kept, [])

    def test_the_old_fades(self):
        self.kept[:] = [KEPT_H, KEPT_H * 1000.0]
        self.look()
        for _ in range(int(KEPT_H * 2 * 360)):
            self.bag[ADENA] += 100
            self.look()
        self.assertGreater(self.income.an_hour(), 30_000)
        self.assertLessEqual(self.kept[0], KEPT_H + 0.01)


class SavingsTest(unittest.TestCase):
    def test_purposes(self):
        savings = Savings()
        self.assertEqual(savings.total(), 0)
        savings.put("clan", lambda: 300)
        savings.put("work", lambda: 50)
        self.assertEqual((savings.total(), savings.besides("work")), (350, 300))


class WorkSavingTest(CrafterCase):
    def saving(self, adena, bag=None, an_hour=50_000, other=0, **kw):
        desk = self.crafter(bag or {}, adena=adena, **kw)
        return WorkSaving(desk.craft, SimpleNamespace(an_hour=lambda: an_hour), 0.5, lambda: other)

    def test_the_purse_it_saves_for_is_enough_for_an_order(self):
        poor = self.saving(500)
        self.assertIsNone(poor.planner.order())
        purse = poor.start().purse
        self.assertEqual((poor.lacks(), poor.saved()), (purse - 500, 500))
        enough = self.saving(purse)
        self.assertGreaterEqual(enough.planner.order().runs, poor.start().order.runs)
        self.assertEqual((enough.lacks(), enough.saved()), (0, purse))

    def test_the_next_batch_as_well(self):
        full = self.saving(500_000, {CRYSTAL: 20})
        self.assertLess(full.start().purse, full.start().fresh)
        self.assertEqual(full.saved(), full.start().fresh)

    def test_what_players_look_for_before_what_seems_to_bring_more(self):
        poor = self.saving(500)
        craft, own = poor.planner, poor.planner.finals()[0]
        dear = dataclasses.replace(own, id=99, product_id=BOOTS, product_count=100)  # it brings far more, by the list
        craft._worked = lambda: [dear, own]
        craft.book.refusal = lambda _recipe: ""
        craft.spends = lambda _recipe: 0.4
        self.assertEqual(craft.start().order.recipe.id, 99)
        craft.spends = lambda recipe: 0.75 if recipe is own else 0.4
        self.assertEqual(craft.start().order.recipe.id, own.id)

    def test_the_next_batch_without_the_spare_piece_of_the_bag(self):
        planner = self.saving(500, {BOOTS: 1}).planner
        planner.scraps = lambda *_, **__: planner.spare("D")
        spare = planner.start()
        self.assertLess(spare.purse, spare.fresh)
        self.assertEqual(spare.fresh, self.saving(500).planner.start().fresh)

    def test_not_for_what_is_out_of_reach(self):
        self.assertEqual((self.saving(100, an_hour=10).lacks(), self.saving(100, an_hour=10).saved()), (0, 0))

    def test_without_a_recipe_for_nothing(self):
        none = self.saving(500, known=False)
        self.assertEqual((none.start(), none.lacks(), none.saved()), (None, 0, 0))

    def test_the_clan_comes_first(self):
        self.assertEqual(self.saving(500, other=400).saved(), 100)

    def test_out_of_town_it_goes_on(self):
        poor = self.saving(500)
        now = [0.0]
        poor.clock = lambda: now[0]
        poor._looked = -1e9
        start = poor.start()
        poor.planner.sources.town = lambda: ""
        now[0] = 1e6
        self.assertEqual(poor.start(), start)


if __name__ == "__main__":
    unittest.main()

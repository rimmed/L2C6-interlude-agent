"""
The look into the bag before a hunt (``l2_agent.huntcheck``) on fakes: how much is enough, what is bought with the
adena there is, what keeps the character in town and what does not, and what its windows get.

Run from ``l2_agent/``: ``python -m unittest tests.test_huntcheck``.
"""

import unittest
from types import SimpleNamespace

from l2_agent import escort, huntcheck
from l2_agent.equipment import Equipment, shots_left
from l2_agent.huntcheck import ESCAPE, HEALING, MANA, RAISE, SHOTS, HuntCheck

SOE, RAISER, LESSER, POTION, SHOT = 736, 737, 1060, 1061, 1463
PRICES = {SOE: 400, RAISER: 2000, LESSER: 90, POTION: 330, SHOT: 10}
KNIGHT, CLERIC, SORCERER = 4, 15, 12


class Bag:
    """A session of nothing but a bag, a purse and a character."""

    def __init__(self, class_id=KNIGHT, level=30, adena=1_000_000):
        self.items = {}
        self.adena = adena
        self.char = SimpleNamespace(class_id=class_id, level=level, items=[], cur_load=0, max_load=100_000)
        self.knowledge = SimpleNamespace(item_price=lambda i: PRICES.get(i, 0), item_name=str)

    def item_count(self, item_id):
        return self.items.get(item_id, 0)


class Shop:
    """The equipment's part: what is bought goes into the bag; ``sells``: what the town's merchants have."""

    def __init__(self, bag, sells=tuple(PRICES), shot=SHOT):
        self.bag, self.sells, self.shot = bag, set(sells), shot
        self.cfg, self.kept = SimpleNamespace(reserve=0), 0
        self.orders, self.sold = [], 0

    def _shot_item(self):
        return self.shot

    def stock(self, wanted):
        self.orders.append(dict(wanted))
        for item, count in wanted.items():
            if item in self.sells:
                self.bag.items[item] = self.bag.item_count(item) + count
                self.bag.adena -= PRICES[item] * count
        return {}

    def supply(self, care, gear=True, hold=None, stash=None):
        self.sold += 1
        self.bag.char.cur_load = 0
        return True


def check(bag, care=0.5, **shop):
    return HuntCheck(bag, Shop(bag, **shop), care)


class ShotsTest(unittest.TestCase):
    """The beginner's shots fit only a weapon without a grade."""

    BEGINNER, NO_GRADE = 5789, 1835

    def equipment(self, shot):
        bag = Bag()
        bag.items = {self.BEGINNER: 3902, LESSER: 20}
        bag.storage = {}
        bag.char.death_penalty_buff_level = 0
        e = Equipment(bag, None, None, SimpleNamespace(potions_min=5, reserve=300))
        e._shot_item = lambda: shot
        return e

    def test_who_has_them_needs_no_shop(self):
        # Rabo stood at the grocer for seven minutes: a shop was needed for shots, and nothing was bought there
        self.assertEqual(self.equipment(self.NO_GRADE).need_of_shop(0.55), 0.0)

    def test_a_weapon_with_a_grade_needs_its_own(self):
        self.assertGreater(self.equipment(SHOT).need_of_shop(0.55), 0.5)
        self.assertEqual(shots_left(self.equipment(SHOT).session, SHOT), 0)


class NormTest(unittest.TestCase):
    """How much is enough."""

    def test_a_dungeon_a_long_hunt_and_care_ask_for_more(self):
        c = check(Bag())
        plain = c.norms()
        self.assertGreater(c.norms(dungeon=True)[SHOTS].full, plain[SHOTS].full)
        self.assertGreater(c.norms(minutes=180)[HEALING].full, plain[HEALING].full)
        self.assertGreater(check(Bag(), care=1.0).norms()[SHOTS].full, check(Bag(), care=0.0).norms()[SHOTS].full)

    def test_even_a_careless_one_has_the_least(self):
        norms = check(Bag(class_id=CLERIC), care=0.0).norms(minutes=5)
        self.assertGreaterEqual(norms[HEALING].leave, 5)
        self.assertGreaterEqual(norms[SHOTS].leave, 100)

    def test_the_role_and_the_party_decide_what_is_looked_at(self):
        self.assertNotIn(RAISE, check(Bag()).norms())
        self.assertIn(RAISE, check(Bag()).norms(party=True))
        self.assertNotIn(MANA, check(Bag()).norms(dungeon=True))
        self.assertIn(MANA, check(Bag(class_id=CLERIC)).norms(dungeon=True))

    def test_a_beginner_needs_potions_only(self):
        self.assertEqual(set(check(Bag(level=5)).norms(party=True)), {HEALING})

    def test_its_own_rate_of_shots_counts_but_not_a_burst(self):
        c = check(Bag())
        c.rate = 60.0
        self.assertEqual(c.norms()[SHOTS].full, 3600)
        c.rate = 900.0
        self.assertEqual(c.norms()[SHOTS].full, 6000)


class LeaveTest(unittest.TestCase):
    """What keeps the character in town."""

    def test_an_empty_bag_is_filled_and_then_it_leaves(self):
        bag = Bag()
        c = check(bag)
        self.assertFalse(c.ready(dungeon=True, party=True))
        self.assertTrue(c.prepare(1000.0, dungeon=True, party=True))
        self.assertEqual(c.lacks(dungeon=True, party=True), [])
        self.assertEqual(bag.item_count(SOE), 3)
        orders = len(c.equipment.orders)
        self.assertTrue(c.prepare(1001.0, dungeon=True, party=True))
        self.assertEqual(len(c.equipment.orders), orders, "nothing more to buy")

    def test_the_least_of_everything_comes_before_the_full_stock(self):
        bag = Bag(adena=16_000)
        c = check(bag)
        self.assertTrue(c.prepare(1000.0))
        self.assertGreaterEqual(bag.adena, 0)
        norms = c.norms()
        self.assertGreaterEqual(bag.item_count(POTION), norms[HEALING].leave)
        self.assertGreaterEqual(bag.item_count(SHOT), norms[SHOTS].leave)
        self.assertGreaterEqual(bag.item_count(SOE), 1)

    def test_who_has_no_adena_leaves_as_it_is(self):
        c = check(Bag(adena=50))
        self.assertTrue(c.ready())
        self.assertTrue(all(not lack.affordable for lack in c.lacks()))

    def test_what_no_merchant_has_keeps_nobody(self):
        bag = Bag(class_id=CLERIC)
        c = check(bag)
        self.assertTrue(c.prepare(1000.0, dungeon=True))
        self.assertEqual([lack.what for lack in c.lacks(dungeon=True)], [MANA])

    def test_a_town_without_the_goods_does_not_keep_it_for_ever(self):
        c = check(Bag(), sells=(SHOT, SOE))
        self.assertFalse(c.prepare(1000.0))
        self.assertFalse(c.prepare(1010.0))
        self.assertTrue(c.prepare(1020.0), "after two tries it goes with what it has")
        self.assertEqual(len(c.equipment.orders), 2)
        self.assertFalse(c.prepare(1020.0 + huntcheck.AGAIN_S), "and tries again later")

    def test_a_heavy_bag_is_emptied_first(self):
        bag = Bag()
        bag.char.cur_load = 60_000
        c = check(bag)
        self.assertTrue(c.prepare(1000.0))
        self.assertEqual(c.equipment.sold, 1)

    def test_it_buys_no_more_than_it_can_carry(self):
        bag = Bag()
        bag.char.max_load = 4_000
        c = check(bag)
        weight = sum(huntcheck._weight(i) * n for i, n in c.order(minutes=600).items())
        self.assertLessEqual(weight, huntcheck.LOAD_MOST * 4_000)

    def test_out_on_the_ground_only_being_out_of_it_sends_it_home(self):
        bag = Bag()
        c = check(bag)
        norms = c.norms()
        bag.items.update({POTION: norms[HEALING].back, SHOT: norms[SHOTS].back})
        bag.char.cur_load = 60_000
        self.assertTrue(c.ready(in_town=False))
        self.assertFalse(c.ready())
        bag.items[SHOT] = 0
        self.assertFalse(c.ready(in_town=False))
        self.assertNotIn(ESCAPE, [lack.what for lack in c.lacks(in_town=False)])

    def test_the_brief_names_what_is_short(self):
        brief = check(Bag()).brief()
        self.assertFalse(brief["ready"])
        self.assertEqual({lack["what"] for lack in brief["lacks"]}, {HEALING, SHOTS, ESCAPE})


class WindowsTest(unittest.TestCase):
    """The windows beside it get their potions by trade."""

    def setUp(self):
        self.bag = Bag()
        self.window = SimpleNamespace(account="buf", session=Bag())
        pilot = SimpleNamespace(buffers=lambda: [self.window], trading=None)
        self.escort = escort.Escort.__new__(escort.Escort)
        self.escort.session, self.escort.pilot = self.bag, pilot

    def test_a_window_gets_what_can_be_spared(self):
        self.bag.items[POTION] = 18
        self.assertEqual(self.escort.potions_needed(self.window), {POTION: 8})
        self.assertEqual(self.escort.potions_wanted(), 7)
        self.window.session.items[LESSER] = 6
        self.assertEqual(self.escort.potions_needed(self.window), {})
        self.assertEqual(self.escort.potions_wanted(), 0)

    def test_the_main_character_buys_them_with_its_own(self):
        c = check(self.bag)
        given = []

        def supply():
            for item, n in self.escort.potions_needed(self.window).items():
                self.bag.items[item] -= n
                self.window.session.items[item] = n
                given.append(n)

        self.escort.supply = supply
        c.escort = self.escort
        self.assertTrue(c.prepare(1000.0))
        self.assertEqual(sum(given), escort.POTIONS_TOP)
        self.assertGreaterEqual(self.bag.item_count(POTION), c.norms()[HEALING].leave)


if __name__ == "__main__":
    unittest.main()

"""
A visit to the merchant that changes nothing is a failure: the next choice is something else.

Run from ``l2_agent/``: ``python -m unittest tests.test_shop_visit``.
"""

import unittest
from types import SimpleNamespace

from l2_agent.character import Character
from l2_agent.equipment import Equipment
from l2_agent.mind.mind import Mind


def visit(need=0.54, in_town=True, sells=False, buys=False, reached=True) -> bool:
    """One shop step: what the need is before, whether adena or the bag changed, whether a merchant was reached."""
    c = Character.__new__(Character)
    char = SimpleNamespace(level=73, items=[{"item_id": 1864, "count": 40}, {"item_id": 2175}])
    c.session = SimpleNamespace(char=char, adena=1_956_314, position=(0, 0, 0))
    c.persona, c.market = SimpleNamespace(conscientiousness=0.5), None
    c.traveller = SimpleNamespace(town=SimpleNamespace(contains=lambda *_: in_town))
    c.hunter = SimpleNamespace(ground=None)
    c.hunt_check = SimpleNamespace(shots_of_players=lambda now: None, order=lambda dungeon: {})
    c._saving = lambda: False

    def supply(_care, gear):
        if sells:
            c.session.adena += 5000
            char.items.pop()
        return reached

    def stock(_order):
        if buys:
            char.items.append({"item_id": 1539, "count": 10})

    c.equipment = SimpleNamespace(need_of_shop=lambda care: need, supply=supply, stock=stock)
    return c._do_shop(73)


def needs(items, load=0.5, **more) -> Equipment:
    """The equipment of one with 119 million whose bag weighs ``load`` of its limit."""
    char = SimpleNamespace(level=75, class_id=101, skills=[], cur_load=load, max_load=1.0, death_penalty_buff_level=0,
                           items=[{"item_id": i, "object_id": n, "count": 1, **more} for n, i in enumerate(items)])
    s = SimpleNamespace(char=char, adena=119_000_000, storage={}, item_count=lambda i: 48 if i in (1060, 1061, 1539) else 0,
                        knowledge=SimpleNamespace(item=GOODS.get, item_price=lambda i: GOODS[i]["price"], skill_tree=lambda _c: []))
    e = Equipment(s, None, None, SimpleNamespace(potions_min=5, reserve=0))
    e.not_for_sale = lambda: set()
    return e


GOODS = {i: {"item_id": i, "type": "EtcItem", "price": price, "is_sellable": sold, "weapon_type": None, "bodypart": "none"}
         for i, price, sold in ((1864, 100, True), (7001, 0, True), (7002, 500, False))}


class NeedTest(unittest.TestCase):
    """2026-12-28: 49 of 111 visits to the shops sold nothing and bought nothing."""

    def test_a_heavy_bag_with_nothing_to_part_with(self):
        self.assertGreater(needs([1864]).need_of_shop(0.5), 0.4)
        self.assertEqual(needs([7001, 7002]).need_of_shop(0.5), 0.0, "worth nothing, or not to be sold")
        self.assertEqual(needs([1864], equipped=True).need_of_shop(0.5), 0.0)

    def test_what_the_market_keeps(self):
        e = needs([1864])
        e.kept_back = lambda: {"hold": {1864}, "stash": set()}
        self.assertEqual(e.need_of_shop(0.5), 0.0, "goods for its own store")
        e.kept_back = lambda: {"hold": {1864}, "stash": {1864}}
        self.assertGreater(e.need_of_shop(0.5), 0.4, "to the warehouse")

    def test_a_beginners_weapon_after_a_lost_level(self):
        e = needs([])
        e.gear = SimpleNamespace(waiting=lambda: {"weapon": {6367}}, favourite="")
        e.upgrade = lambda: {"item": 1}
        self.assertGreater(e.need_of_shop(0.5), 0.8)
        e.upgrade = lambda: None
        self.assertEqual(e.need_of_shop(0.5), 0.0, "nobody sells one here")

    def test_the_mind_does_not_go_for_nothing(self):
        gone = []
        lack = SimpleNamespace(stops=True)
        for lacks, needed, parts, goes in (([], 0.0, False, False), ([lack], 0.0, False, True), ([], 0.5, False, True),
                                           ([], 0.0, True, True)):
            me = Character.__new__(Character)
            me.persona = SimpleNamespace(conscientiousness=0.5)
            me.equipment = SimpleNamespace(need_of_shop=lambda _care: needed, parts_with=lambda: parts,
                                           supply=lambda *_a, **_k: gone.append(1) or True)
            me.hunt_check = SimpleNamespace(lacks=lambda party: lacks, shots_of_players=lambda _now, party: 0)
            me.supply_market = dict
            mind = SimpleNamespace(character=me, social=None, session=SimpleNamespace(party={}, adena=0, world=SimpleNamespace(dead=False)), _stock_shots=lambda: 0)
            gone.clear()
            self.assertEqual(Mind._act(mind, SimpleNamespace(kind="shop", args={}))[0], goes)
            self.assertEqual(bool(gone), goes)


class ShopVisitTest(unittest.TestCase):
    def test_nothing_changed_hands(self):
        """2026-12-27: a bag of goods held back for a store, and the same grocer 69 times in an hour."""
        self.assertFalse(visit())
        self.assertFalse(visit(in_town=False))

    def test_something_did(self):
        self.assertTrue(visit(sells=True))
        self.assertTrue(visit(buys=True))

    def test_no_merchant(self):
        self.assertFalse(visit(sells=True, reached=False))

    def test_a_look_in_without_need(self):
        self.assertTrue(visit(need=0.1), "sent there by a command or a quest: nothing was missing")


if __name__ == "__main__":
    unittest.main()

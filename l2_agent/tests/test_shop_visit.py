"""
A visit to the merchant that changes nothing is a failure: the next choice is something else.

Run from ``l2_agent/``: ``python -m unittest tests.test_shop_visit``.
"""

import unittest
from types import SimpleNamespace

from l2_agent.character import Character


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

"""
Old gear of no grade given to the merchants for better (:mod:`l2_agent.gear_exchange`), with the real list of the server.

Run from ``l2_agent/``: ``python -m unittest tests.test_gear_exchange``.
"""

import re
import unittest
from types import SimpleNamespace

from l2_agent.equipment import Equipment
from l2_agent.gear_exchange import LINK, REFUSED_S, ExchangeTable
from l2_agent.kbservice.bestiary import Bestiary

WARRIOR = 0
SHORT, BROAD, GLADIUS, LONG, FALCHION = 1, 3, 66, 2, 68
#: rings: of Knowledge, of Anguish, of Wisdom
RING, RING_2, RING_3 = 875, 876, 877
LECTOR, SOMEBODY = 30001, 30999


def _weapon(price, p_atk):
    return {"type": "Weapon", "bodypart": "rhand", "weapon_type": "SWORD", "armor_type": None, "price": float(price),
            "crystal_type": None, "for_npc": None, "is_magic_weapon": False, "stats": {"pAtk": p_atk}}


def _ring(price, m_def):
    return {"type": "Armor", "bodypart": "rfinger;lfinger", "weapon_type": None, "armor_type": None, "price": float(price),
            "crystal_type": None, "for_npc": None, "is_magic_weapon": False, "stats": {"mDef": m_def}}


ITEMS = {SHORT: _weapon(768, 8.0), BROAD: _weapon(12500, 11.0), GLADIUS: _weapon(54100, 17.0), LONG: _weapon(136000, 24.0),
         FALCHION: _weapon(244000, 31.0), RING: _ring(540, 7.0), RING_2: _ring(2340, 9.0), RING_3: _ring(5920, 11.0)}
FEES = {(g, p): a for g, a, p in Bestiary().gear_exchanges()["offers"]}


class Town:
    """The merchants of a village and the character's bag, as the server treats them."""

    def __init__(self, worn, bag=(), adena=100_000, sold=(), npcs=(LECTOR,), level=12):
        self.char = SimpleNamespace(class_id=WARRIOR, level=level, skills=[], items=[])
        self.npcs, self.sold, self.log, self.refuses = npcs, sold, [], None
        self.next_id = 0
        table = ExchangeTable(Bestiary().gear_exchanges())
        for item_id in worn:
            self.add(item_id, True)
        for item_id in bag:
            self.add(item_id)
        self.session = SimpleNamespace(
            char=self.char, adena=adena, item_count=lambda i: sum(x["item_id"] == i for x in self.char.items),
            knowledge=SimpleNamespace(item=ITEMS.get, item_name=str, gear_exchanges=lambda make: table,
                                      npcs_in=lambda _a, _t: [{"npc_id": n} for n in self.npcs],
                                      buylist_rows=lambda npc_ids: [
                                          {"item_id": i, "price": float("nan"), "npc_ids": list(self.npcs), "list_id": 7}
                                          for i in self.sold]))
        self.traveller = SimpleNamespace(town=None, nearest=lambda n: min(n, default=None), visit=lambda n: self.log.append("visit") or 1)
        trader = SimpleNamespace(price=lambda _n, p: int(p * 1.15), exchange=self.trade)
        self.e = Equipment(self.session, self.traveller, trader, SimpleNamespace(reserve=1000))
        self.e.wear, self.e._take_off = self.wear, self.take_off

    def add(self, item_id, worn=False, **kw):
        self.next_id += 1
        self.char.items.append({"item_id": item_id, "object_id": self.next_id, "equipped": worn, **kw})

    def wear(self, item, slot=""):
        same = [i for i in self.char.items if i["equipped"] and ITEMS[i["item_id"]]["bodypart"] == ITEMS[item["item_id"]]["bodypart"]]
        if len(same) >= (2 if slot == "finger" else 1):
            same[0]["equipped"] = False
        item["equipped"] = True
        return True

    def take_off(self, item):
        self.log.append(("off", item["item_id"]))
        item["equipped"] = False
        return True

    def trade(self, npc, item_id, link):
        given = next((i for i in self.char.items if (i["item_id"], item_id) in FEES), None)
        # the server shows nothing for an item one of whose kind is worn
        if given is None or self.refuses == item_id or any(i["equipped"] for i in self.char.items if i["item_id"] == given["item_id"]):
            return False
        self.session.adena -= FEES[given["item_id"], item_id]
        self.char.items.remove(given)
        self.add(item_id)
        self.log.append((npc, item_id))
        return True

    def worn(self):
        return sorted(i["item_id"] for i in self.char.items if i["equipped"])


class TableTest(unittest.TestCase):
    """The list of the server."""

    def test_step_after_step(self):
        ways = ExchangeTable(Bestiary().gear_exchanges()).ways(SHORT)
        self.assertEqual(ways[BROAD], (12905, (BROAD,)))
        self.assertEqual(ways[FALCHION], (12905 + 45760 + 90090 + 118800, (BROAD, GLADIUS, LONG, FALCHION)))
        self.assertNotIn(SHORT, ways)

    def test_the_link_of_the_merchants(self):
        self.assertTrue(re.search(LINK, "npc_268_exc_multisell 003"))
        self.assertFalse(re.search(LINK, "npc_268_multisell 002"))
        self.assertFalse(re.search(LINK, "npc_268_exc_multisell 311262503"))


class ExchangeTest(unittest.TestCase):
    """One character in a village."""

    def test_cheaper_than_the_shop(self):
        """The long sword costs 156 400 there, with the old one 90 090."""
        t = Town([GLADIUS], adena=120_000, sold=(LONG,))
        best = t.e.best_upgrade()
        self.assertEqual((best["item"], best["price"], best["cost"]), (LONG, 90090, 90090 + 27050))
        self.assertTrue(t.e.buy_upgrades())
        self.assertEqual(t.log, ["visit", ("off", GLADIUS), (LECTOR, LONG)])
        self.assertEqual((t.worn(), t.session.adena), ([LONG], 29_910))
        self.assertFalse(t.session.item_count(GLADIUS))

    def test_bought_with_the_purse_for_both_it_exchanges(self):
        self.assertIsNotNone(Town([GLADIUS], adena=300_000, sold=(LONG,)).e.best_upgrade()["exchange"])

    def test_a_weapon_first_when_its_own_broke(self):
        """It broke while enchanting: the strongest the purse pays at once, before any ring."""
        t = Town([RING], adena=1_000_000, sold=(SHORT, LONG, FALCHION, RING_3))
        self.assertTrue(t.e.bare())
        self.assertEqual(t.e.upgrade()["item"], FALCHION)
        t.e.wish = SimpleNamespace(from_merchant=lambda _item: False)  # no waiting for a player's
        self.assertEqual(t.e.best_upgrade()["item"], FALCHION)
        t.add(FALCHION)
        self.assertFalse(t.e.bare())
        self.assertFalse(Town([GLADIUS]).e.bare())

    def test_the_break_is_seen_at_once(self):
        t = Town([FALCHION, RING], adena=1_000_000, sold=(LONG,))
        self.assertNotEqual(t.e.upgrade()["item"], LONG)
        t.char.items[0] = {"item_id": RING, "object_id": 99, "equipped": False}  # as many things in the bag as before
        self.assertEqual(t.e.upgrade()["item"], LONG)

    def test_two_steps_at_one_visit(self):
        t = Town([GLADIUS], adena=400_000)
        plan = next(p for p in t.e.exchange.plans() if p.item == FALCHION)
        self.assertTrue(t.e.exchange.do(plan, LECTOR))
        self.assertEqual((t.worn(), t.session.adena), ([FALCHION], 400_000 - 208_890))

    def test_refused_half_way_it_is_armed_again(self):
        t = Town([GLADIUS], adena=400_000)
        t.refuses = FALCHION
        plan = next(p for p in t.e.exchange.plans() if p.item == FALCHION)
        self.assertFalse(t.e.exchange.do(plan, LECTOR))
        self.assertEqual(t.worn(), [LONG])
        self.assertEqual(t.e.exchange.plans(), [])  # not again and again
        t.e.exchange.clock = lambda: t.e.exchange._refused_at + REFUSED_S
        self.assertTrue(t.e.exchange.plans())

    def test_refused_at_once_the_old_one_is_back_in_the_hand(self):
        t = Town([GLADIUS])
        t.refuses = LONG
        self.assertFalse(t.e.buy_upgrades())
        self.assertEqual(t.worn(), [GLADIUS])

    def test_nobody_there_it_stays_dressed(self):
        t = Town([GLADIUS])
        t.traveller.visit = lambda _n: None
        self.assertFalse(t.e.buy_upgrades())
        self.assertEqual((t.worn(), t.log), ([GLADIUS], []))

    def test_equal_rings_both_come_off_and_one_goes_back(self):
        t = Town([RING, RING], adena=4000)
        self.assertTrue(t.e.buy_upgrades())
        self.assertEqual(t.worn(), [RING, RING_2])

    def test_the_weaker_ring_goes(self):
        t = Town([RING_2, RING], adena=1_000_000, level=12)
        gains = {(p.given["item_id"], p.item): t.e.exchange.gain(p, t.e.own.worn()) for p in t.e.exchange.plans() if p.item == RING_3}
        self.assertEqual((gains[RING, RING_3], gains[RING_2, RING_3]), (4.0, 2.0))

    def test_what_is_never_given(self):
        t = Town([GLADIUS])
        t.char.items[0]["enchant"] = 3
        self.assertEqual(t.e.exchange.plans(), [])
        t.char.items[0]["enchant"] = 0
        self.assertTrue(t.e.exchange.plans())
        t.e.wanted = {GLADIUS}  # a quest's
        self.assertEqual(t.e.exchange.plans(), [])
        t.e.wanted, t.e._held = set(), GLADIUS  # in hand for a quest
        self.assertEqual(t.e.exchange.plans(), [])

    def test_a_player_may_have_it_cheaper(self):
        """What the old one still brings counts, but no more than it has to spend is asked for."""
        t, asked = Town([GLADIUS], adena=102_000), []
        t.e.of_players = lambda item, most: asked.append((item, most)) or True
        self.assertTrue(t.e._buy_piece(t.e.best_upgrade()))
        self.assertEqual((asked, t.log), ([(LONG, 101_000)], []))

    def test_only_where_they_do_it(self):
        self.assertIsNone(Town([GLADIUS], npcs=(SOMEBODY,)).e.best_upgrade())

    def test_no_adena_no_exchange(self):
        self.assertIsNone(Town([GLADIUS], adena=60_000).e.best_upgrade())

    def test_the_service_is_away_or_old(self):
        t = Town([GLADIUS])
        t.session.knowledge.gear_exchanges = lambda make: None
        self.assertIsNone(t.e.best_upgrade())


if __name__ == "__main__":
    unittest.main()

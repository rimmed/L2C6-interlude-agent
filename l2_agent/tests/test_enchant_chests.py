"""
Treasure chests: which key for which chest, what is kept, bought and asked for (:mod:`l2_agent.enchant.keys`), and a visit
(:mod:`l2_agent.enchant.chests`) with a fake world.

Run from ``l2_agent/``: ``python -m unittest tests.test_enchant_chests``.
"""

import random
import re
import struct
import time
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent.character import Character
from l2_agent.enchant import chests, keys
from l2_agent.enchant.chests import ChestVisit
from l2_agent.enchant.keys import DELUXE, THIEF_KEY, KeyRing
from l2_agent.market.disposition import NO_BUYER, NO_BUYER_OFFLINE, SELLS, LootDisposition, MarketView
from l2_agent.market.prices import PriceBook
from l2_agent.market.stock import Batch, StockPolicy
from l2_agent.enchant.wish import Wishes
from l2_client.packets import GameServerPacket as G

DATA = Path(__file__).parents[2] / "L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data"
BOX24, MIMIC24, BOX42, BOX63 = 18266, 21802, 18272, 18279
G2, G4 = 6666, 6668
TABLE = {str(BOX24): [24, True, [[57, 2400.0], [956, 0.03]]], str(MIMIC24): [24, False, [[57, 500.0]]],
         str(BOX42): [42, True, [[57, 6600.0], [952, 0.03]]], str(BOX63): [63, True, [[57, 14000.0]]]}
WILD, TAME, GREY, GUARD = 900, 901, 902, 903
KINDS = {WILD: {"type": "Monster", "level": 24, "is_aggressive": True}, TAME: {"type": "Monster", "level": 24, "is_aggressive": False},
         GREY: {"type": "Monster", "level": 10, "is_aggressive": True}, GUARD: {"type": "Guard", "level": 70, "is_aggressive": False}}
PRICES = {THIEF_KEY: 83, G2: 200, 6667: 320, G4: 560, 6670: 1200}


class Session:
    def __init__(self, level=24, unlock=0, hp=1.0, **bag):
        self.bag = {int(k[1:]): n for k, n in bag.items()}
        self.char = SimpleNamespace(object_id=77, level=level, cur_hp=1000 * hp, max_hp=1000, skills=[{"id": 27, "level": unlock}] if unlock else [])
        self.knowledge = SimpleNamespace(chests=lambda make: make(TABLE), item_price=lambda i: PRICES.get(i, 100), item_name=str, npc=KINDS.get)
        self.npcs, self.position, self.sent, self.near = {}, (0, 0, 0), [], 0
        self.world = SimpleNamespace(dead=False, char=SimpleNamespace(radar=SimpleNamespace(entries={})), ignored=[],
                                     ignore_target=lambda oid, s, now: self.world.ignored.append(oid), pending_loot=[])
        self.listeners = []
        self.journal = mock.MagicMock()
        self.journal._stack = []
        self.journal.action.return_value = nullcontext(mock.MagicMock(details={}))
        self.answer = lambda: None

    adena = property(lambda self: self.bag.get(57, 0))

    def item_count(self, i):
        return self.bag.get(i, 0)

    def items_of(self, i):
        return [{"object_id": 7000 + i}] if self.bag.get(i) else []

    def distance(self, x, y):
        return (x * x + y * y) ** 0.5

    def players_near(self, x, y, r):
        return self.near

    def idle(self, s):
        pass

    def send(self, packet):
        self.sent.append(packet)

    def wait_until(self, check, timeout):
        self.answer()
        return check()


def ring(session, **traits):
    p = SimpleNamespace(**{**dict(economy=0.5, exploration=0.5, risk=0.5), **traits})
    return KeyRing(session, p, lambda i: 1.0 if i == 57 else 6000.0, lambda i: PRICES.get(i, 100))


class KeysTest(unittest.TestCase):
    def test_the_servers_numbers(self):
        text = (DATA / "stats/skills/00000-00099.xml").read_text()
        text = text[text.index('<skill id="27"'):].split("</skill>")[0]
        for name, mine in (("chestLevel", keys.UNLOCKS), ("itemConsumeCount", keys.TAKES)):
            self.assertEqual(tuple(map(int, re.search(rf'#{name}">([\d ]+)<', text)[1].split())), mine)

    def test_half_are_mimics(self):
        self.assertAlmostEqual(ring(Session()).chest_worth(25), 0.5 * (2400 + 180))

    def test_unlock_finds_more_scrolls(self):
        rows = {i: [*row, 3.0] for i, row in TABLE.items()}
        session = Session(unlock=2, i1661=9, i6666=1)
        session.knowledge.chests = lambda make: make(rows)
        r = ring(session)
        self.assertAlmostEqual(r.chest_worth(24), 0.5 * (2400 + 180))
        self.assertAlmostEqual(r.chest_worth(24, unlock=True), 0.5 * (2400 + 540))
        # two Thief Keys cost 199: more than half a chance of these scrolls, less than three times that
        r.worth = lambda i: 8_000.0 if i == 956 else 0.0
        self.assertEqual(r.best(24, lambda w: not w.item_id).item_id, 0)
        rows = TABLE
        self.assertIsNone(r.best(24, lambda w: not w.item_id))

    def test_little_falls_for_who_is_far_over_the_chest(self):
        r = ring(Session())
        for over, things, adena in ((-3, 1.0, 1.0), (5, 1.0, 1.0), (8, 0.46, 1.0), (10, 0.1, 0.743), (30, 0.1, 0.1)):
            self.assertAlmostEqual(r.chest_worth(24, over=over), 0.5 * (2400 * adena + 180 * things), delta=1, msg=over)
        r = ring(Session(level=24, i6666=1))
        self.assertIsNotNone(r.best(24))
        r.session.char.level = 44
        self.assertIsNone(r.best(24))

    def test_ways(self):
        r = ring(Session(unlock=1, **{"i1661": 2, "i6666": 1}))
        self.assertEqual([w.item_id for w in r.ways(23)], [0, G2])
        self.assertEqual([w.item_id for w in r.ways(24)], [G2])  # beyond its Unlock
        self.assertEqual([(w.item_id, round(w.chance, 1)) for w in r.ways(33)], [(G2, 0.6)])
        self.assertEqual(r.ways(42), [])
        self.assertEqual(ring(Session(unlock=1, i1661=1)).ways(21), [])

    def test_a_key_dearer_than_the_chest_is_not_used(self):
        r = ring(Session(i6666=1))
        self.assertEqual(r.best(24).item_id, G2)
        r.price = lambda i: 50_000.0  # nobody pays that for it
        self.assertEqual(r.best(24).item_id, G2)
        r.worth = lambda i: 0.1
        self.assertIsNone(r.best(24))

    def test_kept_by_level_and_thief_keys_for_daggers(self):
        bag = {"i1661": 9, "i6666": 30, "i6668": 2}
        self.assertEqual(ring(Session(24, **bag)).keeps(), {G2: keys.KEYS_KEPT})
        self.assertEqual(ring(Session(44, unlock=6, **bag)).keeps(), {G4: 2, THIEF_KEY: 9})

    def test_daggers_buy_thief_keys(self):
        self.assertEqual(ring(Session(44, unlock=6, i57=1_000_000)).order(), {THIEF_KEY: 60})
        self.assertEqual(ring(Session(44, unlock=6, i57=1_000_000, i1661=20)).order(), {})
        self.assertEqual(ring(Session(44, i57=1_000_000)).order(), {})
        self.assertEqual(ring(Session(44, unlock=6, i57=1000)).order(), {})

    def test_a_visit_for_thief_keys(self):
        self.assertEqual(ring(Session(44, unlock=6, i57=1_000_000)).calls(), {THIEF_KEY: 60})
        # a purse for a few only: bought in passing, or it would be sent for more again and again
        poor = ring(Session(44, unlock=6))
        poor.session.bag[57] = int(8 * PRICES[THIEF_KEY] * keys.TAX / keys.SPENDS)
        self.assertTrue(poor.order())
        self.assertEqual(poor.calls(), {})

    def test_goes_shopping_for_them(self):
        c = Character.__new__(Character)
        c.keys, c.equipment = ring(Session(44, unlock=6, i57=1_000_000)), mock.MagicMock()
        c.equipment.has_merchant.return_value = True
        with mock.patch.object(Character, "in_town", new_callable=mock.PropertyMock) as in_town:
            in_town.return_value = True
            self.assertTrue(c._out_of_keys())
            c.keys.session.bag[THIEF_KEY] = 60
            self.assertFalse(c._out_of_keys())
            del c.keys.session.bag[THIEF_KEY]
            in_town.return_value = False
            self.assertFalse(c._out_of_keys())

    def test_spare_keys_are_goods_for_players(self):
        row = {"name": "Deluxe Chest Key - Grade 4", "type": "EtcItem", "etcitem_type": None, "price": PRICES[G4]}
        policy = StockPolicy(lambda i: row)
        self.assertEqual(policy.kind(G4), "loot")
        policy.scrolls_kept = dict
        self.assertEqual(policy.kind(G4), "key")
        self.assertGreater(SELLS["key"][0], NO_BUYER)
        self.assertGreater(SELLS["key"][1], NO_BUYER_OFFLINE)

    def test_one_key_waits_for_more(self):
        row = {"price": PRICES[G4], "type": "EtcItem"}
        book = PriceBook(SimpleNamespace(item=lambda i: row, item_price=lambda i: PRICES[G4], cost_price=lambda i: None), 0.5, 0.5)
        book.reckons = ring(Session()).key_worth
        traits, motives = dict(conscientiousness=0.5, stability=0.5, risk=0.5), {"economy": 0.5}

        def paths(count, **view):
            return {LootDisposition(book, traits, motives, random.Random(seed)).decide(
                Batch(G4, 1, count, "Deluxe Chest Key", "key"), MarketView(True, 0, 120, 2000.0, **view)).path for seed in range(20)}

        self.assertEqual(paths(1, pressed=False), {"keep"})
        self.assertEqual(paths(100, pressed=False), {"market_sell"})
        self.assertEqual(paths(1, pressed=True), {"npc_sell"})  # a full bag, no adena
        self.assertEqual(paths(1, pressed=False, offline=True), {"market_sell"})
        d = LootDisposition(book, traits, motives).decide(Batch(G4, 1, 1, "Deluxe Chest Key", "key"), MarketView(True, pressed=False, minute_value=2000.0))
        self.assertTrue(d.extra["talk"])  # in the bag, not in the warehouse

    def test_what_a_key_is_worth(self):
        r = ring(Session())
        self.assertGreater(r.key_worth(G4), 2 * PRICES[G4])
        self.assertEqual((r.key_worth(THIEF_KEY), r.key_worth(57)), (0.0, 0.0))

    def test_who_looks_for_keys(self):
        rich = dict(i57=1_000_000)
        self.assertEqual(ring(Session(44, **rich), exploration=0.2).wants(), {})
        count, most = ring(Session(44, **rich), exploration=0.9).wants()[G4]
        self.assertEqual(count, keys.KEYS_WANTED)
        self.assertGreater(most, PRICES[G4])

    def test_wishes_together(self):
        one = SimpleNamespace(keeps=lambda: {1: 2}, wants=lambda: {3: (1, 5)}, hopes=dict)
        self.assertEqual(Wishes(one, ring(Session(i6666=1))).keeps(), {1: 2, G2: 1})


class VisitTest(unittest.TestCase):
    def setUp(self):
        self.s = Session(i6666=3)
        self.foes = []
        self.fighter = SimpleNamespace(attackers=lambda now=None: self.foes, loot_near=lambda: [1])
        self.traveller = SimpleNamespace(walk=mock.Mock(return_value=True))
        self.visit = ChestVisit(self.s, self.traveller, self.fighter, ring(self.s), random.Random(1))

    def chest(self, npc_id=BOX24, x=300, oid=5, z=0):
        npc = SimpleNamespace(object_id=oid, npc_id=npc_id, x=x, y=0, z=z, dead=False)
        self.s.npcs[oid] = npc
        self.s.world.char.radar.entries[oid] = {"object_id": oid}
        return npc

    def test_opens_a_box_once(self):
        self.chest()
        drop = {"dropper_id": 5}
        self.s.world.pending_loot.append(drop)
        died = bytes([G.DIE]) + struct.pack("<8i", 5, *[0] * 7)
        self.s.answer = lambda: (self.foes.append({"object_id": 5}), [hear(died, 0.0) for hear in self.s.listeners])
        self.assertTrue(self.visit(time.time()))
        self.assertEqual(self.visit.tally, {chests.OPENED: 1})
        self.assertEqual(len(self.s.sent), 2)
        self.assertEqual(self.s.world.ignored, [5, 5])
        self.assertTrue(drop["mine"])
        self.foes.clear()
        self.assertFalse(self.visit(time.time()))

    def test_mimic_and_destroyed(self):
        self.chest(MIMIC24)
        shrug = bytes([0x2D]) + struct.pack("<2i", 77, 13)
        self.s.answer = lambda: [hear(shrug, 0.0) for hear in self.s.listeners]
        self.visit(time.time())
        self.assertEqual(self.visit.tally, {chests.MIMIC: 1})
        self.foes.clear()
        self.s.npcs.clear()
        self.chest(oid=6)
        self.s.answer = lambda: self.s.npcs.pop(6, None)
        self.visit(time.time() + 10)
        self.assertEqual(self.visit.tally[chests.DESTROYED], 1)

    def test_left_alone(self):
        for why, change in (("far", dict(x=3000)), ("on a ledge", dict(z=500)), ("no key", dict(npc_id=BOX42))):
            with self.subTest(why):
                self.s.npcs.clear()
                self.chest(**change)
                self.assertFalse(self.visit(time.time()))
        self.s.npcs.clear()
        self.chest()
        self.s.near = 1
        self.assertFalse(self.visit(time.time()))
        self.s.near, self.s.char.cur_hp = 0, 300
        self.assertFalse(self.visit(time.time()))
        self.s.char.cur_hp, self.s.char.level = 1000, 20
        self.assertFalse(self.visit(time.time()))
        self.assertEqual(self.s.sent, [])

    def test_with_a_party_only_what_lies_by_the_way(self):
        self.chest(x=500)
        self.assertFalse(self.visit(time.time(), alone=False))
        self.assertTrue(self.visit(time.time()))

    def test_reuse(self):
        self.s.bag = {THIEF_KEY: 20}
        self.s.char.skills = [{"id": 27, "level": 2}]
        self.chest()
        self.assertTrue(self.visit(time.time()))
        self.chest(oid=6)
        self.assertFalse(self.visit(time.time() + 60))
        self.assertTrue(self.visit(time.time() + 125))

    def test_not_among_monsters(self):
        def stands(*others, x=900):
            self.s.npcs.clear()
            self.s.sent.clear()
            self.visit._left.clear()
            self.visit._reuse.clear()
            self.chest(x=x)
            for i, (kind, at) in enumerate(others):
                self.chest(kind, x=at, oid=20 + i)
            return not self.visit(time.time())

        self.assertTrue(stands((WILD, 1300)))  # by the chest
        self.assertTrue(stands((WILD, 100)))  # by the way
        self.assertFalse(stands((WILD, 1500)))
        self.assertFalse(stands((WILD, -600)))
        self.assertFalse(stands((TAME, 1000), (TAME, 100)))
        self.assertTrue(stands((TAME, 1000), (TAME, 800)))  # a camp: one calls the other
        self.assertFalse(stands((GREY, 1000), (GUARD, 1000), (GUARD, 950)))
        self.assertTrue(self.s.sent)

    def test_crowd_seen_at_the_chest(self):
        chest = self.chest()
        self.traveller.walk.side_effect = lambda *a, **k: self.chest(WILD, x=500, oid=9) is not None
        now = time.time()
        self.visit(now)
        self.assertEqual(self.s.sent, [])
        self.assertLess(self.visit._left[chest.object_id], now + 60)  # soon again, when they are gone

    def test_attacked_on_the_way(self):
        self.chest()
        self.traveller.walk.side_effect = lambda *a, **k: self.foes.append({"object_id": 9})
        self.visit(time.time())
        self.assertEqual(self.s.sent, [])


if __name__ == "__main__":
    unittest.main()

"""
The shadow weapons for the coupons of the class change (:mod:`l2_agent.shadow`): which one, when, the exchange, and that
one in the hand hides neither the character's own weapon nor its wish for a better one. No server.

Run from ``l2_agent/``: ``python -m unittest tests.test_shadow``.
"""

import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent import arms_choice, shadow
from l2_agent.character import Character
from l2_agent.equipment import COUPONS, SOULSHOTS, SPIRITSHOTS, Equipment, shot_of
from l2_agent.session import parse_links
from l2_agent.shadow import LINK, MASTERS, WEAPONS, ShadowArms
from l2_agent.trade import Trader

DATA = Path(__file__).resolve().parents[2] / "L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data"
WARRIOR, KNIGHT, ROGUE, WIZARD, CLERIC, RANGER, WARLORD, MONK, SCAVENGER = 1, 4, 7, 11, 15, 9, 3, 47, 54
GLADIUS, KNIFE, STAFF, SHIELD, REAL, CLUB = 100, 101, 102, 103, 104, 105
COUPON_D, COUPON_C = 8869, 8870
TWO_HANDER, CRIMSON, SPIKED, MAGIC, KUKURI, MANA_DAGGER, JAMADHR, BOW_D, HAMMER = WEAPONS["D"]


def _weapon(item_id, kind, hands, p_atk, m_atk=0.0, grade="D", magic=None, price=float("nan")):
    return {"item_id": item_id, "name": str(item_id), "type": "Weapon", "bodypart": hands, "weapon_type": kind, "armor_type": None,
            "crystal_type": grade, "price": price, "for_npc": None, "is_magic_weapon": magic, "is_sellable": None,
            "stats": {"pAtk": p_atk, "mAtk": m_atk}, "etcitem_type": None}


ITEMS = {w["item_id"]: w for w in (
    _weapon(TWO_HANDER, "SWORD", "lrhand", 78.0, 39.0), _weapon(CRIMSON, "SWORD", "rhand", 64.0, 39.0),
    _weapon(SPIKED, "BLUNT", "rhand", 64.0, 39.0), _weapon(MAGIC, "BLUNT", "lrhand", 62.0, 57.0, magic=True),
    _weapon(KUKURI, "DAGGER", "rhand", 56.0, 39.0), _weapon(MANA_DAGGER, "DAGGER", "rhand", 45.0, 52.0, magic=True),
    _weapon(JAMADHR, "DUALFIST", "lrhand", 78.0, 39.0), _weapon(BOW_D, "BOW", "lrhand", 132.0, 39.0),
    _weapon(HAMMER, "POLE", "lrhand", 64.0, 39.0),
    _weapon(8926, "SWORD", "rhand", 139.0, 76.0, "C"), _weapon(8927, "POLE", "lrhand", 139.0, 76.0, "C"),
    _weapon(GLADIUS, "SWORD", "rhand", 17.0, 12.0, None, price=54_100.0),
    _weapon(CLUB, "BLUNT", "rhand", 17.0, 12.0, None, price=54_100.0),
    _weapon(KNIFE, "DAGGER", "rhand", 21.0, 17.0, None, price=136_000.0),
    _weapon(STAFF, "BLUNT", "lrhand", 16.0, 18.0, None, True, price=54_100.0),
    _weapon(REAL, "SWORD", "rhand", 92.0, 54.0, price=600_000.0))}
ITEMS[SHIELD] = {**_weapon(SHIELD, None, "lhand", 0.0, grade=None, price=5000.0), "type": "Armor"}
MASTER = 30288


class Town:
    """A town with one guild master in it, and what its merchants have."""

    here = "the area"

    def __init__(self, sold=(), near=True):
        self.sold, self.near, self.went = set(sold), near, []
        self.town = SimpleNamespace(contains=lambda *_: True)

    def nearest(self, npc_ids):
        return MASTER if self.near and MASTER in npc_ids else None

    def nearest_anywhere(self, npc_ids):
        return MASTER if MASTER in npc_ids else None

    def sold_here(self, item_id):
        return item_id in self.sold

    def go_to_npc(self, npc_id):
        self.went.append(npc_id)
        return True


def arms(class_id=WARRIOR, bag=(GLADIUS,), coupons=15, level=25, town=None, skills=(), c_coupons=0, counts=None):
    """The first of ``bag`` is worn, and a shield."""
    town = town or Town()
    items = [{"item_id": i, "object_id": n, "equipped": n == 1 or i == SHIELD, "count": 1, "mana": -1,
              "body_part": {"rhand": 0x80, "lrhand": 0x4000}.get(ITEMS[i]["bodypart"], 0x100)} for n, i in enumerate(bag, 1)]
    count = {COUPON_D: coupons, COUPON_C: c_coupons, **(counts or {})}
    session = SimpleNamespace(
        char=SimpleNamespace(class_id=class_id, level=level, items=items, skills=[{"id": i} for i in skills]), sent=[],
        knowledge=SimpleNamespace(item=ITEMS.get, item_name=str, skill_tree=lambda _c: [],
                                  nearest_spawn=lambda *_a: SimpleNamespace(distance=lambda *_: 500.0)),
        position=(0.0, 0.0, 0.0), world=SimpleNamespace(dead=False),
        item_count=lambda i: count.get(i, 0) + sum(x["item_id"] == i for x in items))
    session.send = session.sent.append
    e = Equipment(session, town, None, None)

    def exchange(npc, weapon, _link):
        coupon = COUPON_D if weapon in WEAPONS["D"] else COUPON_C
        if npc != MASTER or not count[coupon]:
            return False
        count[coupon] -= 1
        items.append({"item_id": weapon, "object_id": 50 + len(items), "equipped": 0, "count": 1, "mana": 90,
                      "body_part": {"rhand": 0x80, "lrhand": 0x4000}[ITEMS[weapon]["bodypart"]]})
        return True

    def wear(item, _slot=""):
        for i in items:
            if ITEMS.get(i["item_id"], ITEMS[SHIELD])["type"] == "Weapon":
                i["equipped"] = 0
        next(i for i in items if i["object_id"] == item["object_id"])["equipped"] = 1
        return True

    e.wear, e.auto_shots = wear, mock.Mock()
    e.stock = lambda order: items.extend({"item_id": i, "object_id": 80, "equipped": 0, "count": n, "mana": -1} for i, n in order.items()
                                         if i in town.sold)
    it = ShadowArms(session, e, SimpleNamespace(exchange=exchange), town, clock=lambda: 1000.0)
    it.count = count
    return it


def in_hand(it):
    return next((i["item_id"] for i in it.session.char.items if i["equipped"] and i["item_id"] != SHIELD), None)


class ChoiceTest(unittest.TestCase):
    def test_the_weapon_of_its_class(self):
        for class_id, bag, skills, want in (
                (WARRIOR, [GLADIUS], [], TWO_HANDER), (WARRIOR, [GLADIUS, SHIELD], [], CRIMSON),
                (KNIGHT, [GLADIUS, SHIELD], [153], CRIMSON), (KNIGHT, [CLUB], [153], SPIKED), (SCAVENGER, [CLUB, SHIELD], [], SPIKED),
                (ROGUE, [KNIFE], [209], KUKURI), (WIZARD, [STAFF], [], MAGIC), (CLERIC, [STAFF], [], MAGIC),
                (MONK, [GLADIUS], [210], JAMADHR), (WARLORD, [GLADIUS], [], HAMMER), (RANGER, [KNIFE], [], None)):
            self.assertEqual(arms(class_id, bag, skills=skills).pick(), want, (class_id, bag))

    def test_a_bow_only_with_arrows(self):
        self.assertEqual(arms(RANGER, [KNIFE], town=Town(sold=[1341])).pick(), BOW_D)
        self.assertEqual(arms(RANGER, [KNIFE], counts={1341: 300}).pick(), BOW_D)

    def test_its_skills_come_before_the_strength(self):
        with mock.patch.object(arms_choice.skill_data, "usable_with", lambda _i, weapon, *_: weapon == "BLUNT"):
            self.assertEqual(arms(WARRIOR, [GLADIUS], skills=[1]).pick(), SPIKED)

    def test_not_under_the_level_and_the_better_coupon_first(self):
        self.assertIsNone(arms(level=19).pick())
        self.assertEqual(arms(level=39, c_coupons=5).pick(), TWO_HANDER)
        self.assertEqual(arms(level=40, c_coupons=5).pick(), 8926)
        self.assertIsNone(arms(coupons=0).pick())

    def test_its_own_is_as_good(self):
        self.assertIsNone(arms(bag=[REAL]).pick())
        ITEMS[106] = _weapon(106, "SWORD", "rhand", 41.0, grade=None)
        self.addCleanup(ITEMS.pop, 106)
        self.assertEqual(arms(bag=[106]).pick(), TWO_HANDER)
        shots = {SOULSHOTS[""]: 500}
        self.assertIsNone(arms(bag=[106], counts=shots).pick())  # with shots the own hits harder than that without
        self.assertEqual(arms(bag=[106], counts={**shots, SOULSHOTS["D"]: 500}).pick(), TWO_HANDER)
        self.assertEqual(arms(bag=[GLADIUS], counts=shots).pick(), TWO_HANDER)


class ExchangeTest(unittest.TestCase):
    def test_two_at_once_and_one_in_the_hand(self):
        it = arms()
        self.assertTrue(it.due() and it.drop_by())
        self.assertEqual((it.count[COUPON_D], it.minutes_left(), in_hand(it)), (13, 180, TWO_HANDER))
        it.equipment.auto_shots.assert_called()
        self.assertFalse(it.due() or it.drop_by())
        self.assertEqual(shot_of(it.session), SOULSHOTS["D"], "it looks for the shots of the new weapon")
        self.assertEqual(shot_of(arms(WIZARD, [STAFF]).session), SPIRITSHOTS[""])

    def test_new_ones_when_little_is_left(self):
        it = arms()
        it.take()
        first, second = it.session.char.items[-2:]
        first["mana"], second["mana"] = 0, 61
        self.assertFalse(it.due())
        second["mana"] = 40
        self.assertTrue(it.due() and not it.due(10))
        self.assertTrue(it.take())
        self.assertEqual(it.count[COUPON_D], 11)
        it.count[COUPON_D] = 1
        for i in it.session.char.items:
            i["mana"] = min(i["mana"], 0)
        self.assertTrue(it.take(), "the last coupon")
        self.assertFalse(it.due())

    def test_a_master_who_gives_nothing_is_left_alone(self):
        it = arms()
        it.trader.exchange = lambda *_a: False
        self.assertFalse(it.take())
        self.assertIsNone(it.master())

    def test_far_from_a_master_only_a_trip(self):
        it = arms(town=Town(near=False))
        self.assertFalse(it.drop_by())
        self.assertTrue(it.take())
        self.assertEqual(it.traveller.went, [MASTER])

    def test_arrows_first(self):
        it = arms(RANGER, [KNIFE], town=Town(sold=[1341]))
        self.assertTrue(it.take())
        self.assertTrue(it.session.item_count(1341))
        self.assertEqual(in_hand(it), BOW_D)


class OwnWeaponTest(unittest.TestCase):
    """The shadow weapon is a guest: the own one stays, and so does the wish for a better one."""

    def setUp(self):
        self.it = arms()
        self.it.take()
        self.e = self.it.equipment

    def test_neither_is_for_sale(self):
        self.assertLessEqual({GLADIUS, TWO_HANDER} | COUPONS, self.e.not_for_sale())
        self.assertFalse(self.e.parts_with(), "no reason for a visit to the shops")
        self.assertIn(GLADIUS, self.e.own.to_wear())  # what the market keeps

    def test_it_still_wants_a_weapon_of_its_own(self):
        self.assertEqual(self.e.own.worn()["weapon"], 17.0)
        self.assertGreater(self.e.own.better(ITEMS[REAL]), 1.0)
        self.assertEqual(self.e.gear.worn()["weapon"], 78.0)

    def test_the_real_one_goes_into_the_hand_and_the_old_for_sale(self):
        self.it.session.char.items.append({"item_id": REAL, "object_id": 90, "equipped": 0, "mana": -1, "count": 1, "body_part": 0x80})
        self.e.wear_best()
        self.assertEqual(in_hand(self.it), REAL)
        self.assertNotIn(GLADIUS, self.e.not_for_sale())
        self.assertFalse(self.it.due())

    def test_no_swapping_while_it_lasts(self):
        self.e.wear = mock.Mock()
        self.e.wear_best()
        self.e.wear.assert_not_called()

    def test_without_a_shadow_item_nothing_changes(self):
        e = arms(coupons=0).equipment
        self.assertIs(e.own.bag(), e.session.char.items)
        self.assertEqual(e.own.to_wear(), e.gear.to_wear())


class AskedOftenTest(unittest.TestCase):
    """A hunter asks several times a second what it would sell: looked up again only when the bag has changed."""

    def test_only_a_change_makes_it_look_again(self):
        it = arms()
        it.take()
        e, items = it.equipment, it.session.char.items
        kept, worn = e.not_for_sale(), e.own.worn()
        with mock.patch.object(type(e.gear), "suits", side_effect=AssertionError("looked again")):
            self.assertEqual((e.not_for_sale(), e.own.worn()), (kept, worn))
        next(i for i in items if i["equipped"])["mana"] = 12  # a minute later nothing else is different
        with mock.patch.object(type(e.gear), "suits", side_effect=AssertionError("looked again")):
            e.not_for_sale()
        items.append({"item_id": REAL, "object_id": 90, "equipped": 0, "mana": -1, "count": 1, "body_part": 0x80})
        self.assertIn(REAL, e.not_for_sale())
        self.assertEqual(e.own.worn()["weapon"], 92.0)
        it.session.char.level = 19
        self.assertEqual(e.own.worn().get("weapon"), 17.0)

    def test_what_it_gives_may_be_changed(self):
        e = arms().equipment
        e.gear.worn()["weapon"] = 0.0
        self.assertEqual(e.gear.worn()["weapon"], 17.0)


class UsedUpTest(unittest.TestCase):
    def setUp(self):
        self.it = arms()
        self.it.take()
        self.it.tick(1.0)
        self.items = self.it.session.char.items

    def _gone(self):
        self.items.remove(next(i for i in self.items if i["equipped"]))

    def _tick(self, now):
        with mock.patch.object(shadow.packets, "build_use_item", lambda oid: oid):
            self.it.tick(now)

    def test_the_next_one_then_its_own(self):
        second = next(i["object_id"] for i in self.items if i["item_id"] == TWO_HANDER and not i["equipped"])
        self._gone()
        self._tick(2.0)
        self.assertEqual(self.it.session.sent, [second])
        self._tick(2.6)
        self.assertEqual(len(self.it.session.sent), 1, "no second packet at once")
        self.it.equipment.wear({"object_id": second})
        self.it.equipment.auto_shots.reset_mock()
        self._tick(4.0)
        self.it.equipment.auto_shots.assert_called_once()
        self._gone()
        self._tick(5.0)
        self.assertEqual(self.it.session.sent[1:], [1])

    def test_not_when_taken_off_or_dead(self):
        for i in self.items:
            i["equipped"] = 0
        self._tick(2.0)
        self._gone_all()
        self.it.session.world.dead = True
        self._tick(4.0)
        self.assertEqual(self.it.session.sent, [])

    def _gone_all(self):
        self.items[:] = [i for i in self.items if i["item_id"] == GLADIUS]

    def test_its_own_in_a_store(self):
        self.assertTrue(self.it.spare())
        self.assertEqual(in_hand(self.it), GLADIUS)
        self.assertFalse(self.it.spare())
        self.it.equipment.wear_best()
        self.assertEqual(in_hand(self.it), TWO_HANDER)

    def test_every_stay_in_a_store_spares_it(self):
        hands, c = [], Character.__new__(Character)
        c.arms, c.equipment, c._sat = self.it, self.it.equipment, False

        def sits(*_a, **_kw):
            hands.append(in_hand(self.it))
            return True

        c.market = SimpleNamespace(plan=lambda write: None, buy_items=list, market_sell=sits, market_buy=sits, serve=sits)
        for step in (c._do_market_sell, c._do_market_buy, c._do_craft_service):
            self.assertTrue(step())
            self.assertEqual((hands.pop(), in_hand(self.it)), (GLADIUS, TWO_HANDER), step.__name__)


class ServerFilesTest(unittest.TestCase):
    """The lists and the pages of the server the class counts on."""

    def test_the_lists(self):
        for number, grades in ((306893001, "D"), (306893002, "C"), (306893003, "DC")):
            text = (DATA / f"multisell/{number}.xml").read_text(encoding="utf-8")
            self.assertEqual({int(i) for i in re.findall(r"<npc>(\d+)</npc>", text)} - MASTERS, set(), number)
            self.assertEqual({int(i) for i in re.findall(r'<production count="1" id="(\d+)"', text)}, {i for g in grades for i in WEAPONS[g]})
            self.assertLessEqual({int(i) for i in re.findall(r'<ingredient count="1" id="(\d+)"', text)}, COUPONS)

    def test_the_way_through_a_masters_pages(self):
        first = (DATA / f"html/villagemaster/{MASTER}.htm").read_text(encoding="utf-8")
        second = (DATA / "scripts/custom/ShadowWeapons/exchange_d.html").read_text(encoding="utf-8")
        from l2_agent.dialog import Talker

        said, session = [], SimpleNamespace(knowledge=SimpleNamespace(npc_name=str), dialog=None, multisell=None)
        talker = Talker(session)

        def follow(link, expect=None):
            said.append(link.command)
            if "multisell" in link.command:
                session.multisell = {"received": 1e12, "list_id": 306893001}
                return None
            return page(second)

        def page(html):
            return SimpleNamespace(links=parse_links(html), html=html, received=1e12)

        talker.follow = follow
        trader = Trader(session, SimpleNamespace(visit=lambda _npc: page(first)), talker)
        self.assertEqual(trader._open(MASTER, LINK, "multisell")["list_id"], 306893001)
        self.assertEqual([c.split("_")[-1] for c in said], ["Script ShadowWeapons", "multisell 306893001"])


if __name__ == "__main__":
    unittest.main()

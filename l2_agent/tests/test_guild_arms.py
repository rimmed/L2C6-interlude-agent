"""
The weapons of the Adventurers' Guild (:mod:`l2_agent.guild_arms`): who may have which, when it goes there, the talk with
Miss Queen, and what becomes of them. No server.

Run from ``l2_agent/``: ``python -m unittest discover -s tests -p test_guild_arms.py``.
"""

import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent import guild_arms
from l2_agent.character import SHADOW_NEAR, Character
from l2_agent.config import State
from l2_agent.dialog import Talker
from l2_agent.equipment import GUILD_ARMS, LENT
from l2_agent.guild_arms import HAD, LINKS, QUEEN, TRAINEE, TRAVELLER, GuildArms
from l2_agent.knowledge import OF_SCRIPTS, Area, Knowledge
from l2_agent.session import parse_links
from l2_agent.trade import Trader

import test_shadow as fakes
from test_shadow import DATA, GLADIUS, ITEMS, KNIFE, MONK, REAL, ROGUE, STAFF, WARRIOR, WIZARD, in_hand

PAGES = DATA / "scripts/custom/MissQueen"
NOVICE, NOVICE_MAGE, WARLORD = 0, 10, 3
LONG_SWORD, CESTUS, TRAINEE_KNIFE, TRAINEE_STAFF, TRAINEE_BOW = 7821, 7819, 7818, 7816, 7820
BASTARD, JAMADHR, PONIARD, MAGE_STAFF, BOW, LONG_BOW = 7826, 7828, 7830, 7825, 7823, 7824
W = fakes._weapon
LENT_ITEMS = {w["item_id"]: w for w in (
    W(TRAINEE_STAFF, "BLUNT", "lrhand", 23.0, 24.0, None, True), W(7817, "BLUNT", "rhand", 24.0, 17.0, None),
    W(TRAINEE_KNIFE, "DAGGER", "rhand", 21.0, 17.0, None), W(CESTUS, "DUALFIST", "lrhand", 29.0, 17.0, None),
    W(TRAINEE_BOW, "BOW", "lrhand", 49.0, 17.0, None), W(LONG_SWORD, "SWORD", "rhand", 24.0, 17.0, None),
    W(7822, "BLUNT", "rhand", 41.0, 43.0, magic=True), W(BOW, "BOW", "lrhand", 105.0, 32.0), W(LONG_BOW, "BOW", "lrhand", 105.0, 32.0),
    W(MAGE_STAFF, "BLUNT", "lrhand", 50.0, 47.0, magic=True), W(BASTARD, "SWORD", "rhand", 51.0, 32.0),
    W(7827, "BLUNT", "rhand", 41.0, 43.0, magic=True), W(JAMADHR, "DUALFIST", "lrhand", 62.0, 32.0),
    W(7829, "BLUNT", "rhand", 51.0, 32.0), W(PONIARD, "DAGGER", "rhand", 45.0, 32.0), W(7831, "POLE", "lrhand", 51.0, 32.0))}


class Village(fakes.Town):
    def nearest(self, npc_ids):
        return super().nearest(npc_ids) or (QUEEN if self.near and QUEEN in npc_ids else None)

    def nearest_anywhere(self, npc_ids):
        return QUEEN

    def visit(self, _npc_id):
        return _page("31760")


def _page(name):
    html = (PAGES / f"{name}.htm").read_text(encoding="utf-8")
    return SimpleNamespace(links=parse_links(html), html=html, received=1e12)


def guild(class_id=WARRIOR, bag=(GLADIUS,), level=21, village=None, had=(), pk=0, near=True, given=(), shadow_coupons=0):
    """The first of ``bag`` is worn; ``given``: the coupons the server knows as given already."""
    village = village or Village(near=near)
    shadow = fakes.arms(class_id, bag, coupons=shadow_coupons, level=level, town=village)
    s, count = shadow.session, shadow.count
    s.char.pk_kills = pk
    s.knowledge.item_price = lambda i: 0 if i in LENT else 100
    s.knowledge.nearest_spawn = lambda *_a: SimpleNamespace(distance=lambda *_: 500.0 if near else 90000.0)
    s.wait_until = lambda done, _timeout: done()
    it = GuildArms(s, shadow.equipment, None, village, Talker(s), list(had), clock=lambda: 1000.0)
    it.shadow, it.count, it.asked = shadow, count, []

    def follow(link, **_kw):
        coupon = next(c for c, (ask, _, _) in LINKS.items() if re.search(ask, link.command))
        it.asked.append(coupon)
        if coupon in given:
            return _page("31760-01" if coupon == TRAINEE else "31760-04")
        count[coupon] = 1
        return _page("31760-02" if coupon == TRAINEE else "31760-05")

    def exchange(npc, weapon, link):
        coupon = next(c for c, weapons in GUILD_ARMS.items() if weapon in weapons)
        if npc != QUEEN or not count.get(coupon) or link != LINKS[coupon][1]:
            return False
        count[coupon] -= 1
        s.char.items.append({"item_id": weapon, "object_id": 200 + weapon, "equipped": 0, "count": 1, "mana": -1,
                             "body_part": {"rhand": 0x80, "lrhand": 0x4000}[ITEMS[weapon]["bodypart"]]})
        return True

    it.talker.follow = follow
    it.trader = SimpleNamespace(exchange=exchange)
    it.things = SimpleNamespace(destroy=lambda oid: s.char.items.remove(next(i for i in s.char.items if i["object_id"] == oid)))
    return it


class Case(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(ITEMS, LENT_ITEMS)
        patch.start()
        self.addCleanup(patch.stop)


class ChoiceTest(Case):
    def test_the_weapon_of_its_class(self):
        for class_id, bag, level, want in (
                (NOVICE, [GLADIUS], 6, LONG_SWORD), (NOVICE_MAGE, [STAFF], 6, TRAINEE_STAFF), (WARRIOR, [GLADIUS], 20, BASTARD),
                (WIZARD, [STAFF], 20, MAGE_STAFF)):
            self.assertEqual(guild(class_id, bag, level).pick(), want, (class_id, level))
        for class_id, bag, skill, want in ((MONK, [GLADIUS], 210, JAMADHR), (ROGUE, [KNIFE], 209, PONIARD)):
            it = guild(class_id, bag)
            it.session.char.skills = [{"id": skill}]
            self.assertEqual(it.pick(), want)
        archer = guild(ROGUE, [KNIFE], village=Village(sold=[1341]))
        archer.equipment.gear.favourite = "BOW"
        self.assertIn(archer.pick(), (BOW, LONG_BOW))
        archer.traveller.sold.clear()
        self.assertIsNone(archer.pick(), "no arrows")

    def test_who_gets_none(self):
        self.assertIsNone(guild(NOVICE, level=5).pick())
        self.assertIsNone(guild(level=26).pick())
        self.assertIsNone(guild(level=19).pick(), "it could not wear grade D")
        self.assertIsNone(guild(pk=1).pick())
        self.assertIsNone(guild(WARLORD, level=25).pick(), "of the second class")
        self.assertIsNone(guild(had=[TRAVELLER]).pick())
        self.assertIsNone(guild(bag=[REAL]).pick(), "its own is better")

    def test_a_coupon_in_the_bag_is_good_at_any_level(self):
        it = guild(level=30, had=[TRAVELLER])
        it.count[TRAVELLER] = 1
        self.assertTrue(it.take())
        self.assertEqual((in_hand(it), it.asked), (BASTARD, []))


class VisitTest(Case):
    def test_the_coupon_and_the_weapon(self):
        it = guild()
        self.assertTrue(it.due() and it.drop_by())
        self.assertEqual((it.asked, it.had, in_hand(it), it.traveller.went), ([TRAVELLER], [TRAVELLER], BASTARD, [QUEEN]))
        it.equipment.auto_shots.assert_called()
        self.assertFalse(it.due() or it.drop_by())

    def test_one_of_each_for_a_character(self):
        it = guild(NOVICE, level=18)
        self.assertTrue(it.take())
        self.assertEqual(in_hand(it), LONG_SWORD)
        it.session.char.class_id, it.session.char.level = WARRIOR, 20
        self.assertTrue(it.take())
        self.assertEqual((in_hand(it), it.had), (BASTARD, [TRAINEE, TRAVELLER]))
        self.assertNotIn(LONG_SWORD, [i["item_id"] for i in it.session.char.items], "nobody would buy it")

    def test_who_has_had_it_is_not_seen_there_again(self):
        it = guild(given=[TRAVELLER])
        self.assertFalse(it.take())
        self.assertEqual(it.had, [TRAVELLER])
        it.clock = lambda: 1e9
        self.assertFalse(it.due())

    def test_when_she_does_not_answer_it_tries_later(self):
        it = guild()
        it.traveller.visit = lambda _npc: None
        self.assertFalse(it.take())
        self.assertEqual((it.had, it.due()), ([], False))
        it.clock = lambda: 1000.0 + guild_arms.REFUSED_S
        self.assertTrue(it.due())

    def test_the_list_after_the_coupon_failed(self):
        it = guild()
        exchange, it.trader.exchange = it.trader.exchange, lambda *_a: False
        self.assertFalse(it.take())
        it.trader.exchange, it.clock = exchange, lambda: 1e5
        self.assertTrue(it.take())
        self.assertEqual(it.asked, [TRAVELLER], "the coupon is still there")

    def test_far_away_only_a_trip(self):
        it = guild(near=False)
        self.assertFalse(it.drop_by())
        self.assertTrue(it.take())


class WishTest(Case):
    def _wants(self, it):
        c = Character.__new__(Character)
        c.guild_arms = it
        return c._wants_guild_arms()

    def test_the_fewer_levels_are_left_the_more(self):
        self.assertEqual(self._wants(guild()), SHADOW_NEAR)
        trips = [self._wants(guild(level=n, near=False)) for n in (20, 23, 25, 26)]
        self.assertTrue(0.6 < trips[0] < trips[1] < trips[2] < SHADOW_NEAR, trips)
        self.assertEqual(trips[3], 0.0)
        self.assertLess(self._wants(guild(NOVICE, level=20, near=False)), trips[0])

    def test_no_trip_for_a_little(self):
        ITEMS[106] = W(106, "SWORD", "rhand", 46.0, grade=None)
        self.addCleanup(ITEMS.pop, 106, None)
        self.assertEqual(self._wants(guild(bag=[106], near=False)), 0.0)
        self.assertEqual(self._wants(guild(bag=[106])), SHADOW_NEAR)


class KeepingTest(Case):
    def test_an_own_weapon_beside_the_shadow_one(self):
        it = guild(shadow_coupons=15)
        it.equipment.fetch_arms()
        e = it.equipment
        self.assertEqual(in_hand(it), fakes.TWO_HANDER, "the stronger one in the hand")
        self.assertEqual(e.own.reserve()["item_id"], BASTARD)
        self.assertGreater(e.own.better(ITEMS[REAL]), 0.5)
        self.assertIn(BASTARD, [i["item_id"] for i in it.session.char.items])
        self.assertTrue(it.shadow.spare())
        self.assertEqual(in_hand(it), BASTARD, "in a store")

    def test_not_for_sale_and_thrown_away_when_outgrown(self):
        it = guild()
        it.take()
        self.assertLessEqual(LENT, it.equipment.not_for_sale())
        self.assertTrue(it.equipment.parts_with(), "the old one")
        it.session.char.items[:] = [i for i in it.session.char.items if i["item_id"] != GLADIUS]
        self.assertFalse(it.equipment.parts_with())
        it.session.char.items.append({"item_id": REAL, "object_id": 90, "equipped": 0, "mana": -1, "count": 1, "body_part": 0x80})
        it.equipment.wear_best()
        it.drop_by()
        self.assertEqual([i["item_id"] for i in it.session.char.items], [REAL])

    def test_kept_while_a_quest_wants_another_in_the_hand(self):
        it = guild()
        it.take()
        it.equipment.wear({"object_id": 1})
        it.drop_by()
        self.assertIn(BASTARD, [i["item_id"] for i in it.session.char.items])

    def test_remembered(self):
        self.assertEqual(State().guild_coupons, [])


class ServerFilesTest(Case):
    """The script, the lists and the pages of the server the class counts on."""

    def test_where_she_stands(self):
        script = (PAGES / "MissQueen.java").read_text(encoding="utf-8")
        spots = re.findall(r"^\s*new Location\((-?\d+), (-?\d+), (-?\d+),", script, re.M)
        self.assertEqual({tuple(map(int, p)) for p in spots}, set(OF_SCRIPTS[QUEEN]))
        k = Knowledge.__new__(Knowledge)
        self.assertEqual((k.nearest_spawn(QUEEN, -80000, 240000).x, k.nearest_spawn(QUEEN, -13000, 122000).x), (-84119, -14048))
        gludio = Area("Gludio", -20000, -10000, 118000, 128000)
        self.assertEqual([p.y for p in k.spawn_points(QUEEN, gludio)], [123184])
        self.assertIsNone(k.nearest_spawn(QUEEN, 0, 0, Area("nowhere", 0, 1, 0, 1)))

    def test_the_lists(self):
        for coupon, (_, link, _) in LINKS.items():
            text = (DATA / f"multisell/{re.search(r'[0-9]+', link)[0]}.xml").read_text(encoding="utf-8")
            self.assertEqual({int(i) for i in re.findall(r'<production id="(\d+)"', text)}, set(GUILD_ARMS[coupon]))
            self.assertEqual({int(i) for i in re.findall(r'<ingredient id="(\d+)"', text)}, {coupon})

    def test_the_links_of_her_page(self):
        for coupon, (ask, arms, _) in LINKS.items():
            session = SimpleNamespace(knowledge=SimpleNamespace(npc_name=str), dialog=None, multisell=None)
            talker, said = Talker(session), []
            self.assertRegex(talker.choose(_page("31760"), ask).command, r"^Script MissQueen \w+_coupon$")

            def follow(link, expect=None):
                said.append(link.command)
                session.multisell = {"received": 1e12, "list_id": 1}

            talker.follow = follow
            self.assertTrue(Trader(session, SimpleNamespace(visit=lambda _n: _page("31760")), talker)._open(QUEEN, arms, "multisell"))
            self.assertRegex(said[0], r"\d+_multisell 31760600[13]$|_multisell 31760600[13]$")
            self.assertNotIn("exc_", said[0])

    def test_her_answers(self):
        for page, had in (("01", True), ("02", False), ("03", False), ("04", True), ("05", False), ("06", False)):
            self.assertEqual(bool(re.search(HAD, _page(f"31760-{page}").html)), had, page)


if __name__ == "__main__":
    unittest.main()

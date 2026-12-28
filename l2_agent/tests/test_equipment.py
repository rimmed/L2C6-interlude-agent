"""
What a character wears, counts as its shots and never sells (:mod:`l2_agent.equipment`).

Run from ``l2_agent/``: ``python -m unittest tests.test_equipment``.
"""

import unittest
from types import SimpleNamespace

from l2_agent.dialog import Talker
from l2_agent.equipment import KEEP, SHIELD_MASTERY, Equipment, _strength, shots_in_bag, shots_left, staff_shot
from l2_client import packets

WARRIOR, KNIGHT, MONK, WIZARD, CLERIC = 1, 4, 47, 11, 15
SWORD, FISTS, STAFF, SHIELD, SQUIRES = 129, 262, 189, 2493, 2369


def _item(kind, bodypart, weapon=None, grade="D", price=1000.0, magic=False, **stats):
    return {"name": "", "type": kind, "bodypart": bodypart, "weapon_type": weapon, "armor_type": None, "price": price,
            "crystal_type": grade, "for_npc": None, "is_magic_weapon": magic, "stats": stats}


ITEMS = {SWORD: _item("Weapon", "rhand", "SWORD", pAtk=100.0), FISTS: _item("Weapon", "lrhand", "DUALFIST", pAtk=112.0),
         SQUIRES: _item("Weapon", "rhand", "SWORD", None, pAtk=6.0), SHIELD: _item("Armor", "lhand", price=78400.0),
         STAFF: _item("Weapon", "rhand", "BLUNT", magic=True, mAtk=80.0)}
for item_id, row in ITEMS.items():
    row["item_id"] = item_id


def equipment(class_id, bag, worn=(), skills=(), counts=None) -> Equipment:
    items = [{"item_id": i, "object_id": n, "equipped": i in worn} for n, i in enumerate((*worn, *bag), 1)]
    session = SimpleNamespace(char=SimpleNamespace(class_id=class_id, items=items, skills=[{"id": s} for s in skills]),
                              knowledge=SimpleNamespace(item=ITEMS.get), item_count=lambda i: (counts or {}).get(i, 0))
    e = Equipment(session, None, None, None)
    e.put_on = []

    def wear(item, slot=""):
        item["equipped"] = True
        e.put_on.append((item["item_id"], slot))
        return True

    e.wear = wear
    return e


class WearTest(unittest.TestCase):
    def test_a_monk_fights_with_its_fists(self):
        """2026-12-25: monks wore a Squire's Sword and offered their Scallop Jamadhr for sale."""
        e = equipment(MONK, [FISTS], worn=[SQUIRES], skills=[210])
        e.wear_best()
        self.assertEqual(e.put_on, [(FISTS, "weapon")])
        e = equipment(MONK, [SQUIRES], skills=[210])  # nothing better in the bag
        e.wear_best()
        self.assertEqual(e.put_on, [(SQUIRES, "weapon")])

    def test_the_better_weapon_is_not_for_sale(self):
        e = equipment(WARRIOR, [SWORD], worn=[SQUIRES])
        self.assertEqual(e.gear.to_wear(), {SWORD})  # a quest wants the other in hand, or it was not put on
        e._held = SQUIRES
        e.wear_best()
        self.assertEqual((e.put_on, e.gear.to_wear()), ([], {SWORD}))
        self.assertEqual(equipment(WARRIOR, [SQUIRES], worn=[SWORD]).gear.to_wear(), set())
        self.assertEqual(equipment(CLERIC, [SWORD], worn=[STAFF]).gear.to_wear(), set())  # not its weapon

    def test_gear_of_a_lost_level_is_taken_off_and_kept(self):
        """
        2026-12-27: a warlock died from level 61 to 60, bought 40 earrings, each in the place of the last one, and put its
        staff and robe up for sale. With one piece over its grade it plays at 22 % of the speed.
        """
        old, new = 862, 850
        ITEMS[old] = {**_item("Armor", "rear;lear", grade="A", mDef=60.0), "item_id": old}
        ITEMS[new] = {**_item("Armor", "rear;lear", grade="C", mDef=40.0), "item_id": new}
        for level, off in ((60, 1), (61, None)):
            e = equipment(WARRIOR, [new], worn=[old])
            e.session.char.level = level
            e.session.char.items.insert(1, {"item_id": new, "object_id": 9, "equipped": True})
            taken = []
            e._take_off = lambda item: (item.update(equipped=False), taken.append(item["object_id"]))
            e.wear_best()
            self.assertEqual(taken, [off] if off else [], level)
            self.assertEqual(e.gear.waiting(), {"ear": {old}} if off else {})
            self.assertEqual(old in e.gear.to_wear(), bool(off), "not for sale")
            self.assertGreater(e.gear.better(ITEMS[new], {}), 0, "a weaker one meanwhile")
            self.assertEqual(e.gear.stopgap(ITEMS[new], 1_000_000), 40_000 if off else None, "and no dear one")
        e.session.char.level = 55
        self.assertEqual(e.gear.waiting(), {}, "loot of a far grade is for sale")

    def test_armor_of_one_piece_against_two(self):
        """2026-12-28: a Maestro wore the leather it had made for sale in the place of its breastplate and its gaiters."""
        coat, plate, gaiters, robe = 870, 871, 872, 873
        for i, part, p_def in ((coat, "onepiece", 249.0), (plate, "chest", 205.0), (gaiters, "legs", 128.0), (robe, "onepiece", 340.0)):
            ITEMS[i] = {**_item("Armor", part, pDef=p_def), "item_id": i}
        for bag, puts in ((coat, []), (robe, [(robe, "chest")])):
            e = equipment(WARRIOR, [bag], worn=[plate, gaiters])
            e.wear_best()
            self.assertEqual(e.put_on, puts)

    def test_a_shield_beside_a_one_handed_weapon(self):
        self.assertGreater(_strength(ITEMS[SHIELD], False), 0.0)
        for class_id, worn, skills, puts in ((KNIGHT, [SWORD], [SHIELD_MASTERY], True), (WARRIOR, [SWORD], [], True),
                                             (MONK, [FISTS], [210], False), (CLERIC, [STAFF], [], False)):
            e = equipment(class_id, [SHIELD], worn=worn, skills=skills)
            e.wear_best()
            self.assertEqual(e.put_on, [(SHIELD, "lhand")] if puts else [], class_id)

    def test_a_two_handed_weapon_of_its_own(self):
        """2026-12-26: a Warrior took a Squire's Sword and offered its Berserker Blade for sale."""
        ITEMS[5286] = {**_item("Weapon", "lrhand", "SWORD", "D", pAtk=190.0), "item_id": 5286}
        for bag, skills, puts in (([5286], [], [(5286, "weapon")]), ([SWORD, 5286], [], [(5286, "weapon")]),
                                  ([SWORD, 5286], [SHIELD_MASTERY], [(SWORD, "weapon")])):
            e = equipment(WARRIOR, bag, skills=skills)
            e.wear_best()
            self.assertEqual(e.put_on, puts)
        self.assertFalse(equipment(WARRIOR, [])._suits(ITEMS[5286]))  # it would not buy one
        e = equipment(WARRIOR, [SQUIRES], worn=[5286])
        e.wear_best()
        self.assertEqual(e.put_on, [])

    def test_the_favourite_kind_of_weapon(self):
        """2026-12-26: a Hawkeye took its dagger and sold 2000 arrows."""
        ITEMS[290] = {**_item("Weapon", "lrhand", "BOW", "D", pAtk=300.0), "item_id": 290}
        ITEMS[225] = {**_item("Weapon", "rhand", "DAGGER", "D", pAtk=90.0), "item_id": 225}
        for favourite, arrows, puts in (("BOW", 200, 290), ("BOW", 0, 225), ("", 200, 225)):
            e = equipment(7, [225, 290, *([1341] if arrows else [])], skills=[209])
            e.gear.favourite = favourite
            e.wear_best()
            self.assertEqual(e.put_on, [(puts, "weapon")])
            self.assertEqual(e.gear._favourite(ITEMS[290]), puts == 290)

    def test_a_lost_level(self):
        """2026-12-27: at level 39 one ring of grade C in the second place kept a Warcryer slow and weak for hours."""
        ITEMS[881] = {**_item("Armor", "rfinger;lfinger", None, "C", mDef=30.0), "item_id": 881}
        ITEMS[882] = {**_item("Armor", "rfinger;lfinger", None, "D", mDef=20.0), "item_id": 882}
        ITEMS[70] = {**_item("Weapon", "rhand", "SWORD", "C", pAtk=200.0), "item_id": 70}
        for bag, off in (([882, 882, SWORD], [70, 881]), ([882], [881])):  # a weapon too strong is better than none
            e, taken = equipment(WARRIOR, bag, worn=[70, 881]), []
            e.session.char.level, e.session.knowledge.item_name = 40, str
            e._take_off = lambda item, t=taken: (item.update(equipped=False), t.append(item["item_id"]))
            e.follow_level()
            self.assertEqual(taken, [])
            e.session.char.level = 39
            e.follow_level()
            self.assertEqual(taken, off)
            self.assertIn(882, [i for i, _ in e.put_on])
            self.assertLessEqual({881, 70}, e.gear.to_wear())  # for level 40 again
            e.session.char.level = 37
            self.assertNotIn(881, e.gear.to_wear())

    def test_arrows_of_the_best_bow(self):
        """2026-12-27: without arrows for its bow a Phantom Ranger went on with a quest's bow and never bought any."""
        ITEMS[286] = {**_item("Weapon", "lrhand", "BOW", "C", pAtk=400.0), "item_id": 286}
        ITEMS[3028] = {**_item("Weapon", "lrhand", "BOW", None, pAtk=80.0), "item_id": 3028}
        for favourite, counts, arrow, out in (("BOW", {17: 210}, 1342, True), ("BOW", {1342: 500}, 1342, False),
                                              ("", {17: 210}, 17, False)):
            e = equipment(7, [286, *counts], worn=[3028], counts=counts)
            e.gear.favourite, e.gear.allowed = favourite, lambda *_: True
            self.assertEqual((e._arrow_item(), e.out_of_arrows()), (arrow, out))
            self.assertEqual(286 in e._own_weapons(), favourite == "BOW")
        self.assertFalse(equipment(WARRIOR, [], worn=[SWORD]).out_of_arrows())

    def test_keeps_its_weapon_beside_the_one_of_a_quest(self):
        """2026-12-27: with a quest's bow in hand a Phantom Ranger sold its own one."""
        self.assertEqual(equipment(WARRIOR, [SWORD], worn=[SQUIRES])._own_weapons(), {SWORD})

    def test_a_rogue_keeps_its_light_armor(self):
        ITEMS[391] = {**_item("Armor", "chest", pDef=60.0), "armor_type": "LIGHT", "item_id": 391}
        ITEMS[26] = {**_item("Armor", "chest", grade=None, pDef=90.0), "armor_type": "HEAVY", "item_id": 26}
        for class_id, skills, puts in ((7, [209, 233], []), (WARRIOR, [231], [(26, "chest")]), (MONK, [210, 233], [])):
            e = equipment(class_id, [26], worn=[391], skills=skills)
            e.wear_best()
            self.assertEqual(e.put_on, puts, class_id)

    def test_only_who_knows_shields_would_buy_one(self):
        self.assertTrue(equipment(KNIGHT, [], [SWORD], [SHIELD_MASTERY])._suits(ITEMS[SHIELD], False))
        self.assertFalse(equipment(WARRIOR, [], [SWORD])._suits(ITEMS[SHIELD], False))


class StaffTest(unittest.TestCase):
    """2026-12-27: healers alone, hitting with a staff, died with a thousand spiritshots and not one soulshot."""

    def test_soulshots_for_the_staff_of_a_support(self):
        self.assertEqual(staff_shot(equipment(CLERIC, [], worn=[STAFF]).session), 1463)
        self.assertIsNone(staff_shot(equipment(WIZARD, [], worn=[STAFF]).session))
        self.assertIsNone(staff_shot(equipment(CLERIC, []).session))
        e = equipment(CLERIC, [], worn=[STAFF], counts={1463: 500, 2510: 500})
        sent = []
        e.session.send = sent.append
        e.auto_shots()
        self.assertEqual(len(sent), 2)


class TalkTest(unittest.TestCase):
    def test_stands_up_to_talk(self):
        """2026-12-26: fifteen clicks at Voltar, sitting."""
        world, sent = SimpleNamespace(sitting=True), []

        def send(packet):
            sent.append(packet)
            if packet == packets.build_request_action_use(0):
                world.sitting = False

        s = SimpleNamespace(world=world, send=send, position=(0, 0, 0), dialog=None, distance=lambda x, y: 0.0,
                            wait_until=lambda done, timeout: done())
        self.assertIsNone(Talker(s).open(SimpleNamespace(object_id=7, npc_id=30615, x=0, y=0)))
        self.assertEqual(sent[0], packets.build_request_action_use(0))
        self.assertEqual(len(sent), 3)


class ShotsTest(unittest.TestCase):
    def test_the_blessed_ones_of_a_mystic(self):
        """2026-12-25: first classes counted as fighters; with 2000 blessed spiritshots they said "шоти нуль"."""
        for class_id in (WIZARD, CLERIC):
            self.assertEqual(shots_in_bag(equipment(class_id, [], [STAFF], counts={3948: 1997, 1463: 5}).session), 1997)
        self.assertEqual(shots_in_bag(equipment(WARRIOR, [], [SWORD], counts={3948: 1997, 1463: 5}).session), 5)

    def test_the_beginners_and_no_weapon(self):
        self.assertEqual(shots_in_bag(equipment(WARRIOR, [], [SQUIRES], counts={5789: 300, 1835: 1}).session), 301)
        self.assertEqual(shots_in_bag(equipment(WIZARD, [], counts={3947: 2, 2510: 3, 1463: 9}).session), 5)

    def test_a_mystic_with_blessed_ones_needs_no_others(self):
        """It went to the shop and the market for 2451 plain ones, and left its party «СС закінчились»."""
        session = equipment(CLERIC, [], [STAFF], counts={3948: 1997, 3949: 7}).session
        self.assertEqual(shots_left(session, 2510), 1997)
        self.assertEqual(shots_left(session, 3948), 1997)
        self.assertEqual(shots_left(session, 1463), 0)

    def test_the_last_blessed_ones_and_many_plain(self):
        """The blessed ones go first, but few of them are no lack of shots while there are plain ones."""
        session = equipment(CLERIC, [], [STAFF], counts={3948: 5, 2510: 1200}).session
        self.assertEqual(shots_left(session, 3948), 1205)

    def test_they_are_not_sold(self):
        self.assertTrue({3947, 3948, 3949, 3950, 3951, 3952} <= KEEP)


if __name__ == "__main__":
    unittest.main()

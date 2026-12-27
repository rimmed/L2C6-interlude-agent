"""
What a character wears, counts as its shots and never sells (:mod:`l2_agent.equipment`).

Run from ``l2_agent/``: ``python -m unittest tests.test_equipment``.
"""

import unittest
from types import SimpleNamespace

from l2_agent.equipment import KEEP, SHIELD_MASTERY, Equipment, _strength, shots_in_bag, shots_left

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

    def test_a_shield_beside_a_one_handed_weapon(self):
        self.assertGreater(_strength(ITEMS[SHIELD], False), 0.0)
        for class_id, worn, skills, puts in ((KNIGHT, [SWORD], [SHIELD_MASTERY], True), (WARRIOR, [SWORD], [], True),
                                             (MONK, [FISTS], [210], False), (CLERIC, [STAFF], [], False)):
            e = equipment(class_id, [SHIELD], worn=worn, skills=skills)
            e.wear_best()
            self.assertEqual(e.put_on, [(SHIELD, "lhand")] if puts else [], class_id)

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

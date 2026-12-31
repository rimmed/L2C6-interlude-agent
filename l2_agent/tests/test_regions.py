"""
The towns and how each class fights (:mod:`l2_agent.regions`): where a character is and hunts by its level, and which
weapon it takes. No server.

Run from ``l2_agent/``: ``python -m unittest tests.test_regions``.
"""

import random
import unittest
from collections import Counter
from types import SimpleNamespace

from l2_agent.equipment import arrows_of
from l2_agent.gear import ARROWS, GearRater
from l2_agent.hunting import Hunter
from l2_agent.regions import (BOW, CLASS_TRAITS, DAGGER, DAGGER_MASTERY, DUAL, FAR_TOWNS, FISTS, ONE_HANDED, POLE, REGIONS, TOWNS,
                              TWO_HANDED, is_mage, race_of, trait_of)
from l2_agent.travel import Traveller
from l2_client.constants import NUKERS

#: the squares of the far towns (where the gatekeepers put who comes there)
SQUARES = {"Heine": (111115, 219017), "Oren": (82321, 55139), "Hunters Village": (116589, 76268), "Aden": (147450, 26741),
           "Goddard": (147725, -56517), "Rune": (43835, -47749), "Schuttgart": (87358, -141982)}
KNIGHT, ORC, DWARF = 5, 46, 57


def traveller(x, y, level, class_id=KNIGHT) -> Traveller:
    t = Traveller.__new__(Traveller)
    t.session = SimpleNamespace(position=(x, y, 0), char=SimpleNamespace(class_id=class_id, level=level), adena=0)
    return t


class TownsTest(unittest.TestCase):
    def test_every_town_is_known_from_forty_on(self):
        self.assertEqual({t.name for t in FAR_TOWNS}, set(SQUARES))
        for name, (x, y) in SQUARES.items():
            for class_id in (KNIGHT, 21, 33, ORC, DWARF):
                self.assertEqual(traveller(x, y, 45, class_id).here.name, name)

    def test_under_forty_nothing_has_changed(self):
        self.assertEqual(traveller(*SQUARES["Schuttgart"], 25, 54).here.name, "Dwarven Village")
        self.assertEqual(traveller(*SQUARES["Hunters Village"], 30).here.name, "Giran")
        t = traveller(82480, 149087, 30)
        self.assertEqual([a.name for a in Hunter(t.session, t, None, None)._elsewhere()], ["Dion", "Gludio", "Gludin", "Giran"])
        beginner = traveller(82480, 149087, 10)
        beyond = Hunter(beginner.session, beginner, None, None)._elsewhere()
        self.assertEqual(beyond[0].name, "Talking Island", "its own land first: nothing for it in Giran")
        self.assertEqual({a.name for a in beyond}, {r.area.name for r in REGIONS.values()})
        at_home = traveller(-84000, 243000, 10)
        self.assertNotIn("Talking Island", [a.name for a in Hunter(at_home.session, at_home, None, None)._elsewhere()])

    def test_there_is_a_place_for_every_level(self):
        for level in range(40, 79):
            towns = [t.name for t in TOWNS if t.suits(level)]
            self.assertGreaterEqual(len(towns), 3, level)
            t = traveller(82480, 149087, level)
            self.assertEqual({a.name for a in Hunter(t.session, t, None, None)._elsewhere()}, set(towns))

    def test_the_near_towns_mostly_first(self):
        t = traveller(*SQUARES["Goddard"], 70)
        hunter = Hunter(t.session, t, None, None)
        hunter.rng = random.Random(4)
        first = Counter(hunter._elsewhere()[0].name for _ in range(400))
        self.assertEqual(first.most_common(1)[0][0], "Goddard")
        self.assertGreater(len(first), 3, "not all of them in one place")

    def test_from_giran_at_seventy_to_a_far_town(self):
        t = traveller(82480, 149087, 70)
        t.session.knowledge = SimpleNamespace(hunting_grounds=lambda area, *_, **__: [] if area.name == "Giran" else [
            {"name": area.name, "level": 70, "count": 5, "cx": area.x_min, "cy": area.y_min, "cz": -3000}])
        hunter = Hunter(t.session, t, None, None)
        hunter._way = lambda ground: 0.0
        self.assertIn(hunter._choose_ground(70, keep=False)["name"], {x.name for x in TOWNS if x.suits(70)})


def weapon(item_id, kind, bodypart="rhand", grade="C", p_atk=100.0, magic=False):
    return {"item_id": item_id, "type": "Weapon", "bodypart": bodypart, "weapon_type": kind, "armor_type": None,
            "crystal_type": grade, "for_npc": None, "is_magic_weapon": magic, "price": 1.0,
            "stats": {"pAtk": p_atk, "mAtk": p_atk}}


SWORD, AXE, SPEAR, DUALS, CLAWS, KNIFE, LONGBOW, STAFF, D_BOW = range(1, 10)
WEAPONS = {w["item_id"]: w for w in (
    weapon(SWORD, "SWORD", p_atk=156), weapon(AXE, "BLUNT", "lrhand", p_atk=190), weapon(SPEAR, "POLE", "lrhand", p_atk=156),
    weapon(DUALS, "DUAL", "lrhand", p_atk=190), weapon(CLAWS, "DUALFIST", "lrhand", p_atk=190),
    weapon(KNIFE, "DAGGER", p_atk=136), weapon(LONGBOW, "BOW", "lrhand", p_atk=323),
    weapon(STAFF, "BLUNT", "lrhand", p_atk=120, magic=True), weapon(D_BOW, "BOW", "lrhand", "D", 200))}


def rater(class_id, bag, worn=(), skills=(), level=45) -> GearRater:
    items = [{"item_id": i, "object_id": n, "equipped": i in worn} for n, i in enumerate((*worn, *bag), 1)]
    return GearRater(SimpleNamespace(char=SimpleNamespace(class_id=class_id, level=level, items=items,
                                                          skills=[{"id": s} for s in skills]),
                                     knowledge=SimpleNamespace(item=WEAPONS.get)))


class TraitsTest(unittest.TestCase):
    def test_every_class_has_one(self):
        self.assertEqual(set(CLASS_TRAITS), {*range(0, 58), *range(88, 119)})
        mystics = {c for c in CLASS_TRAITS if is_mage(c)}
        self.assertLess(set(NUKERS), mystics)
        self.assertEqual({c for c in mystics if c >= 88}, {94, 95, 96, 97, 98, 103, 104, 105, 110, 111, 112, 115, 116})
        self.assertFalse(any(race_of(c) == 4 for c in mystics), "no dwarf casts")

    def test_the_weapon_of_the_second_and_third_classes(self):
        for kind, classes in ((DUAL, (2, 88, 34, 107)), (POLE, (3, 89)), (DAGGER, (8, 23, 36, 93, 101, 108)),
                              (BOW, (9, 24, 37, 92, 102, 109)), (TWO_HANDED, (46, 113)), (FISTS, (48, 114)),
                              (ONE_HANDED, (5, 6, 20, 21, 33, 55, 57, 90, 91, 99, 100, 106, 117, 118))):
            for class_id in classes:
                self.assertEqual(trait_of(class_id).own(), (kind,), class_id)

    def test_each_takes_its_own_out_of_the_bag(self):
        everything = [i for i in WEAPONS if i != D_BOW]
        for class_id, takes in ((2, DUALS), (3, SPEAR), (46, AXE), (48, CLAWS), (8, KNIFE), (9, LONGBOW), (5, SWORD),
                                (57, SWORD), (12, STAFF), (51, STAFF)):
            best = rater(class_id, [*everything, ARROWS["C"]]).best_in_bag()
            self.assertEqual(best["weapon"]["item_id"], takes, class_id)

    def test_another_weapon_until_it_has_its_own(self):
        """A warlord without a pole fights with a sword, and would still buy the pole that is no stronger."""
        warlord = rater(3, [], worn=[SWORD])
        self.assertGreater(warlord.better(WEAPONS[SPEAR]), 0.0)
        self.assertEqual(warlord.better(WEAPONS[DUALS]), 0.0)
        self.assertFalse(rater(3, [], worn=[SPEAR]).suits(WEAPONS[SWORD]))

    def test_a_bow_without_arrows_is_a_stick(self):
        archer = rater(9, [SWORD], worn=[LONGBOW])
        self.assertEqual(archer.best_in_bag()["weapon"]["item_id"], SWORD)
        self.assertEqual(rater(9, [SWORD, ARROWS["D"]], worn=[LONGBOW]).best_in_bag()["weapon"]["item_id"], SWORD)
        self.assertEqual(rater(9, [SWORD, ARROWS["C"]], worn=[LONGBOW]).best_in_bag(), {})
        self.assertEqual(arrows_of(archer.session), 1342)
        self.assertIsNone(arrows_of(rater(5, [], worn=[SWORD]).session))

    def test_the_first_class_fights_with_its_dagger_once_it_has_learnt_to(self):
        self.assertEqual(trait_of(7).own(), (ONE_HANDED,))
        self.assertEqual(trait_of(7).own({DAGGER_MASTERY}), (DAGGER,))
        self.assertFalse(rater(7, [], worn=[SWORD]).suits(WEAPONS[KNIFE]))
        self.assertTrue(rater(7, [], worn=[SWORD], skills=[DAGGER_MASTERY]).suits(WEAPONS[KNIFE]))
        for class_id in (1, 45, 4, 54):  # as before: no spear, no two-handed axe before the second class
            self.assertFalse(any(rater(class_id, []).suits(WEAPONS[w]) for w in (AXE, SPEAR, DUALS, CLAWS, KNIFE)))


if __name__ == "__main__":
    unittest.main()

"""
What is learned first and when the character goes to its trainer (2026-12-29: 23 of 25 mystics of level 14-18 with the
Wind Strike of level 7 and thousands of SP), and the orc mystic with its toggle.

Run from ``l2_agent/``: ``python -m unittest tests.test_learning``.
"""

import time
import unittest
from types import SimpleNamespace
from unittest import mock

from l2_agent import skills
from l2_agent.combat import TOGGLE_ANSWER_S, Fighter
from l2_agent.knowledge import Point
from l2_agent.skills import FIGHTS, HEALS, OTHERS, PASSIVES, SkillTrainer, use_of
from l2_agent.spells import count_as_caster
from l2_client.tools.data import skill_data

MYSTIC, FIGHTER, SCAVENGER, CLERIC, WARLOCK, ORC = 10, 0, 54, 15, 14, 49
WIND, ICE, HEAL, CURE, ARMOR, ANTI, MIGHT = 1177, 1184, 1011, 1012, 244, 146, 1068
LIFE_DRAIN, DRAIN_BOOK, SOUL_CRY = 1090, 1525, 1001
TEACHER, HERE, FAR = 30030, Point(0, 0, 0), Point(60000, 0, 0)


def row(skill, level, sp, book=None, at=7):
    return {"skill_id": skill, "skill_level": level, "sp": sp, "get_level": at, "learned_by_npc": True,
            "items": [{"item_id": book, "count": 1}] if book else None}


TREE = [row(ARMOR, 1, 470), row(ANTI, 1, 240), row(HEAL, 1, 160), row(WIND, 2, 240), row(WIND, 3, 240), row(MIGHT, 1, 470),
        row(WIND, 4, 1100, at=14), row(WIND, 5, 1100, at=14)]
ORC_TREE = [row(250, 1, 520), row(251, 1, 260), row(LIFE_DRAIN, 1, 520, DRAIN_BOOK)]


def trainer(sp, tree=TREE, class_id=MYSTIC, level=14, known=((WIND, 1),), bag=(), sold=(), teacher=HERE):
    knowledge = SimpleNamespace(skill_tree=lambda c: tree, trainers=lambda: [{"npc_id": TEACHER, "class_ids": [class_id]}],
                                nearest_spawn=lambda n, x, y, area=None: teacher if area is None or teacher == HERE else None)
    s = SimpleNamespace(char=SimpleNamespace(class_id=class_id, level=level, sp=sp, skills=[{"id": i, "level": n} for i, n in known]),
                        knowledge=knowledge, position=(0, 0, 0), item_count=lambda i: int(i in bag))
    t = SkillTrainer(s, SimpleNamespace(here="village", fare=lambda goal: 100), None)
    t.sold = lambda books: [b for b in books if b in sold]
    return t


class OrderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        skill_data.load_skill_data()

    def names(self, t):
        return [(i, n) for i, n, _ in t.due()]

    def test_what_a_skill_is_for(self):
        for skill, class_id, use in ((WIND, MYSTIC, FIGHTS), (HEAL, MYSTIC, HEALS), (HEAL, CLERIC, FIGHTS), (ARMOR, MYSTIC, PASSIVES),
                                     (CURE, MYSTIC, OTHERS), (MIGHT, MYSTIC, OTHERS), (254, SCAVENGER, FIGHTS),
                                     (42, SCAVENGER, FIGHTS), (LIFE_DRAIN, ORC, FIGHTS), (1111, WARLOCK, FIGHTS), (1111, 11, OTHERS)):
            self.assertEqual(use_of(skill, class_id), use, (skill, class_id))
        sword = ("SWORD", "LIGHT", False)
        self.assertEqual((use_of(3, FIGHTER, sword), use_of(56, FIGHTER, sword)), (FIGHTS, OTHERS), "no Power Shot with a sword")

    def test_attacks_then_heals_then_passives(self):
        self.assertEqual(self.names(trainer(9000)), [(WIND, 2), (WIND, 3), (WIND, 4), (WIND, 5), (HEAL, 1), (ANTI, 1), (ARMOR, 1),
                                                     (MIGHT, 1)])
        self.assertEqual(self.names(trainer(600)), [(WIND, 2), (WIND, 3)], "the rest is kept for the next Wind Strike")
        self.assertEqual(self.names(trainer(600, level=7)), [(WIND, 2), (WIND, 3)])
        self.assertEqual(self.names(trainer(700, level=7)), [(WIND, 2), (WIND, 3), (HEAL, 1)])

    def test_the_sp_for_life_drain_wait_for_its_book(self):
        orc = {"tree": ORC_TREE, "class_id": ORC, "level": 9, "known": ()}
        self.assertEqual(self.names(trainer(600, sold=(DRAIN_BOOK,), **orc)), [])
        self.assertTrue(trainer(600, sold=(DRAIN_BOOK,), **orc).book_to_fight())
        self.assertEqual(self.names(trainer(600, bag=(DRAIN_BOOK,), **orc)), [(LIFE_DRAIN, 1)])
        self.assertEqual(self.names(trainer(600, **orc)), [(250, 1)], "not to be had: no reason to wait")
        self.assertEqual(trainer(600, **orc).books_wanted(), [DRAIN_BOOK])


class TripTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        skill_data.load_skill_data()

    def test_not_for_every_skill(self):
        known = ((WIND, 3), (HEAL, 1), (ANTI, 1), (ARMOR, 1), (MIGHT, 1))
        self.assertFalse(trainer(1200, known=known).calls(), "one of two")
        self.assertTrue(trainer(2200, known=known).calls())
        self.assertTrue(trainer(1200, known=((WIND, 4), *known[1:])).calls(), "the last one")
        self.assertFalse(trainer(9000, known=((WIND, 5), *known[1:])).calls(), "nothing to learn")
        t = trainer(2200, known=known)
        t._learned_at = time.time() - 60
        self.assertFalse(t.calls(), "it has just been there")

    def test_a_trainer_in_another_part_of_the_world(self):
        t = trainer(2200, teacher=FAR)
        self.assertIsNone(t.trainer())
        self.assertEqual(t.trainer(anywhere=True), TEACHER)
        t.traveller.fare = lambda goal: None
        self.assertIsNone(t.trainer(anywhere=True), "no adena for the way")

    def test_a_long_quest_is_left_once_the_sp_are_there(self):
        t = trainer(100)
        with mock.patch.object(skills.time, "time", return_value=5000.0) as now:
            called = t.called()
            t.session.char.sp = 5000
            self.assertFalse(called(), "it does not count its SP all the time")
            now.return_value += skills.THINK_EVERY_S
            self.assertTrue(called())
            self.assertFalse(t.called()(), "chosen over the trainer: no word of it any more")

    def test_learned_in_that_order(self):
        t = trainer(600, level=7)
        s, asked = t.session, []
        offer = [{"id": r["skill_id"], "level": r["skill_level"], "sp": r["sp"]} for r in TREE]

        def follow(link, expect):
            known = {k["id"]: k["level"] for k in s.char.skills}
            s.skill_list = {"received": time.time() + 1, "skills": [o for o in offer if known.get(o["id"], 0) + 1 == o["level"]]}

        def wait_until(done, timeout):
            skill, level = asked[-1]
            s.char.skills = [k for k in s.char.skills if k["id"] != skill] + [{"id": skill, "level": level}]
            s.char.sp -= next(o["sp"] for o in offer if (o["id"], o["level"]) == (skill, level))
            return done()

        journal = mock.MagicMock(_stack=[])
        s.__dict__.update(skill_list=None, dialog=None, system_messages=[], send=lambda p: None, idle=lambda t: None,
                          wait_until=wait_until, journal=journal, encoder=mock.Mock())
        t.traveller.visit = lambda npc: object()
        t.talker = SimpleNamespace(choose=lambda dialog, pattern: "link", follow=follow)
        with mock.patch.object(skills.packets, "build_request_acquire_skill", lambda i, n: asked.append((i, n))):
            self.assertEqual(t.learn(), [(WIND, 2), (WIND, 3)])
        self.assertEqual(s.char.sp, 120)


class OrcMysticTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        skill_data.load_skill_data()

    def test_a_toggle_is_left_on(self):
        f = Fighter.__new__(Fighter)
        f.session, f._toggled = SimpleNamespace(char=SimpleNamespace(buffs=[])), {}
        self.assertFalse(f._is_on(SOUL_CRY, 100.0))
        f._toggled[SOUL_CRY] = 100.0
        self.assertTrue(f._is_on(SOUL_CRY, 100.5), "its effect has not come yet")
        self.assertFalse(f._is_on(SOUL_CRY, 100.0 + TOGGLE_ANSWER_S), "the server refused it")
        f.session.char.buffs = [{"skill_id": SOUL_CRY}, {"skill_id": MIGHT}]
        self.assertTrue(f._is_on(SOUL_CRY, 200.0))
        self.assertFalse(f._is_on(MIGHT, 200.0), "no toggle")

    def test_a_caster_with_its_first_attack_spell(self):
        char = SimpleNamespace(class_id=ORC, skills=[{"id": SOUL_CRY, "level": 1}])
        s = SimpleNamespace(char=char, encoder=SimpleNamespace(caster_classes=frozenset((10,))),
                            executor=SimpleNamespace(cfg=SimpleNamespace(caster_classes=frozenset((10,)))))
        count_as_caster(s)
        self.assertNotIn(ORC, s.encoder.caster_classes)
        char.skills.append({"id": LIFE_DRAIN, "level": 1})
        count_as_caster(s)
        self.assertIn(ORC, s.encoder.caster_classes & s.executor.cfg.caster_classes)


if __name__ == "__main__":
    unittest.main()

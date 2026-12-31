"""A crafter's player raises a healer of its own."""

import json
import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent.character import Character
from l2_agent.config import CharacterConfig, State
from l2_agent.craft.healer_wish import HEALERS, HealerWish
from l2_agent.craft.mana import RECHARGE
from l2_agent.knowledge import Point
from l2_agent.profession import PROFESSIONS
from l2_agent.session import SessionConfig


class HealerWishTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)

    def wish(self, waited_h=5.0, economy=0.8, patience=0.6):
        State(mana_waited=waited_h * 3600).save(self.dir / "state_smith.json")
        persona = SimpleNamespace(economy=economy, conscientiousness=patience)
        return HealerWish(SessionConfig(account="smith"), persona, self.dir, random.Random(1))

    def test_who_wants_one(self):
        self.assertTrue(self.wish().due())
        self.assertFalse(self.wish(waited_h=0.5).due())
        self.assertFalse(self.wish(economy=0.4).due())
        self.assertFalse(self.wish(patience=0.2).due())
        self.assertTrue(self.wish(waited_h=2.5, economy=0.95).due())
        self.assertFalse(self.wish(waited_h=2.5, economy=0.55).due())

    def test_the_healer_is_a_mystic_of_its_own_account(self):
        wish = self.wish()
        login, cfg = wish.login(), wish.cfg(CharacterConfig(mind=True))
        self.assertEqual((login.account, login.create), ("smithh", None))
        self.assertIs(login.newcomer, wish.login().newcomer)
        look = login.newcomer.look([])
        self.assertIn(login.newcomer.choice.profession, HEALERS)
        self.assertEqual(look["class_id"], PROFESSIONS[login.newcomer.choice.profession].base)
        self.assertEqual((cfg.mind, cfg.goal_level), (False, 30))
        self.assertEqual(State.load(self.dir / "state_smithh.json").profession,
                         login.newcomer.choice.profession)

    def test_one_raised_before_keeps_its_account(self):
        self.raise_to(12)
        login = self.wish().login()
        self.assertEqual((login.account, login.password, login.newcomer), ("smithh", "smithhpw", None))

    def test_some_sessions_until_it_can_recharge(self):
        wish = self.wish()
        share = sum(wish.plays() for _ in range(2000)) / 2000
        self.assertTrue(wish.SHARE[0] < share < wish.SHARE[1])
        self.raise_to(30)
        self.assertTrue(wish.grown())
        self.assertFalse(any(wish.plays() for _ in range(50)))

    def raise_to(self, level):
        State(raised=level).save(self.dir / "state_smithh.json")

    def crafter(self, level, **status):
        (self.dir / "status").mkdir(exist_ok=True)
        (self.dir / "status" / "smith.json").write_text(json.dumps({"level": level, **status}))

    def test_it_is_raised_after_the_crafter(self):
        wish = self.wish()
        self.crafter(36)
        self.assertEqual((wish.cfg(CharacterConfig()).goal_level, wish.cfg(CharacterConfig()).goal_skill), (32, RECHARGE))
        self.raise_to(32)
        self.assertTrue(wish.grown())
        self.crafter(41)
        self.assertFalse(wish.grown())
        self.assertEqual(wish.cfg(CharacterConfig()).goal_level, 37)
        self.crafter(70)
        self.assertEqual(wish.cfg(CharacterConfig()).goal_level, 39)

    def test_where_they_meet(self):
        self.assertIsNone(self.wish().meeting())
        self.crafter(30, position=[100.0, 200, -30])
        self.assertEqual(self.wish().meeting(), Point(100, 200, -30))


class GoalTest(unittest.TestCase):
    def finished(self, level, class_id, goal, skill=0, knows=()):
        char = SimpleNamespace(level=level, class_id=class_id, skills=[{"id": i, "level": 1} for i in knows])
        me = SimpleNamespace(mind=None, cfg=CharacterConfig(goal_level=goal, goal_skill=skill),
                             session=SimpleNamespace(char=char),
                             career=SimpleNamespace(profession=SimpleNamespace(class_id=29)))
        me._knows_goal = lambda: Character._knows_goal(me)
        return Character._finished(me)

    def test_the_healer_goes_on_after_its_class(self):
        self.assertTrue(self.finished(20, 29, 0))
        self.assertFalse(self.finished(20, 29, 30))
        self.assertFalse(self.finished(30, 25, 30))
        self.assertTrue(self.finished(30, 29, 30))
        self.assertFalse(self.finished(31, 29, 30, RECHARGE))
        self.assertTrue(self.finished(31, 29, 30, RECHARGE, (RECHARGE,)))


if __name__ == "__main__":
    unittest.main()

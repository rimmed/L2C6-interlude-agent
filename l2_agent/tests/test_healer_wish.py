"""A crafter's player raises a healer of its own."""

import json
import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent.character import Character
from l2_agent.config import CharacterConfig, State
from l2_agent.craft.healer_wish import HEALERS, SHARE, HealerWish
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
        self.assertEqual((login.account, login.password), ("smithh", "smithhpw"))
        self.assertIn(login.create["class_id"], HEALERS)
        self.assertEqual(login.create, wish.login().create)
        self.assertEqual((cfg.mind, cfg.goal_level), (False, 30))
        self.assertEqual(State.load(self.dir / "state_smithh.json").profession, HEALERS[login.create["class_id"]])

    def test_some_sessions_until_it_can_recharge(self):
        wish = self.wish()
        share = sum(wish.plays_healer() for _ in range(2000)) / 2000
        self.assertTrue(SHARE[0] < share < SHARE[1])
        (self.dir / "status").mkdir()
        (self.dir / "status" / "smithh.json").write_text(json.dumps({"level": 30}))
        self.assertTrue(wish.grown())
        self.assertFalse(any(wish.plays_healer() for _ in range(50)))


class GoalTest(unittest.TestCase):
    def finished(self, level, class_id, goal):
        me = SimpleNamespace(mind=None, cfg=CharacterConfig(goal_level=goal),
                             session=SimpleNamespace(char=SimpleNamespace(level=level, class_id=class_id)),
                             career=SimpleNamespace(profession=SimpleNamespace(class_id=29)))
        return Character._finished(me)

    def test_the_healer_goes_on_after_its_class(self):
        self.assertTrue(self.finished(20, 29, 0))
        self.assertFalse(self.finished(20, 29, 30))
        self.assertFalse(self.finished(30, 25, 30))
        self.assertTrue(self.finished(30, 29, 30))


if __name__ == "__main__":
    unittest.main()

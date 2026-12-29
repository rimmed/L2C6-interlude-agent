"""Toggles that cost MP are off while the character rests and on again for the fight (2026-12-29, orc mystics with Soul Cry)."""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from l2_actor.executor import DRAIN_TRIES, ActionExecutor, ExecutorConfig, drains_mana
from l2_client import packets
from l2_client.tools.data import skill_data

SOUL_CRY, ACCURACY, RELAX, MIGHT = 1001, 256, 226, 1068
SIT, USE = packets.build_request_action_use(0), packets.build_use_skill(SOUL_CRY)


class DrainsTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        skill_data.load_skill_data()

    def setUp(self):
        self.target, self.used = False, []
        self.char = SimpleNamespace(cur_hp=500, max_hp=500, cur_mp=20, max_mp=200, class_id=49, buffs=[],
                                    radar=SimpleNamespace(entries={}))
        self.world = SimpleNamespace(char=self.char, sitting=False, target_alive=lambda: self.target, cast_until=0.0,
                                     pending_loot=[])
        self.executor = self.make(rest_heal=False)
        self.buff(SOUL_CRY, MIGHT)

    def make(self, **cfg) -> ActionExecutor:
        self.sent = []
        encoder = SimpleNamespace(note_skill_used=lambda skill, now: self.used.append(skill))
        return ActionExecutor(self.sent.append, self.world, encoder, ExecutorConfig(**cfg))

    def buff(self, *skills: int) -> None:
        self.char.buffs = [{"skill_id": s, "skill_level": 1, "duration": -1} for s in skills]

    def test_by_the_skill_data(self):
        self.assertEqual([s for s in (SOUL_CRY, ACCURACY, RELAX, MIGHT, 999999) if drains_mana(s)], [SOUL_CRY, ACCURACY])

    def test_off_before_the_rest_and_on_for_the_fight(self):
        rest = self.executor.rest
        self.assertTrue(rest(1000.0))
        self.assertEqual(self.sent, [USE], "off first: the server does not do it for who sits")
        self.assertTrue(rest(1000.5))
        self.assertEqual(self.sent, [USE], "the answer is on its way")
        self.buff(MIGHT)
        self.assertTrue(rest(1000.7))
        self.assertEqual(self.sent, [USE, SIT])
        self.world.sitting = True
        self.char.cur_mp = 199
        rest(1100.0)
        self.assertEqual(self.sent, [USE, SIT, SIT])
        self.world.sitting = False
        self.assertFalse(rest(1103.0))
        self.assertEqual(len(self.sent), 3, "not without a fight")
        self.target = True
        self.assertTrue(rest(1110.0), "no decision of the model in between: it would switch it off again")
        self.assertEqual((self.sent[3:], self.used), ([USE], [SOUL_CRY]))
        self.assertFalse(rest(1111.0))
        self.assertEqual(len(self.sent), 4, "once")

    def test_the_model_has_switched_it_on_itself(self):
        self.executor.rest(1000.0)
        self.char.cur_mp, self.target = 199, True
        self.assertFalse(self.executor.rest(1100.0))
        self.assertEqual(self.sent, [USE])

    def test_attacked_in_the_rest_without_mana(self):
        self.executor.rest(1000.0)
        self.buff()
        self.target = True
        self.assertFalse(self.executor.rest(1010.0))
        self.assertEqual(self.sent, [USE], "it takes MP: not now")

    def test_one_that_stays_on(self):
        for n in range(20):
            self.executor.rest(1000.0 + n)
            if SIT in self.sent:
                break
        self.assertEqual(self.sent, [USE] * DRAIN_TRIES + [SIT])
        self.world.sitting = True
        self.assertTrue(self.executor.rest(1100.0))
        self.assertEqual(self.sent[-1], SIT)
        self.assertEqual(len(self.sent), DRAIN_TRIES + 1, "it does not get up for it again and again")

    def test_seated_with_it(self):
        """Something else sat it down: up, off, down again, whatever its MP is by now."""
        self.world.sitting, self.char.cur_mp = True, 150
        self.executor.rest(1000.0)
        self.assertEqual(self.sent, [SIT])
        self.world.sitting = False
        for n in (3.0, 3.5):
            self.assertTrue(self.executor.rest(1000.0 + n))
        self.buff()
        self.assertTrue(self.executor.rest(1004.0))
        self.assertEqual(self.sent, [SIT, USE, SIT])

    def test_not_where_heal_restores_the_mana(self):
        self.executor = self.make(rest_heal=True)
        self.executor.rest(1000.0)
        self.assertEqual(self.sent, [SIT], "the training goes on as before")


if __name__ == "__main__":
    unittest.main()

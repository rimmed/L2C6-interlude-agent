"""
The healer by rules against the fake session of the party tests: heals, raises, buffs, sits, follows.

Run from ``l2_agent/``: ``python -m unittest tests.test_healer``.
"""

import time
import unittest
from types import SimpleNamespace

from l2_agent.mind import healer as h
from l2_agent.mind.healer import HealerPlay
from l2_agent.mind.tuning import DEFAULTS
from l2_client import packets
from tests.test_party_play import HEALER as LEADER
from tests.test_party_play import ME, FakeFighter, FakeGeo, FakeSession

SKILLS = [{"id": k} for k in (h.HEAL, h.BATTLE_HEAL, h.GROUP_HEAL, h.RESURRECTION, h.MIGHT, h.SHIELD, h.WIND_WALK)]
ALL_BUFFS = [{"skill_id": b} for b in h.BUFFS]


def make():
    s = FakeSession()
    s.char.skills = SKILLS
    s.char.buffs = list(ALL_BUFFS)
    s.party.members[LEADER].update(name="Bramwell", class_id=6, effects=list(ALL_BUFFS))
    s.item_count = lambda item: 1000 if item == 3948 else 0
    walks = []
    nav = SimpleNamespace(geomap=FakeGeo(), move_to=lambda *a, **k: walks.append(a[0]) or True)
    play = HealerPlay(s, FakeFighter(s), nav, way="follow", leader="Bramwell", role="healer", tuning=dict(DEFAULTS))
    return s, play, walks


def cast(skill):
    return packets.build_use_skill(skill)


class HealerTest(unittest.TestCase):
    def test_shots_on_once(self):
        s, play, _ = make()
        play.tick(time.time())
        play.tick(time.time() + 5)
        self.assertEqual(s.sent.count(packets.build_auto_soulshot(3948, True)), 1)

    def test_heals_the_hurt_member_battle_heal_when_low(self):
        s, play, _ = make()
        s.party.members[LEADER]["cur_hp"] = 250  # 50 %
        play.tick(time.time())
        self.assertIn(cast(h.HEAL), s.sent)
        self.assertEqual(s.world.target_id, LEADER)
        s, play, _ = make()
        s.party.members[LEADER]["cur_hp"] = 150  # 30 %
        play.tick(time.time())
        self.assertIn(cast(h.BATTLE_HEAL), s.sent)

    def test_group_heal_when_two_are_hurt(self):
        s, play, _ = make()
        s.party.members[LEADER]["cur_hp"] = 300  # 60 %
        s.char.cur_hp = 650  # 65 %
        play.tick(time.time())
        self.assertIn(cast(h.GROUP_HEAL), s.sent)

    def test_raises_the_dead_first(self):
        s, play, _ = make()
        s.party.members[LEADER]["cur_hp"] = 0
        s.char.cur_hp = 300
        play.tick(time.time())
        self.assertIn(cast(h.RESURRECTION), s.sent)

    def test_walks_closer_to_heal_far_member(self):
        s, play, walks = make()
        s.party.members[LEADER].update(cur_hp=200, pos=(1500, 0, -5000))
        s.players[LEADER] = (1500, 0)
        play.tick(time.time())
        self.assertNotIn(cast(h.HEAL), s.sent)
        self.assertTrue(walks)

    def test_buffs_missing_only_when_nobody_is_hurt(self):
        s, play, _ = make()
        s.party.members[LEADER]["effects"] = [{"skill_id": h.MIGHT}]
        now = time.time()
        play.tick(now)
        self.assertIn(cast(h.SHIELD), s.sent)
        play.tick(now + 2)
        self.assertIn(cast(h.WIND_WALK), s.sent)
        play.tick(now + 4)  # given: not again for a while
        self.assertEqual(s.sent.count(cast(h.SHIELD)), 1)

    def test_sits_for_mp_and_stands_when_needed(self):
        s, play, _ = make()
        s.char.cur_mp = 40  # 20 %
        now = time.time()
        play.tick(now)
        self.assertIn(packets.build_request_action_use(0), s.sent)
        s.world.sitting = True
        s.sent.clear()
        s.party.members[LEADER]["cur_hp"] = 200
        play.tick(now + 2)
        self.assertEqual(s.sent, [packets.build_request_action_use(0)], "stands up first")

    def test_follows_the_leader(self):
        s, play, walks = make()
        s.party.members[LEADER]["pos"] = (900, 0, -5000)
        s.players[LEADER] = (900, 0)
        play.tick(time.time())
        self.assertEqual(walks[-1].x, 900)
        self.assertEqual(ME, s.char.object_id)


if __name__ == "__main__":
    unittest.main()

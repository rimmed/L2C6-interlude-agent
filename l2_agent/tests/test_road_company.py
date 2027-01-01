"""
On the way past monsters: a healer does not stop for what it cannot beat, and who walks in company turns to the monster
that hits a mate.

Run from ``l2_agent/``: ``python -m unittest tests.test_road_company``.
"""

import struct
import unittest
from types import SimpleNamespace

from l2_actor.executor import HEALING_POTION_IDS
from l2_agent.combat import HELP_FOR_S, HELP_RANGE, SIP_S, SUPPORT_BEATS, Fighter
from l2_agent.travel import SHAKEN_OFF_S, Traveller
from l2_client import packets
from l2_client.packets import GameServerPacket as G

CLERIC, GLADIATOR, WOLF, MATE, STRANGER = 15, 2, 9, 7, 8


def blow(attacker, target):
    return bytes([G.ATTACK]) + struct.pack("<iiiB", attacker, target, 10, 0) + bytes(12) + struct.pack("<H", 0) + bytes(12)


class RoadCompanyTest(unittest.TestCase):
    def setUp(self):
        self.wolf = {"object_id": WOLF, "npc_id": 20120, "name": "Wolf", "level": 35, "x": 500, "y": 0, "z": 0}
        self.attackers, self.sent = [], []
        char = SimpleNamespace(class_id=GLADIATOR, level=35, skills=[], pet=None, cur_hp=1000, max_hp=1000, items=[],
                               radar=SimpleNamespace(entries={WOLF: self.wolf}))
        self.s = SimpleNamespace(char=char, party=SimpleNamespace(members={MATE: {}}), world=SimpleNamespace(char=char, dead=False),
                                 distance=lambda x, y: (x * x + y * y) ** 0.5, send=self.sent.append, position=(0, 0, 0))
        f = self.f = Fighter.__new__(Fighter)
        f.session, f.cfg, f._on_mates, f._sipped_at = self.s, SimpleNamespace(potion_hp=0.7), {}, 0.0
        f.attackers, f.threat_ahead = lambda now=None: self.attackers, lambda: False
        t = self.t = Traveller.__new__(Traveller)
        t.session, t.fighter, t._run_until, t._fled_at, t._fights = self.s, f, 0.0, 0.0, []

    def test_a_healer_runs_on(self):
        self.attackers = [self.wolf]
        self.assertTrue(self.t._disturbed(), "a fighter stops and hits back")
        self.s.char.class_id = CLERIC
        self.assertFalse(self.t._disturbed())
        self.assertGreater(self.t._fled_at, 0.0)
        self.wolf["level"] = 35 - SUPPORT_BEATS
        self.assertTrue(self.t._disturbed(), "that one it beats")
        self.wolf["level"], self.s.char.level = 25, 25
        self.assertTrue(self.t._disturbed(), "at that level it hunts alone")

    def test_it_drinks_on_the_run_and_sits_down_when_the_monster_is_gone(self):
        self.s.char.class_id, self.attackers, self.s.char.cur_hp = CLERIC, [self.wolf], 400
        self.s.char.items = [{"item_id": HEALING_POTION_IDS[0], "object_id": 77, "count": 3}]
        self.assertFalse(self.t._disturbed() or self.t._disturbed())
        self.assertEqual(self.sent, [packets.build_use_item(77)], "one, not one each step")
        self.assertTrue(self.f.sip(self.f._sipped_at + SIP_S + 1))
        self.attackers = []
        self.assertFalse(self.t._disturbed(), "it may be a step behind")
        self.t._fled_at -= SHAKEN_OFF_S
        self.assertTrue(self.t._disturbed())
        self.s.char.cur_hp = 900
        self.assertFalse(self.t._disturbed())
        self.assertEqual(self.t._fled_at, 0.0)

    def test_a_mate_is_helped(self):
        self.f._note_mates(blow(WOLF, STRANGER), 100.0)
        self.assertIsNone(self.f.mate_attacked(100.0), "no mate")
        self.f._note_mates(blow(WOLF, MATE), 100.0)
        self.assertIs(self.f.mate_attacked(101.0), self.wolf)
        self.assertIsNone(self.f.mate_attacked(101.0 + HELP_FOR_S))

    def test_not_every_one_helps(self):
        for what, off in (("hurt", lambda: setattr(self.s.char, "cur_hp", 300)), ("a healer", lambda: setattr(self.s.char, "class_id", CLERIC)),
                          ("far", lambda: self.wolf.update(x=HELP_RANGE + 1)), ("too strong", lambda: self.wolf.update(level=50))):
            self.setUp()
            self.f._note_mates(blow(WOLF, MATE), 100.0)
            off()
            self.assertIsNone(self.f.mate_attacked(101.0), what)

    def test_it_runs_off_before_it_reads_a_scroll(self):
        """2027-01-01, live: an oracle of 34 about to read one fought the Breka Orc Overlord that hit it, and died of it."""
        goals, self.attackers = [], [self.wolf]

        def move_to(goal, **_kw):
            goals.append(goal.x)
            self.s.position = (goal.x, 0, 0)
            self.attackers = [] if len(goals) == 2 else self.attackers
            return True

        self.s.distance = lambda x, y: abs(self.s.position[0] - x)
        self.f.nav = SimpleNamespace(move_to=move_to, stand_up=lambda: None)
        self.assertTrue(self.f.shake_off())
        self.assertEqual(goals, [-1500, -3000], "away from it")
        self.f.defend, self.f.shake_off = lambda timeout: goals.append("fights"), lambda: goals.append("runs")
        self.attackers = [self.wolf]
        self.t._clear_to_read()
        self.s.char.class_id = CLERIC
        self.t._clear_to_read()
        self.assertEqual(goals[2:], ["fights", "runs"])

    def test_the_walk_stops_for_it(self):
        self.f.mate_attacked = lambda now=None: self.wolf
        self.assertTrue(self.t._disturbed())


if __name__ == "__main__":
    unittest.main()

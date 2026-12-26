"""
The healing potion under blows: drunk without asking the model, also in the middle of a cast, and not for a trifle.

Run from ``l2_agent/``: ``python -m unittest tests.test_drink_under_blows``.
"""

import struct
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from l2_actor.executor import HEALING_POTION_IDS, HEALING_POTION_SKILLS, ActionExecutor
from l2_actor.world import WorldState
from l2_agent.mind.tuning import DEFAULTS
from l2_agent.session import Session
from l2_client import packets
from l2_client.policy import HEALING_POTION_REUSE_S

STATS = Path(__file__).parents[2] / "L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data/stats"
GREATER, NORMAL, LESSER = HEALING_POTION_IDS
#: HP a second of the three
HEALS = dict(zip(HEALING_POTION_SKILLS, (50.0, 24.0, 8.0)))
#: Felwyn, 2026-12-26 14:41:55-14:42:09: (seconds, damage), three Formors on it, 1289 of 1398 HP at first
FORMORS = [(0.76, 100), (2.06, 92), (2.56, 77), (3.45, 70), (3.85, 94), (4.35, 94), (5.25, 62), (6.15, 73), (7.05, 77),
           (7.95, 88), (8.85, 68), (9.75, 82), (10.76, 88), (11.55, 89), (12.55, 74), (13.34, 94), (14.35, 99)]


def use(item):
    return packets.build_use_item(5000 + item)


class Game:
    """A character hit now and then, and a server that lets a potion work for 15 s and be drunk again after 10 s."""

    def __init__(self, *items, hp=1289.0, max_hp=1398.0, answers=True):
        self.sent, self.drunk, self.answers = [], [], answers
        self.world = WorldState(Mock(), self.sent.append)
        char = self.world.char
        char.items = [{"item_id": i, "object_id": 5000 + i, "count": 95} for i in items]
        char.cur_hp, char.max_hp = hp, max_hp
        self.ex = ActionExecutor(self.sent.append, self.world, Mock())
        self.ready = {}

    def run(self, blows, until, start=100.0, step=0.05, heal=0.0):
        """The time from ``start`` on; ``heal``: what a healer gives a second."""
        char, blows, t = self.world.char, list(blows), 0.0
        while t < until and char.cur_hp > 0:
            now = start + t
            skill, end = self.world.healing
            char.cur_hp = min(char.cur_hp + step * (heal + (HEALS[skill] if end > now else 0.0)), char.max_hp)
            while blows and blows[0][0] <= t:
                char.cur_hp -= blows.pop(0)[1]
                self.world.hurt_at = now
            n = len(self.sent)
            self.ex.drink_under_blows(now)
            for packet in self.sent[n:]:
                item = next(i for i in HEALING_POTION_IDS if use(i) == packet)
                if self.answers and now >= self.ready.get(item, 0.0):
                    self.ready[item] = now + HEALING_POTION_REUSE_S
                    self.drunk.append((round(t, 1), item, round(char.cur_hp)))
                    self.world.handle(struct.pack("<Biii", 0xF4, HEALING_POTION_SKILLS[HEALING_POTION_IDS.index(item)], 1, 15), now)
            t += step
        return char.cur_hp


def blows(every, damage, until):
    return [(k * every, damage) for k in range(1, int(until / every))]


class FelwynTest(unittest.TestCase):
    """The death of 14:42:09."""

    def test_without_the_rule_it_dies(self):
        game = Game(GREATER)
        game.ex.cfg.drink_hp = 0.0
        self.assertLessEqual(game.run(FORMORS, 15.0), 0)
        self.assertEqual(game.sent, [])

    def test_it_drinks_early_and_in_the_middle_of_a_cast(self):
        game = Game(GREATER)
        game.world.cast_until = 1e9  # it cast all the time, as Felwyn did
        hp = game.run(FORMORS, 15.0)
        self.assertGreater(hp, 300)
        at, item, had = game.drunk[0]
        self.assertEqual(item, GREATER)
        self.assertLess(at, 5.5)  # the death was at 14.4
        self.assertGreater(had, 600)
        self.assertEqual(len(game.sent), 1)  # one works for 15 s: the second is not drunk on top of it

    def test_the_next_one_comes_when_the_first_is_over(self):
        game = Game(GREATER)
        game.run(blows(1.0, 90, 40.0), 40.0)
        first, second = game.drunk[:2]
        self.assertAlmostEqual(second[0] - first[0], 15.0, delta=0.3)


class WhenTest(unittest.TestCase):
    def test_below_the_share(self):
        game = Game(GREATER, hp=760.0)
        game.run(blows(2.0, 60, 9.0), 9.0)  # 30 HP a second: far from dead, and half gone
        self.assertEqual(len(game.drunk), 1)
        self.assertLess(game.drunk[0][2], 0.5 * 1398)

    def test_not_for_a_trifle(self):
        game = Game(GREATER, hp=690.0)
        game.run(blows(2.0, 10, 30.0), 30.0)  # it would last more than two minutes
        self.assertEqual(game.sent, [])

    def test_not_above_the_share_when_it_is_in_no_danger(self):
        game = Game(GREATER, hp=1398.0)
        game.run(blows(2.0, 60, 15.0), 15.0)
        self.assertEqual(game.sent, [])

    def test_not_while_a_healer_keeps_up(self):
        game = Game(GREATER, hp=600.0)
        game.world.char.cur_hp = 600.0
        game.run(blows(1.0, 50, 20.0), 20.0, heal=70.0)
        self.assertEqual(game.sent, [])

    def test_not_when_nobody_hits(self):
        game = Game(GREATER, hp=600.0)
        for k in range(20):  # a warlock turns its HP to MP
            game.world.char.cur_hp -= 20
            game.ex.drink_under_blows(100.0 + k)
        self.assertEqual(game.sent, [])

    def test_the_strongest_and_a_weaker_one_gives_way(self):
        game = Game(LESSER, NORMAL, GREATER, hp=500.0)
        game.world.healing = (HEALING_POTION_SKILLS[2], 1e9)
        game.run([(0.5, 80)], 1.0)
        self.assertEqual(game.sent, [use(GREATER)])
        game = Game(LESSER, hp=500.0)
        game.world.healing = (HEALING_POTION_SKILLS[1], 1e9)
        game.run([(0.5, 80)], 1.0)
        self.assertEqual(game.sent, [])

    def test_asks_again_when_the_server_did_not_let_it_drink(self):
        game = Game(GREATER, hp=600.0, answers=False)  # stunned
        game.run(blows(1.0, 40, 6.0), 6.0)
        self.assertIn(len(game.sent), (2, 3))

    def test_nothing_in_the_bag_and_the_dead(self):
        self.assertLessEqual(Game().run(FORMORS, 15.0), 0)
        game = Game(GREATER, hp=600.0)
        game.world.dead = True
        game.run([(0.5, 80)], 1.0)
        self.assertEqual(game.sent, [])


class WiringTest(unittest.TestCase):
    def test_every_pump_of_every_agent_asks(self):
        s = Session.__new__(Session)
        s.conn, s.tracker, s.executor = SimpleNamespace(poll=lambda timeout: []), Mock(), Mock()
        s.raise_due, s.tickers = 0.0, []
        s.pump(0.0)
        s.executor.drink_under_blows.assert_called_once()

    def test_the_share_is_a_tuning(self):
        self.assertEqual(DEFAULTS["drink_hp"], 0.5)

    def test_the_end_of_the_effect(self):
        game = Game(GREATER)
        game.world.handle(struct.pack("<Biii", 0xF4, 2037, 1, 15), 100.0)
        self.assertEqual(game.world.healing, (2037, 115.0))
        game.world.handle(struct.pack("<Biii", 0xF4, 0, 0, 0), 105.0)
        self.assertEqual(game.world.healing, (0, 105.0))


@unittest.skipUnless(STATS.is_dir(), "no datapack in this checkout")
class DatapackTest(unittest.TestCase):
    def test_the_potions_are_the_datapack(self):
        skills, items = {}, {}
        for path in STATS.glob("skills/02000-*.xml"):
            for skill in ET.parse(path).getroot().findall("skill"):
                if int(skill.get("id")) in HEALING_POTION_SKILLS:
                    skills[int(skill.get("id"))] = (skill.findtext("abnormalTime").strip(), float(skill.find(".//power").text))
                    self.assertEqual(float(skill.findtext("reuseDelay")) / 1000, HEALING_POTION_REUSE_S)
        for path in STATS.glob("items/**/*.xml"):
            for item in ET.parse(path).getroot().findall("item"):
                if int(item.get("id")) in HEALING_POTION_IDS:
                    items[int(item.get("id"))] = int(next(item.iter("skill")).get("id"))
        self.assertEqual(items, dict(zip(HEALING_POTION_IDS, HEALING_POTION_SKILLS)))
        self.assertEqual(skills, {k: ("15", v) for k, v in HEALS.items()})


if __name__ == "__main__":
    unittest.main()

"""
Buff potions: which one is worth drinking, and when a character of a party drinks it.

Run from ``l2_agent/``: ``python -m unittest tests.test_buff_potions``.
"""

import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

from l2_actor.executor import BUFF_POTIONS, BUFF_STRENGTH, POTION_RETRY_S, POTION_SKILL_LEVEL, ActionExecutor
from l2_client import packets
from l2_client.tools.data import skill_data
from tests.test_healer import make as healer
from tests.test_party_play import make

STATS = Path(__file__).parents[2] / "L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data/stats"
HASTE, GREATER_HASTE, ALACRITY, MAGIC, GREATER_MAGIC = 734, 1374, 735, 6035, 6036
WIND_WALK, ACUMEN, HOLIDAY = 1204, 1085, 4262
MOB = 900


def setUpModule():
    if not skill_data.get_abnormal_type(WIND_WALK):
        skill_data.load_skill_data()


def bag(*items):
    return [{"item_id": i, "object_id": 5000 + i, "count": 3} for i in items]


def use(item):
    return packets.build_use_item(5000 + item)


def executor(items=(), buffs=()):
    """The executor with this bag and these (skill, level) effects, and what it has sent."""
    ex, sent = ActionExecutor.__new__(ActionExecutor), []
    char = SimpleNamespace(items=bag(*items), buffs=[{"skill_id": k, "skill_level": v} for k, v in buffs])
    ex.world, ex._send, ex._potion_tried = SimpleNamespace(char=char), sent.append, {}
    return ex, sent


class WhichTest(unittest.TestCase):
    def drinks(self, items, buffs=()):
        ex, sent = executor(items, buffs)
        ex.drink_buff_potions(100.0)
        return sent

    def test_the_greater_one_first(self):
        self.assertEqual(self.drinks([HASTE, GREATER_HASTE]), [use(GREATER_HASTE)])

    def test_a_weaker_buff_gives_way_to_a_stronger_potion(self):
        self.assertEqual(self.drinks([HASTE, GREATER_HASTE], [(WIND_WALK, 1)]), [use(GREATER_HASTE)])
        self.assertEqual(self.drinks([MAGIC, GREATER_MAGIC], [(ACUMEN, 2)]), [use(GREATER_MAGIC)])
        self.assertEqual(self.drinks([HASTE], [(2011, 1)]), [])

    def test_an_equal_or_stronger_buff_keeps_the_potion_in_the_bag(self):
        self.assertEqual(self.drinks([HASTE, GREATER_HASTE], [(WIND_WALK, 2)]), [])
        self.assertEqual(self.drinks([HASTE], [(WIND_WALK, 1)]), [])
        self.assertEqual(self.drinks([MAGIC], [(ACUMEN, 2)]), [])
        self.assertEqual(self.drinks([GREATER_MAGIC], [(ACUMEN, 3)]), [])

    def test_a_buff_of_unknown_strength_is_stronger(self):
        self.assertNotIn(HOLIDAY, BUFF_STRENGTH)
        self.assertEqual(self.drinks([GREATER_HASTE], [(HOLIDAY, 1)]), [])

    def test_an_enchanted_buff_counts_as_its_last_level(self):
        self.assertEqual(self.drinks([GREATER_HASTE], [(WIND_WALK, 101)]), [])

    def test_one_of_each_kind_and_none_twice_at_once(self):
        ex, sent = executor([GREATER_HASTE, ALACRITY, GREATER_MAGIC])
        for _ in range(6):
            ex.drink_buff_potions(100.0)
        self.assertEqual(sent, [use(GREATER_HASTE), use(ALACRITY), use(GREATER_MAGIC)])
        self.assertIsNone(ex.buff_potion(100.0 + POTION_RETRY_S / 2))
        self.assertIsNotNone(ex.buff_potion(101.0 + POTION_RETRY_S))


@unittest.skipUnless(STATS.is_dir(), "no datapack in this checkout")
class DatapackTest(unittest.TestCase):
    def test_the_strengths_are_the_datapack(self):
        kinds = {skill_data.get_abnormal_type(k) for k in BUFF_POTIONS.values()}
        found = {}
        for path in STATS.glob("skills/**/*.xml"):
            for skill in ET.parse(path).getroot().findall("skill"):
                if int(skill.get("id")) not in BUFF_STRENGTH:
                    continue
                tables = {t.get("name"): t.text.split() for t in skill.findall("table")}
                strength = skill.findtext("abnormalLevel").strip()
                n = int(skill.get("levels"))
                found[int(skill.get("id"))] = tuple(map(int, tables[strength][:n] if strength in tables else [strength] * n))
                self.assertIn(skill.findtext("abnormalType").strip(), kinds)
        self.assertEqual(found, BUFF_STRENGTH)

    def test_the_potions_are_the_datapack(self):
        found = {}
        for path in STATS.glob("items/**/*.xml"):
            for item in ET.parse(path).getroot().findall("item"):
                if int(item.get("id")) in BUFF_POTIONS:
                    skill = next(item.iter("skill"))
                    found[int(item.get("id"))] = (int(skill.get("id")), int(skill.get("level")))
        self.assertEqual(found, {i: (k, POTION_SKILL_LEVEL.get(i, 1)) for i, k in BUFF_POTIONS.items()})


class WhenTest(unittest.TestCase):
    """The play decides on the moment."""

    def give(self, s, *items):
        ex, _ = executor(items)
        s.char.items, s.char.buffs = ex.world.char.items, []
        ex.world, ex._send, ex.cfg = s.world, s.send, s.executor.cfg
        s.world.char = s.char
        s.executor = ex

    def test_the_one_who_leads_drinks_when_it_goes_for_a_monster(self):
        s, play = make(way="lead")
        self.give(s, GREATER_HASTE)
        play.tick(time.time())
        self.assertNotIn(use(GREATER_HASTE), s.sent)  # nothing to fight: the potion stays
        s.mob(MOB, 500, 0)
        play.tick(time.time())
        self.assertEqual(play.pull, MOB)
        self.assertIn(use(GREATER_HASTE), s.sent)

    def test_the_healer_drinks_before_the_pull_and_not_without_monsters(self):
        s, play, _ = healer()
        self.give(s, GREATER_MAGIC)
        play.tick(time.time())
        self.assertNotIn(use(GREATER_MAGIC), s.sent)
        s.mob(MOB, 500, 0)
        play.tick(time.time())
        self.assertIn(use(GREATER_MAGIC), s.sent)

    def test_not_while_it_sits_nor_against_the_setting(self):
        for change in (lambda s, p: setattr(s.world, "sitting", True), lambda s, p: setattr(p.fighter.cfg, "buff_potions", False)):
            s, play, _ = healer()
            self.give(s, GREATER_MAGIC)
            s.mob(MOB, 500, 0)
            change(s, play)
            play._drink(time.time())
            self.assertNotIn(use(GREATER_MAGIC), s.sent)


if __name__ == "__main__":
    unittest.main()

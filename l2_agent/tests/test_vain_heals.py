"""
No heals for who is whole: the mask of the combat model's skills (``Fighter._observe``).

Run from ``l2_agent/``: ``python -m unittest tests.test_vain_heals``.
"""

import unittest
from dataclasses import dataclass
from types import SimpleNamespace

from l2_agent.combat import CombatConfig, Fighter
from l2_client.tools.data import skill_data

BLAZE, SERVITOR_HEAL, SERVITOR_RECHARGE, SERVITOR_CURE = 1220, 1127, 1126, 1300
HEAL, BATTLE_HEAL, SELF_HEAL, GROUP_HEAL, CURE_POISON, BODY_TO_MIND = 1011, 1015, 1216, 1027, 1012, 1157
PANEL = (BLAZE, SERVITOR_HEAL, SERVITOR_RECHARGE, SERVITOR_CURE, HEAL, BATTLE_HEAL, SELF_HEAL, GROUP_HEAL, CURE_POISON,
         BODY_TO_MIND)
ME, PET, MATE, MOB = 1, 2, 3, 7


@dataclass(frozen=True)
class Seen:
    valid: dict
    usable_slots: tuple
    panel: tuple = PANEL


def bar(hp=1.0, mp=1.0, **more):
    return {"cur_hp": 1000 * hp, "max_hp": 1000, "cur_mp": 1000 * mp, "max_mp": 1000, **more}


class VainHealTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        skill_data.load_skill_data()

    def offered(self, me=None, pet=None, mate=None, target=MOB, panel=PANEL, resisted=()):
        f = Fighter.__new__(Fighter)
        f.cfg, f._moved_at, f.attackers = CombatConfig(), 0.0, lambda now: []
        char = SimpleNamespace(object_id=ME, items=[], pet=pet and {**pet, "object_id": PET}, **(me or bar()))
        world = SimpleNamespace(char=char, target_id=target, xy=(0, 0), pending_loot=[], target_alive=lambda: True)
        valid = {"moved": True, "used_skill": True, "attacked": True, "selected_target": True, "picked_up": False, "used_item": False}
        f.session = SimpleNamespace(
            char=char, world=world, party=SimpleNamespace(members={MATE: mate} if mate else {}),
            encoder=SimpleNamespace(observe=lambda *a, **k: Seen(valid, tuple(range(len(panel))), panel)))
        f.resists = SimpleNamespace(kind=lambda _oid: 0, vain=lambda skill, _npc: skill in resisted)
        obs = f._observe(100.0)
        self.assertEqual(obs.valid["used_skill"], bool(obs.usable_slots))
        return {panel[i] for i in obs.usable_slots}

    def test_a_spell_the_monster_resists(self):
        self.assertNotIn(PANEL[0], self.offered(resisted=(PANEL[0],)))

    def test_everybody_whole(self):
        self.assertEqual(self.offered(pet=bar()), {BLAZE, SERVITOR_CURE})

    def test_the_servitor(self):
        self.assertIn(SERVITOR_HEAL, self.offered(pet=bar(hp=0.7)))
        self.assertNotIn(SERVITOR_HEAL, self.offered(pet=bar(hp=0.8)))
        self.assertNotIn(SERVITOR_HEAL, self.offered(me=bar(hp=0.2), pet=bar()), "it does not heal its owner")
        self.assertIn(SERVITOR_RECHARGE, self.offered(pet=bar(mp=0.5)))
        self.assertIn(SERVITOR_HEAL, self.offered(pet={"cur_hp": 5}), "its HP are not known yet")

    def test_the_character(self):
        out = self.offered(me=bar(hp=0.5, mp=0.5))
        self.assertLessEqual({SELF_HEAL, GROUP_HEAL, BODY_TO_MIND}, out)
        self.assertFalse({HEAL, BATTLE_HEAL, CURE_POISON} & out, "the server refuses them on a monster")
        self.assertLessEqual({HEAL, BATTLE_HEAL, CURE_POISON}, self.offered(me=bar(hp=0.5), target=ME))

    def test_the_party(self):
        out = self.offered(mate=bar(hp=0.4))
        self.assertIn(GROUP_HEAL, out)
        self.assertNotIn(SELF_HEAL, out)
        self.assertIn(HEAL, self.offered(mate=bar(hp=0.4), target=MATE))
        self.assertNotIn(HEAL, self.offered(me=bar(hp=0.4), mate=bar(), target=MATE))

    def test_no_skill_left(self):
        self.assertEqual(self.offered(pet=bar(), panel=(SERVITOR_HEAL,)), set())


if __name__ == "__main__":
    unittest.main()

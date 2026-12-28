"""
A skill that needs a dead target is not offered to the combat model: the agent holds only living ones.

Run from ``l2_agent/``: ``python -m unittest tests.test_corpse_skills``.
"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from l2_client.policy import CombatPolicy
from l2_client.tools.data import skill_data, summon_data
from l2_client.tools.data.summon_data import PetSkill

MOB = 7
#: the orders of Soulless (npc 14577): action 36 and 39
TOXIC_SMOKE, PARASITE_BURST = PetSkill(36, 4259, 5, False), PetSkill(39, 4138, 5, False)


def look(*orders, target=MOB):
    """What the model is offered with a servitor that knows ``orders``, everything but the target's kind in order."""
    p = CombatPolicy.__new__(CombatPolicy)
    p._equipment, p._bound_level, p._session_engaged = None, 48, True
    p.excluded_skills = p.caster_classes = frozenset()
    p._own_slots, p._pet_cooldown_until, p.server_speed, p._potion_used_at = {}, {}, 1.0, 0.0
    p._pet_slots = {i: (order, skill_data.get_skill_info(order.skill_id, order.level)) for i, order in enumerate(orders)}
    p.panel = [order.skill_id for order in orders]
    p.reset_session = p._bind_pet = p._window = Mock()
    p._snapshot = Mock(return_value=SimpleNamespace(mob_ids=(MOB,)))
    radar = SimpleNamespace(entries={MOB: {"object_id": MOB, "npc_id": 20001}})
    char = SimpleNamespace(level=48, class_id=41, cur_mp=1000, radar=radar, pet={"npc_id": 14577, "cur_mp": 10000})
    return p.observe(char, target, (0, 0, 0), has_loot=False, has_potion=False, now=1000.0)


class CorpseSkillTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        skill_data.load_skill_data()

    def test_the_servitor_is_not_told_to_burst_a_living_target(self):
        seen = look(TOXIC_SMOKE, PARASITE_BURST)
        self.assertEqual(seen.pet_slots, (0,), "the other skill stays")
        self.assertTrue(seen.valid["pet_skill"])
        self.assertEqual(seen.panel, (4259, 4138), "what the model sees is as it was")

    def test_with_nothing_else_to_order_there_is_no_order(self):
        self.assertFalse(look(PARASITE_BURST).valid["pet_skill"])
        self.assertFalse(look(PARASITE_BURST, target=None).valid["pet_skill"])

    def test_by_the_target_type_of_the_datapack(self):
        self.assertTrue(all(map(skill_data.needs_corpse, (4138, 1151, 1129, 42, 444, 1254))))
        self.assertFalse(any(map(skill_data.needs_corpse, (4259, 4025, 4137, 1220, -1))))

    def test_the_orders_known_today_all_stay(self):
        orders = {order.skill_id for npc in summon_data.summon_ids() for order in summon_data.pet_skills(npc)}
        self.assertTrue(orders)
        self.assertEqual([s for s in orders if skill_data.needs_corpse(s)], [])

    def test_the_characters_own_are_not_on_the_panel(self):
        self.assertEqual([s for s in skill_data.combat_skill_ids() if skill_data.needs_corpse(s)], [])


if __name__ == "__main__":
    unittest.main()

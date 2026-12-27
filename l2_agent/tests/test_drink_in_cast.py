"""
The combat model is asked for a healing potion in the middle of a cast too, and for nothing else.

Run from ``l2_agent/``: ``python -m unittest tests.test_drink_in_cast``.
"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from l2_actor.executor import ActionExecutor
from l2_agent.combat import CombatConfig, Fighter
from l2_client import packets
from l2_client.policy import CombatPolicy, Decision

GREATER = 1539


class Encoder:
    """A model that answers ``says``; every look at the game adds a row to its history, as the real one does."""

    history, restore = CombatPolicy.history, CombatPolicy.restore

    def __init__(self, says):
        self.says, self.rows, self.valid, self._session_engaged = says, 0, {}, True
        self._frames = []

    def observe(self, char, target, pos, *, has_loot, has_potion, now):
        self._frames.append(now)
        self.valid = {"moved": True, "used_skill": True, "attacked": False, "selected_target": False, "picked_up": has_loot,
                      "used_item": has_potion}
        return SimpleNamespace(valid=self.valid, usable_slots=(), panel=())

    def act(self, obs, sample, rng):
        self.rows += 1
        return Decision(self.says if obs.valid[self.says] else "used_skill", None, 1220, 1.0)


def fighter(says="used_item", hp=400, potions=95, cast_until=105.0):
    f, sent = Fighter.__new__(Fighter), []
    f.each_round = None
    entries = {7: {"object_id": 7, "x": 50, "y": 0, "attacking_me_until": 1e12}}
    char = SimpleNamespace(cur_hp=hp, max_hp=1398, cur_mp=300, radar=SimpleNamespace(entries=entries, prune=Mock()),
                           items=[{"item_id": GREATER, "object_id": 5, "count": potions}])
    world = SimpleNamespace(char=char, target_id=7, xy=(0, 0), pos=(0, 0, 0), cast_until=cast_until, pending_loot=[], dead=False,
                            target_alive=lambda: True, home=None)
    ex = ActionExecutor(sent.append, world, Encoder(says))
    for quiet in ("sync_cooldowns", "drink_buff_potions", "self_heal", "drop_stuck_target", "rest"):
        setattr(ex, quiet, Mock(return_value=None))
    f.session = SimpleNamespace(world=world, char=char, executor=ex, encoder=ex.encoder, position=(0, 0, 0))
    f.cfg, f.rng, f.did = CombatConfig(), np.random.default_rng(0), []
    f._last_decision = f._moved_at = f._cast_asked = f._restart_sent = 0.0
    f.resists = SimpleNamespace(kind=lambda _oid: 0, vain=lambda _skill, _npc: False)
    f.support = SimpleNamespace(update=Mock())
    for quiet in ("leave_raid", "_leave_others_mobs", "_note_approach", "_pick_up", "needs_rest", "_come_closer"):
        setattr(f, quiet, Mock(return_value=False))
    return f, sent


class DrinkInCastTest(unittest.TestCase):
    def setUp(self):
        import l2_agent.combat as combat
        spots, combat.raid_spots = combat.raid_spots, lambda s: []
        self.addCleanup(setattr, combat, "raid_spots", spots)

    def test_it_drinks_in_the_middle_of_a_cast(self):
        f, sent = fighter()
        self.assertFalse(f.ready(100.0))  # no other decision: the cast goes on
        self.assertEqual(sent, [packets.build_use_item(5)])
        self.assertEqual(f.session.encoder._frames, [100.0])  # a step like any other

    def test_any_other_answer_waits_for_the_end_of_the_cast(self):
        for says in ("used_skill", "moved"):
            f, sent = fighter(says)
            f.session.encoder._frames[:] = [98.0]
            self.assertFalse(f.ready(100.0))
            self.assertEqual((sent, f.session.encoder.rows), ([], 1))
            self.assertEqual(f.session.encoder._frames, [98.0])  # and leaves no trace in what the model sees next
            self.assertEqual(f._last_decision, 0.0)

    def test_asked_at_the_pace_of_the_decisions(self):
        f, _ = fighter("used_skill")
        for k in range(40):
            f.ready(100.0 + 0.05 * k)
        self.assertEqual(f.session.encoder.rows, 4)

    def test_not_asked_in_good_health_or_without_a_potion(self):
        for case in ({"hp": 1100}, {"potions": 0}):
            f, sent = fighter(**case)
            f.ready(100.0)
            self.assertEqual((sent, f.session.encoder.rows), ([], 0))

    def test_not_while_it_walks_to_its_loot(self):
        f, sent = fighter(cast_until=0.0)
        ex = f.session.executor
        ex._pickup_until, ex._loot_id, f.session.world.pending_loot = 200.0, 3, [{"object_id": 3}]
        self.assertFalse(f.ready(100.0))
        self.assertEqual((sent, f.session.encoder.rows), ([], 0))

    def test_between_casts_the_decision_is_as_before(self):
        f, _ = fighter(cast_until=99.0)
        self.assertTrue(f.ready(100.0))


if __name__ == "__main__":
    unittest.main()

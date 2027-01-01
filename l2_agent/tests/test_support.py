"""
A healer, a buffer or an orc shaman alone: spells before the staff, a second attacker to sleep, no Aura Sink at a monster,
no new fight below 80 % of HP. In a party nothing of it.

Run from ``l2_agent/``: ``python -m unittest tests.test_support``.
"""

import unittest
from types import SimpleNamespace

from l2_actor.executor import ExecutorConfig
from l2_agent.approach import CAST_RANGE, REACH, Approach
from l2_agent.combat import Fighter
from l2_agent.second_career import SecondCareer
from l2_agent.session import FIT_HP
from l2_agent.support import SupportAlone
from l2_client import packets
from l2_client.tools.data import skill_data

SHAMAN, CLERIC, GLADIATOR = 50, 15, 2
DREAMING_SPIRIT, SLEEP, LIFE_DRAIN, AURA_SINK, DRYAD_ROOT, DISRUPT_UNDEAD = 1097, 1069, 1090, 1102, 1201, 1031


class Session:
    """A character with ``mobs`` on it: object id -> how far."""

    def __init__(self, class_id=SHAMAN, skills=(DREAMING_SPIRIT,), mobs=None, hp=1000):
        entries = {oid: {"object_id": oid, "x": x, "y": 0, "z": 0, "attacking_me_until": 1e12} for oid, x in (mobs or {}).items()}
        self.char = SimpleNamespace(class_id=class_id, skills=[{"id": k, "level": 5} for k in skills], cur_mp=500, max_mp=500,
                                    cur_hp=hp, max_hp=1000, radar=SimpleNamespace(entries=entries))
        self.world = SimpleNamespace(char=self.char, target_id=0, sitting=False)
        self.position, self.party = (0, 0, 0), SimpleNamespace(members={})
        self.sent, self.notes = [], []
        self.encoder = SimpleNamespace(caster_classes=frozenset({10}), excluded_skills=frozenset({1}), _cooldown_until={}, _equipment=("BLUNT", "MAGIC"))
        self.encoder.note_skill_used = lambda skill, now: self.encoder._cooldown_until.update({skill: now + 6.0})
        self.executor = SimpleNamespace(cfg=ExecutorConfig(caster_classes=frozenset({10}), rest_hp=FIT_HP, rest_hp_dagger=FIT_HP))
        self.journal = SimpleNamespace(write=self.notes.append)

    def send(self, body):
        self.sent.append(body)

    def distance(self, x, y):
        return ((self.position[0] - x) ** 2 + (self.position[1] - y) ** 2) ** 0.5


def support(s):
    out = SupportAlone(s, Approach(s, SimpleNamespace(geomap=None)))
    out.update()
    return out


class SupportAloneTest(unittest.TestCase):
    def test_the_casters_rule_only_alone(self):
        s = Session()
        sup = support(s)
        self.assertEqual((s.encoder.caster_classes, s.executor.cfg.caster_classes), ({10, SHAMAN},) * 2)
        self.assertEqual(sup.approach.reach, CAST_RANGE, "from afar, not beside the monster")
        s.party.members[7] = {}
        self.assertFalse(sup.update())
        self.assertEqual((s.encoder.caster_classes, s.executor.cfg.caster_classes), ({10},) * 2)
        self.assertEqual(sup.approach.reach, REACH)

    def test_alone_in_a_party_too(self):
        """Night of 2027-01-01: on the way to the others a cleric hit a Wyrm with its staff until it was dead."""
        s = Session(CLERIC)
        s.party.members[7] = {"pos": (9000, 0, 0)}
        self.assertTrue(support(s).on)
        s.party.members[7] = {"pos": (900, 0, 0)}
        self.assertFalse(support(s).on)

    def test_the_model_does_not_put_its_only_enemy_to_sleep(self):
        s = Session(CLERIC, skills=(DRYAD_ROOT, SLEEP, DISRUPT_UNDEAD))
        sup = support(s)
        self.assertEqual(s.encoder.excluded_skills, {1, DRYAD_ROOT, SLEEP})
        s.party.members[7] = {}
        sup.update()
        self.assertEqual(s.encoder.excluded_skills, {1})

    def test_a_monster_that_runs_off_is_rooted(self):
        """Ol Mahum Betrayer runs as fast as the character and is gone after forty seconds."""
        s = Session(CLERIC, skills=(SLEEP, DRYAD_ROOT))
        s.world.cast_until, s.wait_until = 0.0, lambda done, timeout: done()
        career = SecondCareer.__new__(SecondCareer)
        career.session = s
        career._root(9)
        self.assertEqual(s.sent, [packets.build_action(9, 0, 0, 0), packets.build_use_skill(DRYAD_ROOT)])
        career._root(9)  # not ready yet
        self.assertEqual(len(s.sent), 2)

    def test_not_for_the_others(self):
        s = Session(GLADIATOR, mobs={1: 50, 2: 60})
        sup = support(s)
        self.assertEqual(s.encoder.caster_classes, {10})
        self.assertFalse(sup.sleeps(list(s.char.radar.entries.values()), 100.0))

    def test_the_second_attacker_sleeps_and_the_first_is_fought_on(self):
        s = Session(mobs={1: 50, 2: 60})
        sup, foes = support(s), list(s.char.radar.entries.values())
        s.world.target_id = 1
        self.assertTrue(sup.sleeps(foes, 100.0))
        self.assertEqual(s.sent, [packets.build_action(2, 0, 0, 0), packets.build_use_skill(DREAMING_SPIRIT)])
        self.assertFalse(sup.sleeps(foes, 110.0), "it sleeps")
        self.assertEqual(s.world.target_id, 1)
        self.assertTrue(sup.sleeps(foes, 130.0), "awake again")

    def test_heals_itself_when_low_and_goes_back_to_the_monster(self):
        s = Session(CLERIC, skills=(1011, 1015), mobs={1: 50}, hp=500)
        s.char.object_id, s.world.target_id = 77, 1
        sup, foes = support(s), list(s.char.radar.entries.values())
        self.assertTrue(sup.heals(100.0))
        self.assertEqual(s.sent, [packets.build_action(77, 0, 0, 0), packets.build_use_skill(1015)])
        self.assertFalse(sup.sleeps(foes, 101.0))
        self.assertEqual(s.world.target_id, 1)
        s.char.cur_hp = 900
        self.assertFalse(sup.heals(200.0))
        s.char.cur_hp, s.char.cur_mp = 100, 5
        self.assertFalse(sup.heals(200.0))

    def test_no_sleep_for_one_nor_without_mp_nor_a_slow_one(self):
        for how in ({"mobs": {1: 50}}, {"mobs": {1: 50, 2: 900}}, {"class_id": CLERIC, "skills": (SLEEP,), "mobs": {1: 50, 2: 60}}):
            s = Session(**how)
            self.assertFalse(support(s).sleeps(list(s.char.radar.entries.values()), 100.0), how)
        s = Session(mobs={1: 50, 2: 60})
        s.char.cur_mp = 1
        self.assertFalse(support(s).sleeps(list(s.char.radar.entries.values()), 100.0))

    def test_what_burns_mp_is_no_attack(self):
        skill_data.load_skill_data()
        self.assertTrue(skill_data.burns_mana_only(AURA_SINK))
        self.assertFalse(skill_data.burns_mana_only(LIFE_DRAIN))

    def test_no_new_fight_below_eighty_percent(self):
        for hp, rests in ((790, True), (810, False)):
            fighter = Fighter.__new__(Fighter)
            fighter.session = Session(GLADIATOR, hp=hp)
            self.assertEqual(fighter.needs_rest(), rests)


if __name__ == "__main__":
    unittest.main()

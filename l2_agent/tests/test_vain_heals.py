"""
No heals for who is whole: the mask of the combat model's skills (``Fighter._observe``).

Run from ``l2_agent/``: ``python -m unittest tests.test_vain_heals``.
"""

import re
import struct
import unittest
from dataclasses import dataclass
from types import SimpleNamespace

from l2_agent.combat import CURED, CURES, CombatConfig, Fighter
from l2_agent.session import Session
from l2_client.packets import GameServerPacket as G
from l2_client.tools.data import gameref, skill_data

BLAZE, SERVITOR_HEAL, SERVITOR_RECHARGE, SERVITOR_CURE = 1220, 1127, 1126, 1300
HEAL, BATTLE_HEAL, SELF_HEAL, GROUP_HEAL, CURE_POISON, BODY_TO_MIND = 1011, 1015, 1216, 1027, 1012, 1157
PANEL = (BLAZE, SERVITOR_HEAL, SERVITOR_RECHARGE, SERVITOR_CURE, HEAL, BATTLE_HEAL, SELF_HEAL, GROUP_HEAL, CURE_POISON,
         BODY_TO_MIND)
#: a bleed and poisons (of a player's, of a monster's), a buff
BLEED, POISON, MOB_POISON, HASTE = 96, 129, 4035, 1141
ME, PET, MATE, MOB = 1, 2, 3, 7


@dataclass(frozen=True)
class Seen:
    valid: dict
    usable_slots: tuple
    panel: tuple = PANEL
    mob_ids: tuple = (MOB, 8)


def bar(hp=1.0, mp=1.0, **more):
    return {"cur_hp": 1000 * hp, "max_hp": 1000, "cur_mp": 1000 * mp, "max_mp": 1000, **more}


class VainHealTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        skill_data.load_skill_data()

    def offered(self, me=None, pet=None, mate=None, target=MOB, panel=PANEL, resisted=(), on_pet=()):
        f = Fighter.__new__(Fighter)
        f.cfg, f._moved_at, f.attackers = CombatConfig(), 0.0, lambda now: []
        char = SimpleNamespace(object_id=ME, items=[], pet=pet and {**pet, "object_id": PET}, **(me or bar()))
        world = SimpleNamespace(char=char, target_id=target, xy=(0, 0), pending_loot=[], target_alive=lambda: True)
        valid = {"moved": True, "used_skill": True, "attacked": True, "selected_target": True, "picked_up": False, "used_item": False}
        f.session = SimpleNamespace(
            char=char, world=world, party=SimpleNamespace(members={MATE: mate} if mate else {}),
            servitor_effects={PET: [{"skill_id": i} for i in on_pet]},
            encoder=SimpleNamespace(observe=lambda *a, **k: Seen(valid, tuple(range(len(panel))), panel)))
        f.resists = SimpleNamespace(kind=lambda _oid: 0, vain=lambda skill, _npc: skill in resisted)
        obs = f._observe(100.0)
        self.assertEqual(obs.valid["used_skill"], bool(obs.usable_slots))
        return {panel[i] for i in obs.usable_slots}

    def test_a_spell_the_monster_resists(self):
        self.assertNotIn(PANEL[0], self.offered(resisted=(PANEL[0],)))

    def mystic(self, attackers=(), panel=(BLAZE,), resisted=(BLAZE,), loot=(), moved_at=99.9, target=MOB):
        """The mask of who has a spell, so that hitting and another target are shut, in a fight a moment after a step."""
        f = Fighter.__new__(Fighter)
        f.cfg, f._moved_at, f.attackers = CombatConfig(), moved_at, lambda now: [mobs[i] for i in attackers]
        mobs = {MOB: {"npc_id": 1}, 8: {"npc_id": 1}}
        char = SimpleNamespace(object_id=ME, items=[], pet=None, radar=SimpleNamespace(entries=mobs), **bar())
        world = SimpleNamespace(char=char, target_id=target, xy=(0, 0), pending_loot=[], target_alive=lambda: True)
        valid = {"moved": True, "used_skill": True, "attacked": False, "selected_target": False,
                 "picked_up": bool(loot), "used_item": False}
        f.session = SimpleNamespace(char=char, world=world, party=SimpleNamespace(members={}), encoder=SimpleNamespace(
            observe=lambda *a, **k: Seen(valid, tuple(range(len(panel))), panel)))
        f.resists = SimpleNamespace(kind=lambda _oid: 0, vain=lambda skill, _npc: skill in resisted)
        return {k for k, on in f._observe(100.0).valid.items() if on}

    def test_a_mystic_whose_last_spell_is_resisted_has_something_to_do(self):
        """2026-12-27: three mystics ended with an empty array: no action was left to the model."""
        self.assertEqual(self.mystic(), {"attacked", "selected_target"}, "not the step around the target")
        self.assertEqual(self.mystic(attackers=(MOB,), loot=(1,)), {"attacked", "selected_target"})
        self.assertEqual(self.mystic(attackers=(8,)), {"selected_target"}, "who attacks it comes first")
        self.assertEqual(self.mystic(panel=(BLAZE, 1177)), {"used_skill"}, "another spell is left")
        self.assertEqual(self.mystic(panel=(BLAZE, BODY_TO_MIND)), {"attacked", "selected_target"})

    def test_something_is_left_whatever_is_shut(self):
        self.assertTrue(self.mystic(panel=(SERVITOR_HEAL,), resisted=()))
        self.assertTrue(self.mystic(target=0))

    def test_everybody_whole(self):
        self.assertEqual(self.offered(pet=bar()), {BLAZE})

    def test_a_cure_only_of_what_it_cures(self):
        """2026-12-27: Umbrael cured its servitor 84 times in 35 minutes where no monster poisons."""
        self.assertNotIn(SERVITOR_CURE, self.offered(pet=bar(), on_pet=(HASTE,)))
        for effect in (BLEED, POISON, MOB_POISON):
            self.assertIn(SERVITOR_CURE, self.offered(pet=bar(), on_pet=(HASTE, effect)))
        poisoned, bleeding = [{"skill_id": POISON}], [{"skill_id": BLEED}]
        self.assertNotIn(SERVITOR_CURE, self.offered(me=bar(buffs=poisoned), pet=bar()), "not its owner")
        self.assertIn(CURE_POISON, self.offered(me=bar(buffs=poisoned), target=ME))
        self.assertNotIn(CURE_POISON, self.offered(me=bar(buffs=bleeding), target=ME))
        self.assertNotIn(CURE_POISON, self.offered(target=ME))
        self.assertIn(CURE_POISON, self.offered(mate=bar(effects=poisoned), target=MATE))
        self.assertNotIn(CURE_POISON, self.offered(me=bar(buffs=poisoned), mate=bar(), target=MATE))

    def test_a_heal_that_cures_serves_for_either(self):
        vitalize = (1020,)
        self.assertFalse(self.offered(target=ME, panel=vitalize))
        self.assertTrue(self.offered(me=bar(hp=0.4), target=ME, panel=vitalize))
        self.assertTrue(self.offered(me=bar(buffs=[{"skill_id": BLEED}]), target=ME, panel=vitalize))

    def test_the_server_tells_what_is_on_the_servitor(self):
        s = Session.__new__(Session)
        s.party, s.servitor_effects = None, {}
        body = struct.pack("<Biii", G.PARTY_SPELLED, 2, PET, 1) + struct.pack("<iHi", MOB_POISON, 3, 20)
        s._handle_party(G.PARTY_SPELLED, body, 1.0)
        self.assertEqual(s.servitor_effects, {PET: [{"skill_id": MOB_POISON, "level": 3, "seconds": 20}]})
        s._handle_party(G.PARTY_SPELLED, struct.pack("<Biii", G.PARTY_SPELLED, 2, PET, 0), 2.0)
        self.assertEqual(s.servitor_effects, {PET: []}, "it is over")

    def test_who_sits_down_is_where_the_server_says(self):
        """2026-12-28: a walk ended by sitting down left one a thousand away from where it thought it was."""
        s = Session.__new__(Session)
        s.world = SimpleNamespace(char=SimpleNamespace(object_id=ME, x=0, y=0, z=0), pos=(82488, 149080, -3464))
        s.tracker, s.players_sitting = SimpleNamespace(tracks={ME: object()}), set()
        s._handle(struct.pack("<Biiiii", G.CHANGE_WAIT_TYPE, MATE, 0, 5, 6, 7), 1.0)
        self.assertEqual(s.world.pos, (82488, 149080, -3464), "somebody else sat down")
        s._handle(struct.pack("<Biiiii", G.CHANGE_WAIT_TYPE, ME, 0, 83272, 148424, -3400), 2.0)
        self.assertEqual((s.world.pos, s.motion, s.char.x), ((83272, 148424, -3400), None, 83272))

    @unittest.skipUnless(gameref.DATAPACK_STATS.is_dir(), "no datapack in this checkout")
    def test_the_cures_are_the_datapacks(self):
        found = {}
        for path in (gameref.DATAPACK_STATS / "skills").glob("*.xml"):
            for sid, text in re.findall(r'<skill id="(\d+)"(.*?)</skill>', path.read_text(encoding="utf-8"), re.S):
                if int(sid) in skill_data._LEARNABLE and any(f'"{c}"' in text for c in CURES):
                    slots = " ".join(a or b for a, b in re.findall(
                        r'<table name="#dispelAbnormals">(.*?)</table>|<dispel>(.*?)</dispel>', text, re.S))
                    found[int(sid)] = frozenset(re.findall(r"([A-Z_]+),\d", slots))
        self.assertEqual({k: v for k, v in CURED.items() if k in found}, found)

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
        self.assertLessEqual({HEAL, BATTLE_HEAL}, self.offered(me=bar(hp=0.5), target=ME))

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

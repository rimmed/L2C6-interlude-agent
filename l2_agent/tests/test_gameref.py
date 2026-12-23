"""
The offline game reference (``l2_client/tools/data/gameref.py``): every answer of the data modules is the XML one.

The modules load once per process, so each source is probed in a subprocess of its own and the answers compared.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from l2_client.tools.data import gameref  # noqa: E402

#: probes every public answer, also beyond the stored levels and for unknown ids; prints JSON
PROBE = r"""
import json, sys
from l2_client.tools.data import gameref, item_data, npc_data, skill_data, summon_data
S = gameref.DATAPACK_STATS
npc_data.load_npc_names(str(S / "npcs")); item_data.load_item_data(str(S / "items"))
skill_data.load_skill_data(str(S / "skills")); summon_data.load_summon_data(str(S / "npcs"))
out = {"source": gameref.source(), "hash": gameref.current_hash(), "skills": {}, "monsters": {}, "items": {}}
UNKNOWN = [0, -1, 999999]
for sid in skill_data.all_skill_ids() + UNKNOWN:
    top = skill_data.get_skill_levels(sid)
    levels = [0, 1, 2, top, top + 1, top + 7]
    info = {lv: skill_data.get_skill_info(sid, lv) for lv in levels}
    out["skills"][sid] = [
        {lv: (None if i is None else [i.skill_id, i.level, i.name, i.category, i.target, i.is_magic, i.power,
                                      i.mp_cost, i.cast_range, i.hit_time_ms, i.reuse_ms, i.learnable,
                                      i.magic_level, i.combat]) for lv, i in info.items()},
        {lv: skill_data.stat_multipliers(sid, lv) for lv in levels},
        {lv: skill_data.defence_traits(sid, lv) for lv in levels},
        [skill_data.best_level_for(sid, c) for c in range(0, 90, 3)],
        [skill_data.get_abnormal_type(sid), skill_data.target_race(sid), skill_data.burns_mana_only(sid),
         skill_data.needs_summon(sid), skill_data.summons_servitor(sid), skill_data.is_passive(sid),
         skill_data.using_kinds(sid), skill_data.get_skill_name(sid), skill_data.get_skill_reuse_delay(sid)],
        [skill_data.usable_with(sid, w, a, sh) for w in ("", "BOW", "DUAL", "BLUNT", "SWORD")
         for a in ("", "HEAVY", "LIGHT", "MAGIC") for sh in (False, True)],
    ]
out["combat_ids"] = skill_data.combat_skill_ids()
out["panel"] = [i.skill_id for i in skill_data.combat_panel([(s, 3) for s in skill_data.all_skill_ids()],
                                                            equipment=("BOW", "LIGHT", False))]
for nid in npc_data.npc_ids() + npc_data.monster_ids()[:50] + UNKNOWN:
    t = npc_data.get_monster_template(nid)
    out["monsters"][nid] = [npc_data.get_npc_name(nid), npc_data.get_npc_level(nid), npc_data.is_boss(nid),
                            npc_data.is_summon(nid), npc_data.get_npc_race(nid), npc_data.get_npc_max_hp(nid),
                            None if t is None else [t.aggressive, t.aggro_range, t.ranged, t.race, t.max_hp, t.p_def,
                                                    t.m_def, sorted(t.defence_traits.items())],
                            [[p.action_id, p.skill_id, p.level, p.on_owner] for p in summon_data.pet_skills(nid)],
                            summon_data.is_summon_template(nid)]
for iid in item_data.item_ids() + UNKNOWN:
    out["items"][iid] = [item_data.get_item_name(iid), item_data.get_weapon_type(iid), item_data.get_armor_type(iid),
                         item_data.is_shield(iid), item_data.get_item_grade(iid)]
json.dump(out, sys.stdout, sort_keys=True)
"""


def _probe(source: str, ref: Path | None = None) -> dict:
    env = {**os.environ, "L2_DATA_SOURCE": source}
    if ref is not None:
        env["L2_GAMEREF"] = str(ref)
    run = subprocess.run([sys.executable, "-c", PROBE], env=env, cwd=ROOT, capture_output=True, text=True,
                         check=True)
    return json.loads(run.stdout[run.stdout.index("{"):])


@unittest.skipUnless(gameref.DATAPACK_STATS.is_dir(), "no datapack in this checkout")
class GameRefParityTest(unittest.TestCase):
    """A reference built here answers like the XML, for every id and level."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ref = Path(cls.tmp.name) / "gameref.npz"
        env = {**os.environ, "L2_DATA_SOURCE": "xml"}
        subprocess.run([sys.executable, "-m", "l2_client.tools.data.gameref", "build", "--out", str(cls.ref)],
                       env=env, cwd=ROOT, check=True, capture_output=True)
        cls.xml = _probe("xml")
        cls.file = _probe("gameref", cls.ref)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_sources(self):
        self.assertEqual(self.xml["source"], "xml")
        self.assertEqual(self.file["source"], "gameref")

    def test_hash_is_the_records_hash(self):
        self.assertEqual(self.xml["hash"], self.file["hash"])

    def test_skills(self):
        self.assertEqual(self.xml["skills"].keys(), self.file["skills"].keys())
        for sid, answers in self.xml["skills"].items():
            self.assertEqual(answers, self.file["skills"][sid], f"skill {sid}")
        self.assertEqual(self.xml["combat_ids"], self.file["combat_ids"])
        self.assertEqual(self.xml["panel"], self.file["panel"])

    def test_npcs_and_summons(self):
        self.assertEqual(self.xml["monsters"].keys(), self.file["monsters"].keys())
        for nid, answers in self.xml["monsters"].items():
            self.assertEqual(answers, self.file["monsters"][nid], f"npc {nid}")

    def test_items(self):
        self.assertEqual(self.xml["items"], self.file["items"])

    def test_committed_file_is_this_one(self):
        """``gameref.npz`` next to the module is up to date with the datapack and the code that reads it."""
        committed = gameref.GameRef(gameref.GAMEREF_NPZ)
        self.assertEqual(committed.meta["fingerprint"], gameref.fingerprint(), "datapack changed: rebuild gameref.npz")
        self.assertEqual(committed.hash, self.xml["hash"], "the records changed: rebuild gameref.npz")


class PolicyCheckTest(unittest.TestCase):
    """A model trained on another reference is refused; an older model without one is let through."""

    def _check(self, features: dict):
        from l2_client.policy import CombatPolicy  # noqa: PLC0415

        CombatPolicy._check_gameref(SimpleNamespace(meta={"features": features}), Path("model.json"))

    def test_other_hash_refused(self):
        with unittest.mock.patch.object(gameref, "current_hash", return_value="a" * 64):
            with self.assertRaises(ValueError):
                self._check({"gameref": "b" * 64})

    def test_same_hash_and_old_model_pass(self):
        with unittest.mock.patch.object(gameref, "current_hash", return_value="a" * 64):
            self._check({"gameref": "a" * 64})
            self._check({})



if __name__ == "__main__":
    unittest.main()

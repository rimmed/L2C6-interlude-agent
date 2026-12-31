"""
The game's reference for the agent without the XML datapack: one file, ``gameref.npz`` next to this module.

The agent needs a few facts of every skill, monster, item and summon (what :mod:`skill_data`,
:mod:`npc_data`, :mod:`item_data` and :mod:`summon_data` answer). Reading them from the XML datapack
costs every agent process ~24 MB of Python objects and a second of parsing; this file holds the same
answers, built offline by the same XML code::

    python -m l2_client.tools.data.gameref build     # after a datapack change: writes gameref.npz
    python -m l2_client.tools.data.gameref info      # hash, sizes, whether it matches the datapack

What is stored are the *records* those modules give (``SkillInfo`` of every skill level, ``MonsterTemplate`` of
every NPC, ...), not model features: the features (:mod:`skill_features`, :mod:`mob_features`) mix them with the
character's state (its MP, P. Atk., weapon) and are still computed at run time by the same functions. Numbers keep
the float64 values the XML parsing gives, so every answer is bit for bit the XML one (``tests/test_gameref.py``
checks every id and level).

Where the data comes from (:func:`source`): ``L2_DATA_SOURCE=xml`` or ``gameref`` forces one; by default the file
when it exists (``L2_GAMEREF`` names another), the XML otherwise. A model stores :func:`current_hash` of the
reference it was trained with (``features.gameref`` of its meta); :class:`l2_client.policy.CombatPolicy` refuses a
reference with another hash.

An agent does not read the file itself but a pack of it (:mod:`refpack`), which all the processes of a machine share;
the pack holds the same records and the same hash.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import refpack

#: the layout of the file; a reader refuses another one
FORMAT = 1
GAMEREF_NPZ = Path(__file__).with_name("gameref.npz")
#: the datapack's ``stats`` folder of this repository (the builder's input)
DATAPACK_STATS = (Path(__file__).resolve().parents[4] / "L2J_Mobius" / "L2J_Mobius_CT_0_Interlude" / "dist" / "game"
                  / "data" / "stats")
#: the folders of :data:`DATAPACK_STATS` the reference is built from (its fingerprint covers them)
SOURCE_DIRS = ("skills", "npcs", "items", "players/skillTrees")

#: skill row columns of ``skill_f`` (float64, as :func:`skill_data._level_value` reads them)
SKILL_FLOATS = ("power", "mp_cost", "cast_range", "hit_time_ms", "reuse_ms", "magic_level")
#: monster columns of ``mon_f``
MONSTER_FLOATS = ("aggro_range", "max_hp", "p_def", "m_def")


def path() -> Path:
    """The reference file in use (``L2_GAMEREF`` or the one next to this module)."""
    return Path(os.environ.get("L2_GAMEREF") or GAMEREF_NPZ)


def source() -> str:
    """``"gameref"`` or ``"xml"``: where :mod:`skill_data` and the others read from."""
    forced = os.environ.get("L2_DATA_SOURCE", "").strip().lower()
    if forced in ("xml", "gameref"):
        return forced
    return "gameref" if path().is_file() else "xml"


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


#: the numeric columns, as they are called in the file
ARRAYS = ("skill_ids", "skill_first", "skill_rows", "skill_cat", "skill_tgt", "skill_magic", "skill_f", "mon_ids", "mon_f",
          "mon_flags", "mon_race", "mon_traits")
#: a skill's record: its fields in this order (the values of its levels are rows of the ``skill_*`` arrays)
SKILL_FIELDS = ("name", "levels", "reuse", "learnable", "learn", "attrs", "stat_mul", "traits")


class GameRef:
    """
    The loaded reference: numeric columns as numpy arrays, the records of ``skills`` (:data:`SKILL_FIELDS`), ``npcs``
    (name, level, HP, race, type), ``items`` (name, grade, kind) and ``summons`` as mappings by id.
    """

    def __init__(self, npz_path: Path):
        """All of it out of the file itself (the builder of the pack, the checks); :meth:`packed` for playing."""
        with np.load(npz_path, allow_pickle=False) as z:
            arrays = {k: z[k] for k in z.files}
        meta = json.loads(bytes(arrays.pop("meta")).decode())
        if meta.get("format") != FORMAT:
            raise ValueError(f"{npz_path}: gameref format {meta.get('format')}, this code reads {FORMAT}")
        doc = json.loads(bytes(arrays.pop("doc")).decode())
        items = doc["items"]
        self._fill(npz_path, meta, {k: doc[k] for k in ("categories", "targets", "races", "trait_names")}, arrays, {
            "skills": {int(i): [s[f] for f in SKILL_FIELDS] for i, s in doc["skills"].items()},
            "npcs": {int(i): v for i, v in doc["npcs"].items()},
            "items": {i: list(v) for i, *v in zip(items["ids"], items["name"], items["grade"], items["kind"])},
            "summons": {int(i): v for i, v in doc["summons"].items()}})

    @classmethod
    def packed(cls, npz_path: Path) -> GameRef:
        """The same from the machine's pack of the file: nothing is copied into this process but what it looks up."""
        pack = refpack.cached(npz_path, f"{__package__}.gameref:pack")
        ref = cls.__new__(cls)
        ref._fill(npz_path, pack.meta["ref"], pack.meta["names"], {k: pack.array(k) for k in ARRAYS},
                  {k: pack.table(k) for k in ("skills", "npcs", "items", "summons")})
        return ref

    def _fill(self, npz_path: Path, meta: dict, names: dict, arrays: dict[str, np.ndarray], records: dict) -> None:
        self.path = npz_path
        self.meta: dict = meta
        self.hash: str = meta["hash"]
        self.names, self.arrays = names, {k: arrays[k] for k in ARRAYS}
        # skills: one row per (skill, level); a skill's rows start at skill_first[i]
        self.skill_ids: np.ndarray = arrays["skill_ids"]
        self.skill_first: np.ndarray = arrays["skill_first"]
        self.skill_rows: np.ndarray = arrays["skill_rows"]
        self.skill_cat: np.ndarray = arrays["skill_cat"]
        self.skill_tgt: np.ndarray = arrays["skill_tgt"]
        self.skill_magic: np.ndarray = arrays["skill_magic"]
        self.skill_f: np.ndarray = arrays["skill_f"]
        self.categories: list[str] = names["categories"]
        self.targets: list[str] = names["targets"]
        self.skills: Mapping[int, list] = records["skills"]
        # monsters
        self.mon_ids: np.ndarray = arrays["mon_ids"]
        self.mon_f: np.ndarray = arrays["mon_f"]
        self.mon_flags: np.ndarray = arrays["mon_flags"]
        self.mon_race: np.ndarray = arrays["mon_race"]
        self.races: list[str] = names["races"]
        #: monster x trait values, NaN where the template has no such trait
        self.trait_names: list[str] = names["trait_names"]
        self.mon_traits: np.ndarray = arrays["mon_traits"]
        self.npcs: Mapping[int, list] = records["npcs"]
        self.items: Mapping[int, list] = records["items"]
        self.summons: Mapping[int, list] = records["summons"]

    def skill_row(self, skill_id: int, level: int) -> int | None:
        """Row of ``skill_id`` at ``level`` (clamped to its levels, as ``get_skill_info`` does), ``None`` if unknown."""
        i = int(np.searchsorted(self.skill_ids, skill_id))
        if i >= len(self.skill_ids) or int(self.skill_ids[i]) != skill_id:
            return None
        rows = int(self.skill_rows[i])
        return int(self.skill_first[i]) + min(max(level, 1), rows) - 1

    def monster_row(self, npc_id: int) -> int | None:
        i = int(np.searchsorted(self.mon_ids, npc_id))
        if i >= len(self.mon_ids) or int(self.mon_ids[i]) != npc_id:
            return None
        return i


@lru_cache(maxsize=1)
def load() -> GameRef:
    """The reference of :func:`path`, read once per process."""
    ref = GameRef.packed(path())
    print(f"[GAMEREF] {ref.path} ({ref.hash[:12]}): {len(ref.skill_ids)} skills, {len(ref.mon_ids)} monsters, "
          f"{len(ref.items)} items")
    return ref


def pack(npz_path: Path) -> refpack.RefPackBuilder:
    """The pack of a reference file (:func:`refpack.cached` runs it)."""
    ref = GameRef(npz_path)
    out = refpack.RefPackBuilder({"ref": ref.meta, "names": ref.names})
    for name, values in ref.arrays.items():
        out.array(name, values)
    return out.table("skills", ref.skills).table("npcs", ref.npcs).table("items", ref.items).table("summons", ref.summons)


def current_hash() -> str:
    """Hash of the reference in use: the file's, or of the records the XML gives (built on the spot)."""
    if source() == "gameref":
        return load().hash
    return _hash(extract())


# ---------------------------------------------------------------------------
# Building (from the XML, through the modules' own XML code)
# ---------------------------------------------------------------------------


def _resolved(values: dict[str, float | list[float]]) -> dict[str, float | list[float]]:
    return dict(sorted(values.items()))


def extract(stats: Path = DATAPACK_STATS) -> dict:
    """
    Every answer of the data modules the agent uses, for every id and level, as plain JSON-able data.

    Runs in the source :func:`source` gives: with ``xml`` it is what the builder stores, with ``gameref`` what the
    file answers - the parity test compares the two.
    """
    from . import item_data, npc_data, skill_data, summon_data  # noqa: PLC0415

    npc_data.load_npc_names(str(stats / "npcs"))
    item_data.load_item_data(str(stats / "items"))
    skill_data.load_skill_data(str(stats / "skills"))
    summon_data.load_summon_data(str(stats / "npcs"))

    skills = {}
    for sid in skill_data.all_skill_ids():
        levels = skill_data.get_skill_levels(sid)
        rows = []
        for level in range(1, max(levels, 1) + 1):
            info = skill_data.get_skill_info(sid, level)
            rows.append([info.category, info.target, info.is_magic, info.power, info.mp_cost, info.cast_range,
                         info.hit_time_ms, info.reuse_ms, skill_data.magic_level_value(sid, level)])
        first = skill_data.get_skill_info(sid, 1)
        skills[str(sid)] = {
            "name": skill_data.get_skill_name(sid),
            "levels": levels,
            "reuse": skill_data.get_skill_reuse_delay(sid) if skill_data.has_reuse_delay(sid) else None,
            "learnable": first.learnable,
            "learn": {str(k): v for k, v in sorted(skill_data.learn_levels(sid).items())},
            "attrs": skill_data.skill_attrs(sid).to_json(),
            "stat_mul": _resolved(skill_data.stat_multiplier_values(sid)),
            "traits": _resolved(skill_data.defence_trait_values(sid)),
            "rows": rows,
        }

    monsters = {}
    for npc_id in npc_data.monster_ids():
        t = npc_data.get_monster_template(npc_id)
        monsters[str(npc_id)] = [t.aggressive, t.aggro_range, t.ranged, t.race, t.max_hp, t.p_def, t.m_def,
                                 dict(sorted(t.defence_traits.items()))]
    npcs = {str(i): [npc_data.get_npc_name(i), npc_data.get_npc_level(i), npc_data.npc_hp_value(i),
                     npc_data.npc_race_value(i), npc_data.npc_type_value(i)] for i in npc_data.npc_ids()}
    items = {str(i): [item_data.get_item_name(i), item_data.item_grade_value(i), item_data.item_kind_value(i)]
             for i in item_data.item_ids()}
    summons = {str(i): [[s.action_id, s.skill_id, s.level, s.on_owner] for s in summon_data.pet_skills(i)]
               for i in summon_data.summon_ids()}
    return {"legacy_panels": skill_data.LEGACY_PANELS, "skills": skills, "monsters": monsters, "npcs": npcs,
            "items": items, "summons": summons}


def _exact(a: np.ndarray) -> np.ndarray:
    """``a`` as float32 when that loses nothing (every value comes back as the same float64), else as is."""
    small = a.astype(np.float32)
    same = (small.astype(np.float64) == a) | (np.isnan(a) & np.isnan(small))
    return small if bool(same.all()) else a


def _hash(records: dict) -> str:
    return hashlib.sha256(json.dumps(records, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def fingerprint(stats: Path = DATAPACK_STATS) -> str:
    """Hash of the datapack files the reference is built from (to tell a stale file)."""
    h = hashlib.sha256()
    for sub in SOURCE_DIRS:
        root = stats / sub
        # the clan skill tree is not read (skill_data.PLEDGE_TREE): the server may change it
        for f in sorted(p for p in root.rglob("*.xml") if p.name != "pledgeSkillTree.xml"):
            h.update(str(f.relative_to(stats)).encode())
            h.update(f.read_bytes())
    return h.hexdigest()


def build(stats: Path = DATAPACK_STATS, out: Path | None = None) -> Path:
    """Build the reference from the XML (in this process: the modules must not have been loaded from a file)."""
    if source() != "xml":
        raise RuntimeError("build with L2_DATA_SOURCE=xml (the modules read the XML then)")
    from . import skill_data  # noqa: PLC0415

    records = extract(stats)
    digest = _hash(records)
    cats = list(dict.fromkeys(("other", *skill_data.PANEL_CATEGORIES)))
    tgts = list(skill_data.TARGETS)

    sids = sorted(int(s) for s in records["skills"])
    first, nrows, cat, tgt, magic, floats = [], [], [], [], [], []
    skills_doc = {}
    for sid in sids:
        s = records["skills"][str(sid)]
        first.append(len(cat))
        nrows.append(len(s["rows"]))
        for c, t, m, *f in s["rows"]:
            cat.append(cats.index(c))
            tgt.append(tgts.index(t))
            magic.append(m)
            floats.append(f)
        skills_doc[str(sid)] = {k: v for k, v in s.items() if k != "rows"}

    mids = sorted(int(m) for m in records["monsters"])
    races = sorted({records["monsters"][str(m)][3] for m in mids})
    trait_names = sorted({t for m in mids for t in records["monsters"][str(m)][7]})
    mon_f, mon_flags, mon_race = [], [], []
    traits = np.full((len(mids), len(trait_names)), np.nan, dtype=np.float64)
    for row, mid in enumerate(mids):
        aggressive, aggro_range, ranged, race, max_hp, p_def, m_def, tr = records["monsters"][str(mid)]
        mon_f.append([aggro_range, max_hp, p_def, m_def])
        mon_flags.append([aggressive, ranged])
        mon_race.append(races.index(race))
        for t, v in tr.items():
            traits[row, trait_names.index(t)] = v

    items = records["items"]
    item_ids = sorted(int(i) for i in items)
    doc = {
        "categories": cats, "targets": tgts, "races": races, "skills": skills_doc, "trait_names": trait_names,
        "npcs": {k: records["npcs"][k] for k in sorted(records["npcs"], key=int)},
        # columns: names and kinds for the ids in order
        "items": {"ids": item_ids, "name": [items[str(i)][0] for i in item_ids],
                  "grade": [items[str(i)][1] for i in item_ids], "kind": [items[str(i)][2] for i in item_ids]},
        "summons": records["summons"],
    }
    meta = {"format": FORMAT, "hash": digest, "fingerprint": fingerprint(stats),
            "legacy_panels": records["legacy_panels"]}
    out = Path(out or path())
    buf = io.BytesIO()
    np.savez_compressed(
        buf,
        meta=np.frombuffer(json.dumps(meta).encode(), dtype=np.uint8),
        doc=np.frombuffer(json.dumps(doc, separators=(",", ":")).encode(), dtype=np.uint8),
        skill_ids=np.asarray(sids, dtype=np.int32), skill_first=np.asarray(first, dtype=np.int32),
        skill_rows=np.asarray(nrows, dtype=np.int32), skill_cat=np.asarray(cat, dtype=np.int8),
        skill_tgt=np.asarray(tgt, dtype=np.int8), skill_magic=np.asarray(magic, dtype=bool),
        skill_f=_exact(np.asarray(floats, dtype=np.float64).reshape(-1, len(SKILL_FLOATS))),
        mon_ids=np.asarray(mids, dtype=np.int32), mon_f=_exact(np.asarray(mon_f, dtype=np.float64).reshape(-1, 4)),
        mon_flags=np.asarray(mon_flags, dtype=bool).reshape(-1, 2), mon_race=np.asarray(mon_race, dtype=np.int16),
        mon_traits=_exact(traits),
    )
    tmp = out.with_suffix(".tmp")
    tmp.write_bytes(buf.getvalue())
    tmp.replace(out)
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse  # noqa: PLC0415

    p = argparse.ArgumentParser(prog="python -m l2_client.tools.data.gameref", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=("build", "info", "hash"))
    p.add_argument("--stats", default=str(DATAPACK_STATS), help="the datapack's stats folder")
    p.add_argument("--out", default="", help="the file to write (default: the one in use)")
    args = p.parse_args(argv)
    if args.cmd == "build":
        os.environ["L2_DATA_SOURCE"] = "xml"
        out = build(Path(args.stats), Path(args.out) if args.out else None)
        os.environ["L2_GAMEREF"] = str(out)
        load.cache_clear()
        ref = GameRef(out)
        print(f"{out}: {out.stat().st_size / 1e6:.2f} MB, hash {ref.hash}")
        return 0
    if args.cmd == "hash":
        print(current_hash())
        return 0
    ref = GameRef(path())
    fresh = ref.meta["fingerprint"] == fingerprint(Path(args.stats)) if Path(args.stats).is_dir() else None
    print(f"{ref.path}: {ref.path.stat().st_size / 1e6:.2f} MB, format {ref.meta['format']}, hash {ref.hash}")
    print(f"  {len(ref.skill_ids)} skills ({len(ref.skill_cat)} levels), {len(ref.mon_ids)} monsters, "
          f"{len(ref.npcs)} npcs, {len(ref.items)} items, {len(ref.summons)} summons")
    print("  matches the datapack" if fresh else "  !! STALE: the datapack changed, rebuild" if fresh is False
          else "  (no datapack here to compare)")
    return 0 if fresh is not False else 1


if __name__ == "__main__":
    sys.exit(main())

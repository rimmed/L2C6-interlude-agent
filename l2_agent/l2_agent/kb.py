"""
The game's reference for questions (a language model's tools, a person's look-ups): DuckDB over the datapack's
Parquet files (``l2_NN/tools/*2parquet.py``), read only. :class:`~.knowledge.Knowledge` stays the agent's own
(pandas, what the play needs every second); this answers "who drops it", "where does it live", "what does it cost".

Tables of the connection (``KB.sql`` runs any query on them):

* the Parquet files as views: ``npcs``, ``items``, ``spawns``, ``buylists``, ``teleports``, ``skill_trees``,
  ``trainers``, ``quests``;
* ``drops`` - one row per item a monster drops or gives to a spoil: ``npc_id, item_id, kind`` (drop / spoil),
  ``grp`` (the drop group: one item of a group at most), ``group_chance, item_chance``, ``chance_base`` (% of a kill,
  the datapack's) and ``chance`` / ``amount_min`` / ``amount_max`` with the server's rates (:class:`Rates`);
* ``spawn_at`` - a spawn's centre (a territory's middle) with its count;
* ``places`` - named places: the gatekeepers' destinations (a town, a hunting ground), each once.

Names are found by :meth:`KB.find_npc` / :meth:`KB.find_item`: the exact name, then a part of it, then the closest
spellings (a player writes "orc archer", "goblin lord", "ss d").
"""

from __future__ import annotations

import configparser
import difflib
import math
import threading
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

import duckdb
import pandas as pd

from .kbservice.tables import KbTables
from .knowledge import DATA_DIR

#: the server's rates in the repository (the live server's are the same, checked 2026-12-20)
RATES_INI = DATA_DIR / "L2J_Mobius" / "L2J_Mobius_CT_0_Interlude" / "dist" / "game" / "config" / "Rates.ini"
TABLES = ("npcs", "items", "spawns", "buylists", "teleports", "skill_trees", "trainers", "quests")
ADENA = 57
#: the most rows a look-up gives (a model reads them all)
LIMIT = 10


#: the scrolls the server counts as such (``ItemTemplate.isEnchantScroll``): plain and crystal of grade A, B to S, blessed
ENCHANT_SCROLLS = frozenset((*range(729, 733), *range(947, 963), *range(6569, 6579)))


@dataclass
class Rates:
    """
    The drop multipliers of ``Rates.ini``. The chance multiplier is applied to a group's chance (capped at 100 %),
    the amount one to the counts; a multiplier by item id (adena x5 here) replaces the general one for that item.
    """

    death_chance: float = 1.0
    death_amount: float = 1.0
    spoil_chance: float = 1.0
    spoil_amount: float = 1.0
    raid_chance: float = 1.0
    raid_amount: float = 1.0
    item_chance: dict[int, float] = field(default_factory=dict)
    item_amount: dict[int, float] = field(default_factory=dict)
    xp: float = 1.0
    sp: float = 1.0
    #: the adena a quest pays, how many kills one counts for in quests, and the quests where it is one
    quest_adena: float = 1.0
    quest_kills: float = 1.0
    quest_one_kill: frozenset[int] = frozenset()
    #: enchant scrolls, dropped and spoiled, on top of the others
    scroll_chance: float = 1.0

    @classmethod
    def load(cls, path: Path | str = RATES_INI) -> "Rates":
        path = Path(path)
        if not path.exists():
            return cls()
        parser = configparser.ConfigParser(strict=False, interpolation=None)
        parser.optionxform = str
        parser.read_string("[r]\n" + path.read_text(encoding="utf-8", errors="replace"))
        r = parser["r"]

        def num(key: str) -> float:
            try:
                return float(r.get(key, "1").split("#")[0].strip())
            except ValueError:
                return 1.0

        def by_item(key: str) -> dict[int, float]:
            out = {}
            for pair in (r.get(key) or "").strip().split(";"):
                if "," in pair:
                    item, mult = pair.split(",", 1)
                    try:
                        out[int(item)] = float(mult)
                    except ValueError:
                        continue
            return out

        return cls(num("DeathDropChanceMultiplier"), num("DeathDropAmountMultiplier"),
                   num("SpoilDropChanceMultiplier"), num("SpoilDropAmountMultiplier"),
                   num("RaidDropChanceMultiplier"), num("RaidDropAmountMultiplier"),
                   by_item("DropChanceMultiplierByItemId"), by_item("DropAmountMultiplierByItemId"),
                   num("RateXp"), num("RateSp"), num("RateQuestRewardAdena"), max(num("QuestKillMultiplier"), 1.0),
                   frozenset(int(i) for i in (r.get("QuestKillMultiplierExcludedQuests") or "").split(",") if i.strip().isdigit()),
                   num("EnchantScrollDropChanceMultiplier"))

    def multipliers(self, kind: str, raid: bool, item_id: int) -> tuple[float, float]:
        """(chance, amount) multipliers of one drop."""
        if kind == "spoil":
            chance, amount = self.spoil_chance, self.spoil_amount
        elif raid:
            chance, amount = self.raid_chance, self.raid_amount
        else:
            chance, amount = self.death_chance, self.death_amount
        if kind == "drop":
            chance = self.item_chance.get(item_id, chance)
            amount = self.item_amount.get(item_id, amount)
        if item_id in ENCHANT_SCROLLS:
            chance *= self.scroll_chance
        return chance, amount


class KB:
    """
    The reference; one per process (:meth:`shared`), a lock around the connection (the model's tools run on the
    scheduler's threads).
    """

    _shared: "KB | None" = None

    def __init__(self, data_dir: Path | str = DATA_DIR, prefix: str = "l2jc6_", rates: Rates | None = None,
                 knowledge: KbTables | None = None):
        self.data_dir = Path(data_dir)
        self.prefix = prefix
        self.rates = rates if rates is not None else Rates.load()
        self.knowledge = knowledge or KbTables(self.data_dir, prefix)
        self.con = duckdb.connect()
        self.lock = threading.RLock()
        for name in TABLES:
            path = self.data_dir / f"{prefix}{name}.parquet"
            if path.exists():
                self.con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{path.as_posix()}')")
        self.places = self._places()
        self.con.register("drops", self._drops())
        self.con.register("spawn_at", self._spawn_at())
        self.con.register("places", self.places)

    @classmethod
    def shared(cls) -> "KB":
        if cls._shared is None:
            cls._shared = cls()
        return cls._shared

    def sql(self, query: str, params: list | None = None) -> pd.DataFrame:
        with self.lock:
            return self.con.execute(query, params or []).df()

    # ------------------------------------------------------------------
    # The derived tables
    # ------------------------------------------------------------------

    def _drops(self) -> pd.DataFrame:
        rows = []
        npcs = self.knowledge.npcs
        for npc in npcs.itertuples():
            raid = npc.type in ("RaidBoss", "GrandBoss")
            for kind, entries in (("drop", npc.drop_list), ("spoil", npc.spoil_list)):
                for i, d in enumerate(entries if entries is not None else []):
                    item_id = int(d["item_id"])
                    group = int(d["group"]) if "group" in d and d["group"] is not None else (-1 if kind == "spoil" else i)
                    group_chance = float(d["group_chance"]) if d.get("group_chance") is not None else 100.0
                    item_chance = float(d["item_chance"]) if d.get("item_chance") is not None else float(d["chance"])
                    if kind == "spoil":
                        group_chance, item_chance = 100.0, float(d["chance"])
                    c_mult, a_mult = self.rates.multipliers(kind, raid, item_id)
                    if kind == "spoil":
                        chance = min(100.0, item_chance * c_mult)
                    else:
                        chance = min(100.0, group_chance * c_mult) * item_chance / 100.0
                    rows.append((int(npc.id), item_id, kind, group, group_chance, item_chance, float(d["chance"]),
                                 round(chance, 4), int(d["min"] * a_mult), int(d["max"] * a_mult)))
        return pd.DataFrame(rows, columns=["npc_id", "item_id", "kind", "grp", "group_chance", "item_chance",
                                           "chance_base", "chance", "amount_min", "amount_max"])

    def _spawn_at(self) -> pd.DataFrame:
        s = self.knowledge.spawns
        out = s[["npc_id", "cx", "cy", "cz", "count", "spawn_name"]].dropna(subset=["cx"]).copy()
        out.columns = ["npc_id", "x", "y", "z", "count", "spawn_name"]
        out["count"] = out["count"].fillna(1).astype(int)
        out = out.reset_index(drop=True)
        out["place"], out["place_d"] = self._nearest(out["x"].to_numpy(), out["y"].to_numpy())
        return out

    def _nearest(self, xs, ys):
        """The nearest named place of each point and its distance (rounded)."""
        import numpy as np  # noqa: PLC0415

        if self.places.empty:
            return ["?"] * len(xs), [0] * len(xs)
        px, py = self.places["x"].to_numpy(float), self.places["y"].to_numpy(float)
        d = np.hypot(np.asarray(xs, float)[:, None] - px[None, :], np.asarray(ys, float)[:, None] - py[None, :])
        i = d.argmin(axis=1)
        return self.places["name"].to_numpy()[i], d[np.arange(len(i)), i].round().astype(int)

    def _places(self) -> pd.DataFrame:
        t = self.knowledge.teleports
        t = t[t["name"].notna() & t["type"].isin(("NORMAL", "NOBLES_ADENA", "NOBLES_TOKEN"))]
        places = t.groupby("name", as_index=False).agg(x=("x", "mean"), y=("y", "mean"), z=("z", "mean"))
        return places.astype({"x": int, "y": int, "z": int})

    # ------------------------------------------------------------------
    # Names
    # ------------------------------------------------------------------

    @cached_property
    def _npc_names(self) -> dict[str, list[int]]:
        names: dict[str, list[int]] = {}
        for npc_id, name in zip(self.knowledge.npcs["id"], self.knowledge.npcs["name"]):
            if isinstance(name, str):
                names.setdefault(name.lower(), []).append(int(npc_id))
        return names

    @cached_property
    def _item_names(self) -> dict[str, list[int]]:
        names: dict[str, list[int]] = {}
        for item_id, name in zip(self.knowledge.items["id"], self.knowledge.items["name"]):
            if isinstance(name, str):
                names.setdefault(name.lower(), []).append(int(item_id))
        return names

    @staticmethod
    def _find(names: dict[str, list[int]], query: str | int, limit: int) -> list[int]:
        if isinstance(query, int) or str(query).strip().isdigit():
            return [int(query)]
        q = " ".join(str(query).lower().split())
        if not q:
            return []
        if q in names:
            return names[q][:limit]
        words = q.split()
        part = [n for n in names if all(w in n for w in words)]
        part.sort(key=lambda n: (len(n), n))
        if not part:
            part = difflib.get_close_matches(q, list(names), n=limit, cutoff=0.6)
        return [i for n in part[:limit] for i in names[n][:1]]

    def find_npc(self, query: str | int, limit: int = 3, types: tuple[str, ...] | None = None) -> list[int]:
        """NPC ids for a name or an id: exact, then a part of the name, then the closest spellings."""
        ids = self._find(self._npc_names, query, limit * 4 if types else limit)
        npcs = self.knowledge.npcs
        ids = [i for i in ids if i in npcs.index and (types is None or npcs.at[i, "type"] in types)]
        return ids[:limit]

    def find_item(self, query: str | int, limit: int = 3) -> list[int]:
        ids = self._find(self._item_names, query, limit)
        return [i for i in ids if i in self.knowledge.items.index]

    # ------------------------------------------------------------------
    # Look-ups (rows as dicts, at most LIMIT)
    # ------------------------------------------------------------------

    def npc(self, npc_id: int) -> dict:
        n = self.knowledge.npcs.loc[npc_id]
        stats = n["stats"] or {}
        return {"id": int(npc_id), "name": n["name"], "type": n["type"], "level": int(n["level"]),
                "hp": round(float(stats.get("hp", 0))), "aggressive": bool(n["is_aggressive"]),
                "exp": int(n["exp"] * self.rates.xp), "sp": int(n["sp"] * self.rates.sp)}

    def item(self, item_id: int) -> dict:
        i = self.knowledge.items.loc[item_id]
        grade = i["crystal_type"] if isinstance(i["crystal_type"], str) else "none"
        sub = next((i[c] for c in ("weapon_type", "armor_type", "etcitem_type") if isinstance(i[c], str)), "")
        return {"id": int(item_id), "name": i["name"], "type": i["type"], "kind": sub.lower(), "grade": grade,
                "price": self.knowledge.item_price(item_id)}

    def drops_of(self, npc_id: int, kind: str = "any", limit: int = LIMIT) -> list[dict]:
        """What a monster drops (``kind`` drop / spoil / any), the likeliest first."""
        kinds = ("drop", "spoil") if kind == "any" else (kind,)
        df = self.sql("SELECT d.*, i.name AS item FROM drops d LEFT JOIN items i ON i.id = d.item_id "
                      f"WHERE d.npc_id = ? AND d.kind IN ({', '.join('?' * len(kinds))}) "
                      "ORDER BY d.kind, d.chance DESC LIMIT ?", [npc_id, *kinds, limit])
        return [_drop_row(r, item=True) for r in df.itertuples()]

    def who_drops(self, item_id: int, kind: str = "any", level_min: int = 0, level_max: int = 100,
                  limit: int = LIMIT) -> list[dict]:
        """Monsters that drop or give to a spoil ``item_id``, the likeliest first, only those that spawn."""
        kinds = ("drop", "spoil") if kind == "any" else (kind,)
        df = self.sql("SELECT d.*, n.name AS npc, n.level, n.is_aggressive FROM drops d JOIN npcs n ON n.id = d.npc_id "
                      f"WHERE d.item_id = ? AND d.kind IN ({', '.join('?' * len(kinds))}) "
                      "AND n.level BETWEEN ? AND ? AND n.type IN ('Monster', 'RaidBoss') "
                      "AND d.npc_id IN (SELECT npc_id FROM spawn_at) ORDER BY d.chance DESC LIMIT ?",
                      [item_id, *kinds, level_min, level_max, limit])
        return [{**_drop_row(r), "npc": r.npc, "npc_id": int(r.npc_id), "level": int(r.level),
                 "aggressive": bool(r.is_aggressive)} for r in df.itertuples()]

    def place_of(self, x: float, y: float) -> tuple[str, int]:
        """The nearest named place and how far (game units)."""
        df = self.sql("SELECT name, sqrt((x - ?) ^ 2 + (y - ?) ^ 2) AS d FROM places ORDER BY d LIMIT 1", [x, y])
        if df.empty:
            return "?", 0
        return str(df.iloc[0]["name"]), int(df.iloc[0]["d"])

    def npc_where(self, npc_id: int, near: tuple[float, float] | None = None, limit: int = 5) -> list[dict]:
        """Where an NPC spawns, grouped by the nearest named place: how many, the centre, the place's distance."""
        df = self.sql("SELECT x, y, z, count, place, place_d FROM spawn_at WHERE npc_id = ?", [npc_id])
        return self._grouped(df, near, limit)

    def _grouped(self, df: pd.DataFrame, near: tuple[float, float] | None, limit: int) -> list[dict]:
        groups: dict[str, dict] = {}
        for r in df.itertuples():
            place, off = r.place, r.place_d
            g = groups.setdefault(place, {"place": place, "count": 0, "xs": [], "ys": [], "zs": [], "off": []})
            g["count"] += int(r.count)
            g["xs"].append(r.x)
            g["ys"].append(r.y)
            g["zs"].append(r.z)
            g["off"].append(off)
        out = []
        for g in groups.values():
            x, y, z = (int(sum(v) / len(v)) for v in (g["xs"], g["ys"], g["zs"]))
            row = {"place": g["place"], "count": g["count"], "x": x, "y": y, "z": z,
                   "from_place": int(sum(g["off"]) / len(g["off"]))}
            if near is not None:
                row["distance"] = int(math.dist(near, (x, y)))
            out.append(row)
        out.sort(key=lambda r: (r.get("distance", 0), -r["count"]))
        return out[:limit]

    def hunting(self, level: int, below: int = 2, above: int = 2, passive_only: bool = False,
                near: tuple[float, float] | None = None, limit: int = 5) -> list[dict]:
        """Places with many monsters of about ``level``: per place the monsters, their levels and how many."""
        df = self.sql("SELECT s.x, s.y, s.z, s.count, s.place, n.id, n.name, n.level, n.is_aggressive FROM spawn_at s "
                      "JOIN npcs n ON n.id = s.npc_id WHERE n.type = 'Monster' AND n.level BETWEEN ? AND ? "
                      + ("AND NOT n.is_aggressive " if passive_only else ""), [level - below, level + above])
        places: dict[str, dict] = {}
        for r in df.itertuples():
            place = r.place
            p = places.setdefault(place, {"place": place, "count": 0, "mobs": {}, "xs": [], "ys": []})
            p["count"] += int(r.count)
            p["mobs"][r.name] = (int(r.level), bool(r.is_aggressive))
            p["xs"].append(r.x)
            p["ys"].append(r.y)
        out = []
        for p in places.values():
            x, y = int(sum(p["xs"]) / len(p["xs"])), int(sum(p["ys"]) / len(p["ys"]))
            row = {"place": p["place"], "count": p["count"], "x": x, "y": y,
                   "mobs": [f"{n} L{lv}{' aggr' if ag else ''}" for n, (lv, ag) in list(p["mobs"].items())[:4]]}
            if near is not None:
                row["distance"] = int(math.dist(near, (x, y)))
            out.append(row)
        out.sort(key=lambda r: (-r["count"] / (1 + r.get("distance", 0) / 30000)))
        return out[:limit]

    def sellers(self, item_id: int, limit: int = 5) -> list[dict]:
        """Merchants that sell ``item_id``, their price and where they stand."""
        df = self.sql("SELECT DISTINCT unnest(b.npc_ids) AS npc_id, b.price FROM buylists b WHERE b.item_id = ?",
                      [item_id])
        out = []
        for r in df.itertuples():
            npc_id = int(r.npc_id)
            where = self.npc_where(npc_id, limit=1)
            price = int(r.price) if not pd.isna(r.price) else self.knowledge.item_price(item_id)
            if npc_id in self.knowledge.npcs.index and where:
                out.append({"npc": self.knowledge.npc_name(npc_id), "npc_id": npc_id, "price": price,
                            "place": where[0]["place"]})
        out.sort(key=lambda r: r["price"])
        return out[:limit]

    def teleports_from(self, npc_id: int, limit: int = LIMIT) -> list[dict]:
        df = self.sql("SELECT name, fee_count, x, y, z FROM teleports WHERE npc_id = ? AND name IS NOT NULL "
                      "AND type = 'NORMAL' ORDER BY fee_count LIMIT ?", [npc_id, limit])
        return [{"to": r.name, "fee": int(r.fee_count)} for r in df.itertuples()]

    def quests_for(self, level: int, limit: int = LIMIT, near: tuple[float, float] | None = None) -> list[dict]:
        df = self.sql("SELECT id, name, min_level, start_npcs, repeatable FROM quests "
                      "WHERE coalesce(min_level, 1) <= ? AND coalesce(min_level, 1) >= ? - 15", [level, level])
        out = []
        for r in df.itertuples():
            start = [int(n) for n in (r.start_npcs if r.start_npcs is not None else [])]
            where = self.npc_where(start[0], near, limit=1) if start else []
            if not where:
                continue  # its start NPC stands nowhere (an event, a removed quest)
            row = {"quest": r.name, "id": int(r.id), "min_level": int(r.min_level or 1),
                   "start_npc": self.knowledge.npc_name(start[0]) if start else "?",
                   "place": where[0]["place"] if where else "?", "repeatable": bool(r.repeatable)}
            if near is not None and where:
                row["distance"] = where[0].get("distance", 0)
            out.append(row)
        out.sort(key=lambda r: (r.get("distance", 0), -r["min_level"]))
        return out[:limit]

    def skills_for(self, class_id: int, level: int, limit: int = LIMIT) -> list[dict]:
        df = self.sql("SELECT name, max(skill_level) AS skill_level, max(get_level) AS get_level, max(sp) AS sp "
                      "FROM skill_trees WHERE class_id = ? AND get_level <= ? AND tree = 'classSkillTree' "
                      "GROUP BY name ORDER BY get_level DESC, name LIMIT ?", [class_id, level, limit])
        return [{"skill": r.name, "level": int(r.skill_level), "from_level": int(r.get_level), "sp": int(r.sp)}
                for r in df.itertuples()]


def _drop_row(r, item: bool = False) -> dict:
    row = {"kind": r.kind, "chance": round(float(r.chance), 3), "amount": [int(r.amount_min), int(r.amount_max)]}
    if r.kind == "drop":
        row["group"] = int(r.grp)
    if item:
        row = {"item": r.item, "item_id": int(r.item_id), **row}
    return row

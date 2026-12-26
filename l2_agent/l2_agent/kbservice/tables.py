"""
The game world's reference tables: the datapack converted to Parquet (``l2_NN/tools/*2parquet.py``), with pandas.

The knowledge service (:mod:`.server`) and the tools (the world map, the village tests, :mod:`l2_agent.kb`) read
them; an agent asks the service (:class:`l2_agent.knowledge.Knowledge`). A territory spawn has no fixed point:
:meth:`KbTables.spawn_points` gives the centre of its polygon, which is where the agent goes to find those monsters.
"""

from __future__ import annotations

import logging
import math
from functools import cached_property
from pathlib import Path

import numpy as np
import pandas as pd

from ..knowledge import DANGER_LEVELS, DANGER_RADIUS, DATA_DIR, FIERCE_BELOW, FIERCE_FLOOR, FIERCE_REACH, Area, Point

#: the way to a place is looked at this often, and so far above and below the straight line
WAY_STEP, WAY_FLOOR = 500.0, 1200.0

log = logging.getLogger(__name__)

#: the columns of the recipes: a data folder made before there was crafting has no such file
RECIPES = ("id", "item_id", "name", "level", "dwarven", "success_rate", "product_id", "product_count", "mp", "hp",
           "ingredients")
#: a peaceful monster so near to an aggressive one is of its company; the way keeps so far from it
COMPANY_NEAR, COMPANY_RANGE = 1000.0, 600.0


class KbTables:
    """Lazy access to the Parquet tables; each table is read on first use (the service's and the tools' side)."""

    _shared: "KbTables | None" = None

    def __init__(self, data_dir: Path | str = DATA_DIR, prefix: str = "l2jc6_"):
        self.data_dir = Path(data_dir)
        self.prefix = prefix

    @classmethod
    def shared(cls) -> "KbTables":
        """The one instance of the process."""
        if cls._shared is None:
            cls._shared = cls()
        return cls._shared

    def preload(self) -> None:
        """Read every table now (before a fork, so the agents share them)."""
        for name in ("npcs", "items", "spawns", "buylists", "teleports", "skill_trees", "trainers", "zones", "quests",
                     "recipes"):
            getattr(self, name)

    def _read(self, name: str) -> pd.DataFrame:
        return pd.read_parquet(self.data_dir / f"{self.prefix}{name}.parquet")

    @cached_property
    def npcs(self) -> pd.DataFrame:
        return self._read("npcs").set_index("id", drop=False)

    @cached_property
    def items(self) -> pd.DataFrame:
        items = self._read("items").set_index("id", drop=False)
        # four items (733, 6593-6595) are listed twice by the datapack's files: one row each, as the server keeps
        return items[~items.index.duplicated(keep="last")]

    @cached_property
    def spawns(self) -> pd.DataFrame:
        spawns = self._read("spawns")
        spawns = spawns[spawns["enabled"]].copy()
        centres = spawns.apply(_spawn_centre, axis=1, result_type="expand")
        spawns[["cx", "cy", "cz"]] = centres
        return spawns

    @cached_property
    def buylists(self) -> pd.DataFrame:
        return self._read("buylists")

    @cached_property
    def teleports(self) -> pd.DataFrame:
        return self._read("teleports")

    @cached_property
    def skill_trees(self) -> pd.DataFrame:
        return self._read("skill_trees")

    @cached_property
    def trainers(self) -> pd.DataFrame:
        return self._read("trainers")

    @cached_property
    def zones(self) -> pd.DataFrame:
        return self._read("zones")

    @cached_property
    def quests(self) -> pd.DataFrame:
        return self._read("quests").set_index("id", drop=False)

    @cached_property
    def recipes(self) -> pd.DataFrame:
        try:
            return self._read("recipes")
        except FileNotFoundError:
            log.warning("No %srecipes.parquet in %s: nobody can craft (l2_NN/tools/recipe_xml2parquet.py)",
                        self.prefix, self.data_dir)
            return pd.DataFrame(columns=list(RECIPES))

    # ------------------------------------------------------------------
    # Names
    # ------------------------------------------------------------------

    def npc_name(self, npc_id: int) -> str:
        return str(self.npcs.at[npc_id, "name"]) if npc_id in self.npcs.index else f"npc {npc_id}"

    def item_name(self, item_id: int) -> str:
        return str(self.items.at[item_id, "name"]) if item_id in self.items.index else f"item {item_id}"

    def item_price(self, item_id: int) -> int:
        """The item's reference price: a merchant buys it for half of it."""
        if item_id not in self.items.index:
            return 0
        price = self.items.at[item_id, "price"]
        return 0 if pd.isna(price) else int(price)

    # ------------------------------------------------------------------
    # Places
    # ------------------------------------------------------------------

    def spawn_points(self, npc_id: int, area: Area | None = None) -> list[Point]:
        """Where ``npc_id`` spawns (the centre of a territory spawn), optionally inside ``area``."""
        rows = self.spawns[self.spawns["npc_id"] == npc_id]
        points = [Point(int(r.cx), int(r.cy), int(r.cz)) for r in rows.itertuples()]
        return [p for p in points if area is None or area.contains(p.x, p.y)]

    @cached_property
    def _threats(self) -> np.ndarray:
        """The spawns of aggressive monsters: x, y, z, range they attack in, level."""
        npcs = self.npcs[self.npcs["is_aggressive"] & self.npcs["type"].isin(("Monster", "RaidBoss", "GrandBoss"))]
        rows = self.spawns[self.spawns["npc_id"].isin(npcs.index)]
        kind = npcs.loc[rows["npc_id"]]
        level = kind["level"].where(kind["type"] == "Monster", 999)  # a raid boss is a match for everybody
        return np.column_stack([rows["cx"], rows["cy"], rows["cz"], kind["aggro_range"], level]).astype(float)

    @cached_property
    def _company(self) -> np.ndarray:
        """
        The spawns of the others that live among aggressive ones, like :attr:`_threats`: they come to the help of their
        clan (the reference has no clans), as the ants of the Ant Nest do. The range is ``COMPANY_RANGE``.
        """
        npcs = self.npcs[~self.npcs["is_aggressive"].astype(bool) & (self.npcs["type"] == "Monster")]
        rows = self.spawns[self.spawns["npc_id"].isin(npcs.index) & self.spawns["cx"].notna()]
        spots = rows[["cx", "cy", "cz"]].to_numpy(float)
        fierce = self._threats[:, :3]
        among = np.zeros(len(spots), bool)
        for i in range(0, len(spots), 500):
            d = spots[i:i + 500, None, :] - fierce[None, :, :]
            among[i:i + 500] = ((np.hypot(d[..., 0], d[..., 1]) < COMPANY_NEAR) & (np.abs(d[..., 2]) < 300)).any(axis=1)
        level = npcs.loc[rows["npc_id"], "level"].to_numpy(float)
        return np.column_stack([spots, np.full(len(spots), COMPANY_RANGE), level])[among]

    def threats(self, a: Point, b: Point, level: int, margin: float = 4000.0, company: bool = False) -> list[tuple]:
        """
        (x, y, z, range) of the aggressive monsters of ``level`` or higher round the way from ``a`` to ``b``;
        ``company``: and of those that live among them.
        """
        t = np.vstack([self._threats, self._company]) if company else self._threats
        near = t[(t[:, 0] >= min(a.x, b.x) - margin) & (t[:, 0] <= max(a.x, b.x) + margin)
                 & (t[:, 1] >= min(a.y, b.y) - margin) & (t[:, 1] <= max(a.y, b.y) + margin) & (t[:, 4] >= level)]
        return [tuple(row[:4]) for row in near]

    def nearest_spawn(self, npc_id: int, x: float, y: float, area: Area | None = None) -> Point | None:
        points = self.spawn_points(npc_id, area)
        return min(points, key=lambda p: p.distance(x, y)) if points else None

    def npcs_in(self, area: Area, types: tuple[str, ...] | None = None) -> pd.DataFrame:
        """The spawns of ``area`` joined with their NPC templates, optionally only some NPC ``types``."""
        spawns = self.spawns[(self.spawns.cx.between(area.x_min, area.x_max)) & (self.spawns.cy.between(area.y_min, area.y_max))]
        joined = spawns.merge(self.npcs[["name", "type", "level", "is_aggressive"]], left_on="npc_id",
                              right_index=True, how="left")
        return joined if types is None else joined[joined["type"].isin(types)]

    def hunting_grounds(self, area: Area, level: int, spread: int = 2, below: int | None = None,
                        above: int | None = None, passive_only: bool = False) -> pd.DataFrame:
        """
        Monster spawns of ``area`` whose level is within ``spread`` of ``level`` (or ``below`` under / ``above`` over
        it; passive ones first), with how many monsters each holds, without those where an aggressive monster above
        the character's level lives near (:meth:`dangerous`): the places to hunt at that level.
        """
        mobs = self.npcs_in(area, ("Monster",))
        lo, hi = level - (spread if below is None else below), level + (spread if above is None else above)
        mobs = mobs[mobs["level"].between(lo, hi)]
        if passive_only:
            mobs = mobs[~mobs["is_aggressive"].astype(bool)]
        safe = [not self.dangerous(x, y, level) for x, y in zip(mobs["cx"], mobs["cy"])]
        mobs = mobs[pd.Series(safe, index=mobs.index, dtype=bool)]  # a plain empty list would select no columns
        return mobs.sort_values(["is_aggressive", "count"], ascending=[True, False])

    @cached_property
    def _aggressive(self) -> pd.DataFrame:
        """Spawn centres of the aggressive monsters with their level."""
        mobs = self.spawns.merge(self.npcs[["type", "level", "is_aggressive"]], left_on="npc_id", right_index=True)
        mobs = mobs[(mobs["type"] == "Monster") & mobs["is_aggressive"].astype(bool) & mobs["cx"].notna()]
        return mobs[["cx", "cy", "cz", "level", "count"]].reset_index(drop=True)

    def dangerous(self, x: float, y: float, level: int, radius: float = DANGER_RADIUS) -> bool:
        """
        An aggressive monster more than ``DANGER_LEVELS`` above ``level`` lives within ``radius``: werewolves of
        level 10-12 by the Stone Golems killed the level 10 humans of quest 152 over 900 times in an evening.
        """
        cx, cy, lv = self._aggressive_arrays
        near = ((cx - x) ** 2 + (cy - y) ** 2) <= radius * radius
        return bool((lv[near] > level + DANGER_LEVELS).any())

    def dangerous_at(self, points: list, level: int, radius: float = DANGER_RADIUS) -> list[bool]:
        """:meth:`dangerous` for each (x, y) of ``points``."""
        return [self.dangerous(float(x), float(y), level, radius) for x, y in points]

    @cached_property
    def _aggressive_arrays(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        a = self._aggressive
        return a["cx"].to_numpy(float), a["cy"].to_numpy(float), a["level"].to_numpy()

    @cached_property
    def _fierce_arrays(self) -> tuple[np.ndarray, np.ndarray]:
        a = self._aggressive
        return a["cz"].to_numpy(float), a["count"].fillna(1).to_numpy(int)

    def fierce_at(self, points: list, level: int) -> list[int]:
        """How many aggressive monsters live around each (x, y, z), without those far under ``level``."""
        cx, cy, lv = self._aggressive_arrays
        cz, count = self._fierce_arrays
        strong = lv >= level - FIERCE_BELOW
        return [int(count[strong & ((cx - x) ** 2 + (cy - y) ** 2 <= FIERCE_REACH ** 2) & (np.abs(cz - z) < FIERCE_FLOOR)].sum())
                for x, y, z in points]

    def fierce_along(self, start: tuple[float, float, float], end: tuple[float, float, float], level: int) -> int:
        """
        The most of :meth:`fierce_at` anywhere on the straight way from ``start`` to ``end``. The ground between them is
        higher or lower than the line, so monsters within ``WAY_FLOOR`` of it count.
        """
        cx, cy, lv = self._aggressive_arrays
        cz, count = self._fierce_arrays
        strong, most = lv >= level - FIERCE_BELOW, 0
        steps = max(int(np.hypot(end[0] - start[0], end[1] - start[1]) // WAY_STEP), 1)
        for i in range(steps + 1):
            x, y, z = (a + (b - a) * i / steps for a, b in zip(start, end))
            near = strong & ((cx - x) ** 2 + (cy - y) ** 2 <= FIERCE_REACH ** 2) & (np.abs(cz - z) < WAY_FLOOR)
            most = max(most, int(count[near].sum()))
        return most

    # ------------------------------------------------------------------
    # Trade and quests
    # ------------------------------------------------------------------

    def buylists_of(self, npc_id: int) -> pd.DataFrame:
        return self.buylists[self.buylists["npc_ids"].apply(lambda ids: npc_id in set(ids))]

    def sellers_of(self, item_id: int, area: Area | None = None) -> list[int]:
        """Merchants (NPC ids) whose lists hold ``item_id``, those with a spawn in ``area`` when given."""
        lists = self.buylists[self.buylists["item_id"] == item_id]
        npc_ids = sorted({int(n) for ids in lists["npc_ids"] for n in ids})
        return [n for n in npc_ids if area is None or self.spawn_points(n, area)]

    def quests_starting_in(self, area: Area, level: int) -> pd.DataFrame:
        """
        Quests whose start NPC stands in ``area`` and whose minimum level is reached. Race and class limits are not
        reliable in the extracted data (a race check may also pick a reward), so the start dialog decides them.
        """
        npc_ids = set(self.npcs_in(area)["npc_id"])
        quests = self.quests[self.quests["start_npcs"].apply(lambda ids: bool(npc_ids & set(ids)))]
        return quests[quests["min_level"].fillna(1) <= level]

    def quest_html(self, quest_id: int, file: str) -> str | None:
        for entry in self.quests.at[quest_id, "htmls"]:
            if entry["file"] == file:
                return entry["html"]
        return None


def _spawn_centre(row) -> tuple[float, float, float]:
    if not pd.isna(row["x"]):
        return float(row["x"]), float(row["y"]), float(row["z"])
    nodes = [n for t in row["territories"] for n in t["nodes"]]
    if not nodes:
        return math.nan, math.nan, math.nan
    zs = [t["min_z"] for t in row["territories"] if t["min_z"] is not None] + \
         [t["max_z"] for t in row["territories"] if t["max_z"] is not None]
    return (sum(n[0] for n in nodes) / len(nodes), sum(n[1] for n in nodes) / len(nodes),
            sum(zs) / len(zs) if zs else math.nan)


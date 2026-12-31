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

from ..knowledge import (DANGER_LEVELS, DANGER_RADIUS, DATA_DIR, FIERCE_BELOW, FIERCE_FLOOR, FIERCE_REACH, HARSH_REACH,
                         PACK_BELOW, PACK_FLOOR, PACK_REACH, Area, Point, too_strong_from)
from . import mob_clans

#: the way to a place is looked at this often, and so far above and below the straight line
WAY_STEP, WAY_FLOOR = 500.0, 1200.0
#: a monster's help range is counted from its edge
COLLISION = 20.0
#: the pack of a spot: so many of a hundred monsters around it bring no bigger one
PACK_SHARE = 75
#: the monsters of a territory are taken to live at spots so far from each other, at most so many of them
SPREAD_STEP, SPREAD_MOST = 500.0, 60

log = logging.getLogger(__name__)

#: the columns of the recipes: a data folder made before there was crafting has no such file
RECIPES = ("id", "item_id", "name", "level", "dwarven", "success_rate", "product_id", "product_count", "mp", "hp",
           "ingredients")
#: a peaceful monster so near to an aggressive one is of its company; the way keeps so far from it
COMPANY_NEAR, COMPANY_RANGE = 2000.0, 600.0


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
    def _threats_spread(self) -> np.ndarray:
        """
        :attr:`_threats` with the monsters of a territory all over its ground, not at its middle only: they walk there. On 70 ways
        that ended in a death (2026-12-31) a way round their ground met a quarter fewer of them.
        """
        npcs = self.npcs[self.npcs["is_aggressive"] & self.npcs["type"].isin(("Monster", "RaidBoss", "GrandBoss"))]
        spawns = self.spawns[self.spawns["npc_id"].isin(npcs.index)]
        rows, known = [], {}
        for (x, y, z, reach, level), territories, fixed in zip(self._threats.tolist(), spawns["territories"], spawns["x"]):
            spots = []
            if fixed != fixed:  # the spawns of one group share the ground
                key = repr([[list(n) for n in t["nodes"]] for t in territories])
                if key not in known:
                    known[key] = _spread(territories)
                spots = known[key]
            rows += [(sx, sy, z, reach, level) for sx, sy in spots] or [(x, y, z, reach, level)]
        return np.unique(np.array(rows, float).reshape(-1, 5), axis=0)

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

    def threats(self, a: Point, b: Point, level: int, margin: float = 4000.0, company: bool = False,
                spread: bool = False) -> list[tuple]:
        """
        (x, y, z, range) of the aggressive monsters of ``level`` or higher round the way from ``a`` to ``b``;
        ``company``: and of those that live among them; ``spread``: those of a territory at spots all over its ground
        (:attr:`_threats_spread`), each spot once.
        """
        t = self._threats_spread if spread else self._threats
        t = np.vstack([t, self._company]) if company else t
        near = t[(t[:, 0] >= min(a.x, b.x) - margin) & (t[:, 0] <= max(a.x, b.x) + margin)
                 & (t[:, 1] >= min(a.y, b.y) - margin) & (t[:, 1] <= max(a.y, b.y) + margin) & (t[:, 4] >= level)]
        return [tuple(row[:4]) for row in (np.unique(near[:, :4], axis=0) if spread else near)]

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
        return mobs[["cx", "cy", "cz", "level", "count", "territories", "x"]].reset_index(drop=True)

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
    def _fierce_arrays(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """
        x, y, z, level and number of the aggressive monsters, by x. Those of a territory are spread over its ground: 2026-12-28 the
        sixteen of a valley 6000 wide all counted at its middle, so a third of it was closed to a party of two and the rest was empty.
        """
        a, rows = self._aggressive, []
        for x, y, z, level, count, territories, fixed in zip(a["cx"], a["cy"], a["cz"], a["level"], a["count"].fillna(1), a["territories"], a["x"]):
            spots = [] if fixed == fixed else _spread(territories)
            rows += [(sx, sy, z, level, count / len(spots)) for sx, sy in spots] or [(x, y, z, level, count)]
        rows.sort()
        cx, cy, cz, level, count = np.array(rows, float).reshape(-1, 5).T
        return cx, cy, cz, level, count

    def _fierce_near(self, x0: float, x1: float, y0: float, y1: float, level: int) -> tuple[np.ndarray, ...]:
        """x, y, z and number of the aggressive monsters not far under ``level`` within :data:`FIERCE_REACH` of a rectangle."""
        cx, cy, cz, lv, count = self._fierce_arrays
        lo, hi = np.searchsorted(cx, (x0 - FIERCE_REACH, x1 + FIERCE_REACH), side="left")
        near = lo + np.flatnonzero((lv[lo:hi] >= level - FIERCE_BELOW) & (cy[lo:hi] >= y0 - FIERCE_REACH) & (cy[lo:hi] <= y1 + FIERCE_REACH))
        return cx[near], cy[near], cz[near], count[near]

    def fierce_at(self, points: list, level: int) -> list[int]:
        """How many aggressive monsters live around each (x, y, z), without those far under ``level``: of a territory the usual number."""
        out = []
        for x, y, z in points:
            cx, cy, cz, count = self._fierce_near(x, x, y, y, level)
            out.append(round(float(count[((cx - x) ** 2 + (cy - y) ** 2 <= FIERCE_REACH ** 2) & (np.abs(cz - z) < FIERCE_FLOOR)].sum())))
        return out

    def fierce_along(self, start: tuple[float, float, float], end: tuple[float, float, float], level: int) -> int:
        """
        The most of :meth:`fierce_at` anywhere on the straight way from ``start`` to ``end``. The ground between them is
        higher or lower than the line, so monsters within ``WAY_FLOOR`` of it count.
        """
        cx, cy, cz, count = self._fierce_near(*sorted((start[0], end[0])), *sorted((start[1], end[1])), level)
        most = 0.0
        for x, y, z in _steps(start, end):
            near = ((cx - x) ** 2 + (cy - y) ** 2 <= FIERCE_REACH ** 2) & (np.abs(cz - z) < WAY_FLOOR)
            most = max(most, float(count[near].sum()))
        return round(most)

    def harsh_ways(self, ways: list, level: int) -> list[bool]:
        """For each straight way ((x, y, z), (x, y, z)): an aggressive monster far above ``level`` stands by it (:func:`..knowledge.too_strong_from`)."""
        x, y, z, lv, _ = self._fierce_arrays
        strong = lv >= too_strong_from(level)
        x, y, z, out = x[strong], y[strong], z[strong], []
        for a, b in ways:
            (ax, ay, az), (bx, by, bz) = a, b
            lo, hi = np.searchsorted(x, (min(ax, bx) - HARSH_REACH, max(ax, bx) + HARSH_REACH))
            dx, dy = bx - ax, by - ay
            along = np.clip(((x[lo:hi] - ax) * dx + (y[lo:hi] - ay) * dy) / ((dx * dx + dy * dy) or 1.0), 0.0, 1.0)
            near = (x[lo:hi] - ax - along * dx) ** 2 + (y[lo:hi] - ay - along * dy) ** 2 <= HARSH_REACH ** 2
            out.append(bool((near & (np.abs(z[lo:hi] - az - along * (bz - az)) < WAY_FLOOR)).any()))
        return out

    @cached_property
    def _packs(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """
        x, y, z and level of every monster spawn, and how many come when one of it is hit: itself and those of its clan
        within its help range, aggressive or not. Of a territory's monsters as many as live on so much of its ground.
        """
        m = self.spawns.merge(self.npcs[["type", "level"]], left_on="npc_id", right_index=True)
        m = m[(m["type"] == "Monster") & m["cx"].notna()].sort_values("cx")
        x, y, z = (m[c].to_numpy(float) for c in ("cx", "cy", "cz"))
        level, count = m["level"].to_numpy(), m["count"].fillna(1).to_numpy(float)
        ground = np.array([_ground(t) if fixed != fixed else 0.0 for t, fixed in zip(m["territories"], m["x"])], float)
        known = mob_clans.load()
        clans = [known.get(int(i), (0, frozenset())) for i in m["npc_id"]]
        size = np.ones(len(m))
        for i, (reach, mine) in enumerate(clans):
            if not mine:
                continue
            reach += COLLISION
            lo, hi = np.searchsorted(x, (x[i] - reach, x[i] + reach))
            near = (y[lo:hi] - y[i]) ** 2 + (x[lo:hi] - x[i]) ** 2 + (z[lo:hi] - z[i]) ** 2 <= reach ** 2
            for j in np.flatnonzero(near & (level[lo:hi] >= level[i] - PACK_BELOW)) + lo:
                if mob_clans.helps(mine, clans[j][1]):
                    share = min(math.pi * reach ** 2 / ground[j], 1.0) if ground[j] else 1.0
                    size[i] += (count[j] - (i == j)) * share
        return x, y, z, level, size

    def _pack(self, x: float, y: float, z: float, level: int, floor: float) -> int:
        px, py, pz, lv, size = self._packs
        lo, hi = np.searchsorted(px, (x - PACK_REACH, x + PACK_REACH))
        near = ((px[lo:hi] - x) ** 2 + (py[lo:hi] - y) ** 2 <= PACK_REACH ** 2) & (np.abs(pz[lo:hi] - z) < floor) \
            & (lv[lo:hi] >= level - PACK_BELOW)
        found = np.sort(size[lo:hi][near])
        if not len(found):
            return 0
        at, part = divmod((len(found) - 1) * PACK_SHARE / 100.0, 1.0)  # np.percentile, without its checks
        i = int(at)
        return int(found[i] + part * (found[min(i + 1, len(found) - 1)] - found[i]) + 0.5)

    def packs_at(self, points: list, level: int) -> list[int]:
        """
        How many monsters come at once for one that is hit, around each (x, y, z): the pack most of them bring at most,
        without those far under ``level``. 0: no monsters there.
        """
        return [self._pack(x, y, z, level, PACK_FLOOR) for x, y, z in points]

    def pack_along(self, start: tuple[float, float, float], end: tuple[float, float, float], level: int) -> int:
        """The most of :meth:`packs_at` on the straight way from ``start`` to ``end`` (see :meth:`fierce_along`)."""
        return max(self._pack(*p, level, WAY_FLOOR) for p in _steps(start, end))

    @cached_property
    def _hp_times(self) -> dict[int, float]:
        """
        Npc id -> how many times the HP of an ordinary monster of its level it has: the HP of the table times what its
        passive skill makes of it ("HP Increase (3x)"), which the offline reference has counted in.
        """
        from l2_client.tools.data import npc_data  # noqa: PLC0415

        npc_data.load_monster_templates()
        out = {}
        for i in self.spawns["npc_id"].unique():
            stats = self.npcs.at[i, "stats"] if i in self.npcs.index and "stats" in self.npcs else None
            plain = float((stats.get("hp") if isinstance(stats, dict) else 0.0) or 0.0)
            template = npc_data.get_monster_template(int(i)) if plain > 0 else None
            out[int(i)] = template.max_hp / plain if template is not None else 1.0
        return out

    @cached_property
    def _tough_arrays(self) -> tuple[np.ndarray, ...]:
        m = self.spawns.merge(self.npcs[["type", "level"]], left_on="npc_id", right_index=True)
        m = m[(m["type"] == "Monster") & m["cx"].notna()]
        return (*(m[c].to_numpy(float) for c in ("cx", "cy", "cz")), m["level"].to_numpy(), m["count"].fillna(1).to_numpy(float),
                np.array([self._hp_times[int(i)] for i in m["npc_id"]], float))

    def tough_at(self, points: list, level: int) -> list[float]:
        """
        How many times the HP of an ordinary monster those around each (x, y, z) have on the average, without those far
        under ``level``; 0: no monsters there. The Slaves of the Wall of Argos have three and four times as much.
        """
        cx, cy, cz, lv, count, times = self._tough_arrays
        strong, out = lv >= level - PACK_BELOW, []
        for x, y, z in points:
            near = strong & ((cx - x) ** 2 + (cy - y) ** 2 <= FIERCE_REACH ** 2) & (np.abs(cz - z) < PACK_FLOOR)
            out.append(round(float(np.average(times[near], weights=count[near])), 1) if near.any() else 0.0)
        return out

    def monsters_near(self, x: float, y: float, z: float, least_level: int, reach: float, floor: float) -> int:
        """How many monsters from ``least_level`` on live within ``reach`` of (x, y) and ``floor`` of its height."""
        cx, cy, cz, lv, count, _ = self._tough_arrays
        near = (lv >= least_level) & ((cx - x) ** 2 + (cy - y) ** 2 <= reach ** 2) & (np.abs(cz - z) < floor)
        return int(count[near].sum())

    # ------------------------------------------------------------------
    # Trade and quests
    # ------------------------------------------------------------------

    def buylists_of(self, npc_id: int) -> pd.DataFrame:
        return self.buylists[self.buylists["npc_ids"].apply(lambda ids: npc_id in set(ids))]

    def sellers_of(self, item_id: int, area: Area | None = None) -> list[int]:
        """
        Merchants (NPC ids) whose lists hold ``item_id`` and who stand somewhere, in ``area`` when given: a "Mr. Cat" of
        the test servers has D-grade shots on his list and stands nowhere.
        """
        lists = self.buylists[self.buylists["item_id"] == item_id]
        npc_ids = sorted({int(n) for ids in lists["npc_ids"] for n in ids})
        return [n for n in npc_ids if self.spawn_points(n, area)]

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


def _steps(start: tuple[float, float, float], end: tuple[float, float, float]) -> list[tuple[float, ...]]:
    """Points on the straight way, ``WAY_STEP`` apart, both ends too."""
    n = max(int(np.hypot(end[0] - start[0], end[1] - start[1]) // WAY_STEP), 1)
    return [tuple(a + (b - a) * i / n for a, b in zip(start, end)) for i in range(n + 1)]


def _ground(territories) -> float:
    """The area of a spawn's polygons."""
    total = 0.0
    for t in territories if territories is not None else ():
        n = [(float(p[0]), float(p[1])) for p in t["nodes"]]
        total += abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(n, n[1:] + n[:1]))) / 2.0
    return total


def _spread(territories) -> list[tuple[float, float]]:
    """Spots evenly over a spawn's polygons, about :data:`SPREAD_STEP` apart, at most some :data:`SPREAD_MOST` of them."""
    step, out = max(SPREAD_STEP, math.sqrt(_ground(territories) / SPREAD_MOST)), []
    for t in territories if territories is not None else ():
        n = np.array([(float(p[0]), float(p[1])) for p in t["nodes"]], float)
        if len(n) < 3:
            continue
        (x0, y0), (x1, y1) = n.min(axis=0), n.max(axis=0)
        x, y = (v.ravel() for v in np.meshgrid(np.arange(x0 + step / 2, x1, step), np.arange(y0 + step / 2, y1, step)))
        inside = np.zeros(len(x), bool)
        for (ax, ay), (bx, by) in zip(n, np.roll(n, -1, axis=0)):
            if ay != by:
                inside ^= ((ay > y) != (by > y)) & (x < (bx - ax) * (y - ay) / (by - ay) + ax)
        out += zip(x[inside].tolist(), y[inside].tolist())
    return out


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


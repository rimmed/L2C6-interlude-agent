"""
The service's answers: every method of the API over the reference tables (:class:`.tables.KbTables`) and the
language model's look-ups (:class:`l2_agent.kb.KB`, :class:`l2_agent.llm.tools.Tools`).

Answers are plain values (lists, dicts, :class:`~l2_agent.knowledge.Point` ...) that :mod:`.codec` carries; a table
becomes a list of row dicts with the columns the agent reads. The reference is read only, so an answer depends on its
arguments alone: the server caches them (:class:`.server.KbServer`).
"""

from __future__ import annotations

import hashlib
import math
from functools import cached_property

import numpy as np
import pandas as pd

from ..knowledge import Area, Point
from .bestiary import Bestiary
from .fields import ITEM_COUNT, ITEM_FLAGS, ITEM_STATS, ITEM_STRINGS, LOCALREF_FORMAT, NPC_COLUMNS, SPAWN_COLUMNS  # noqa: F401
from .tables import KbTables

#: of a character
HIGHEST_LEVEL = 80


def _records(df: pd.DataFrame, columns: tuple[str, ...] | list[str] | None = None) -> list[dict]:
    """Rows as dicts of plain Python values (numpy scalars and arrays as numbers and lists)."""
    if columns is not None:
        df = df[[c for c in columns if c in df.columns]]
    out = []
    for row in df.to_dict("records"):
        out.append({k: _plain(v) for k, v in row.items()})
    return out


def _plain(v):
    if isinstance(v, np.ndarray):
        return [_plain(x) for x in v.tolist()]
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    if isinstance(v, np.generic):
        return v.item()
    return v


class KbStore:
    """The API. A method of :data:`METHODS` takes JSON-like arguments (an area as a list or an :class:`Area`)."""

    def __init__(self, tables: KbTables | None = None):
        self.t = tables or KbTables()
        self.bestiary = Bestiary()
        self._soul_hours: list[int] | None = None
        self._loot = None
        self._costs: dict[tuple[int, ...], dict] = {}
        self._hunting_places: dict[tuple[int, int], list[dict]] = {}

    # -- what the agent keeps locally -------------------------------------------------------------------------------

    @cached_property
    def version(self) -> str:
        """Changes when a Parquet file or a book of the bestiary changes: the clients drop their caches then."""
        h = hashlib.sha256()
        for name in ("npcs", "items", "spawns", "buylists", "teleports", "skill_trees", "trainers", "zones", "quests",
                     "recipes"):
            p = self.t.data_dir / f"{self.t.prefix}{name}.parquet"
            if p.exists():
                st = p.stat()
                h.update(f"{name}:{st.st_size}:{int(st.st_mtime)}".encode())
        h.update(self.bestiary.version().encode())
        return "kb-" + h.hexdigest()[:16]

    def localref(self) -> dict:
        """The item and NPC columns an agent reads every second (:class:`.localref.LocalRef`), by column."""
        if getattr(self, "_localref", None) is None:
            self._localref = self._build_localref()
        return self._localref

    def _build_localref(self) -> dict:
        items, npcs = self.t.items, self.t.npcs

        def column(df, name):  # a column the datapack's conversion did not write: not set anywhere
            return df[name] if name in df.columns else [None] * len(df)

        out_items: dict = {"ids": [int(i) for i in items.index]}
        for c in ITEM_STRINGS:
            out_items[c] = [v if isinstance(v, str) else None for v in column(items, c)]
        out_items["price"] = [math.nan if v is None else float(v) for v in column(items, "price")]
        for c in ITEM_FLAGS:
            out_items[c] = [bool(v) if isinstance(v, (bool, np.bool_)) else None for v in column(items, c)]
        out_items[ITEM_COUNT] = [None if v is None or v != v else int(v) for v in column(items, ITEM_COUNT)]
        stats = [s if isinstance(s, dict) else None for s in column(items, "stats")]
        out_items["has_stats"] = [s is not None for s in stats]
        for c in ITEM_STATS:
            out_items[c] = [math.nan if s is None or s.get(c) is None else float(s[c]) for s in stats]
        out_npcs = {"ids": [int(i) for i in npcs.index], "name": [str(v) for v in npcs["name"]],
                    "type": [v if isinstance(v, str) else None for v in column(npcs, "type")],
                    "level": [int(v) for v in npcs["level"]],
                    "is_aggressive": [bool(v) for v in column(npcs, "is_aggressive")]}
        return {"format": LOCALREF_FORMAT, "version": self.version, "items": out_items, "npcs": out_npcs}

    # -- names (also local) ----------------------------------------------------------------------------------------

    def npc_name(self, npc_id: int) -> str:
        return self.t.npc_name(int(npc_id))

    def item_name(self, item_id: int) -> str:
        return self.t.item_name(int(item_id))

    def item_price(self, item_id: int) -> int:
        return self.t.item_price(int(item_id))

    # -- places ----------------------------------------------------------------------------------------------------

    def spawn_points(self, npc_id: int, area: Area | None = None) -> list[Point]:
        return self.t.spawn_points(int(npc_id), area)

    def nearest_spawn(self, npc_id: int, x: float, y: float, area: Area | None = None) -> Point | None:
        return self.t.nearest_spawn(int(npc_id), x, y, area)

    def threats(self, a: Point, b: Point, level: int, margin: float = 4000.0, company: bool = False,
                spread: bool = False) -> list[tuple]:
        return [tuple(float(v) for v in row) for row in self.t.threats(a, b, level, margin, company, spread)]

    def dangerous(self, x: float, y: float, level: int, radius: float | None = None) -> bool:
        return self.t.dangerous(x, y, level) if radius is None else self.t.dangerous(x, y, level, radius)

    def dangerous_at(self, points: list, level: int, radius: float | None = None) -> list[bool]:
        """:meth:`dangerous` for each (x, y) of ``points``: one request for the spawns of a quest or a hunt."""
        if radius is None:
            return self.t.dangerous_at(points, level)
        return self.t.dangerous_at(points, level, radius)

    def harsh_ways(self, ways: list, level: int) -> list[bool]:
        """Whether monsters far above ``level`` stand by each way ((x, y, z), (x, y, z))."""
        return self.t.harsh_ways(ways, int(level))

    def fierce_at(self, points: list, level: int) -> list[int]:
        """How many aggressive monsters live around each (x, y, z) of ``points``."""
        return self.t.fierce_at(points, int(level))

    def packs_at(self, points: list, level: int) -> list[int]:
        """How many monsters come at once for one that is hit, around each (x, y, z) of ``points``."""
        return self.t.packs_at(points, int(level))

    def tough_at(self, points: list, level: int) -> list[float]:
        """How many times the HP of an ordinary monster those around each (x, y, z) of ``points`` have."""
        return self.t.tough_at(points, int(level))

    def way_to(self, points: list, level: int) -> list[dict]:
        """The gatekeeper's exit next to each point and the monsters between (:func:`l2_agent.kbservice.places.way_to`)."""
        from .places import way_to  # noqa: PLC0415

        return [way_to(self.t, tuple(p), int(level)) for p in points]

    def npcs_in(self, area: Area, types: list[str] | tuple[str, ...] | None = None) -> list[dict]:
        df = self.t.npcs_in(area, tuple(types) if types is not None else None)
        return _records(df, (*SPAWN_COLUMNS, *NPC_COLUMNS))

    def hunting_grounds(self, area: Area, level: int, spread: int = 2, below: int | None = None,
                        above: int | None = None, passive_only: bool = False) -> list[dict]:
        df = self.t.hunting_grounds(area, level, spread, below, above, passive_only)
        return _records(df, (*SPAWN_COLUMNS, *NPC_COLUMNS))

    def hunting_places(self, level: int, limit: int = 12) -> list[dict]:
        """The named places for a party of ``level`` (:func:`l2_agent.kbservice.places.hunting_places`)."""
        from .places import hunting_places  # noqa: PLC0415

        key = int(level), int(limit)
        if key not in self._hunting_places:  # the same for everybody, and a quarter of a second's work
            self._hunting_places[key] = hunting_places(self.t, *key)
        return self._hunting_places[key]

    def find_all_places(self) -> None:
        """
        The hunting places of every level, before the first agent asks: 2026-12-28 the first question of each level held the
        others up, and clients gave up after their two seconds 14 times in an hour.
        """
        for level in range(1, HIGHEST_LEVEL + 1):
            self.hunting_places(level)

    def spawns_of(self, npc_ids: list[int]) -> list[dict]:
        """The spawn rows (centres and counts) of these NPCs."""
        s = self.t.spawns
        return _records(s[s["npc_id"].isin([int(n) for n in npc_ids])], SPAWN_COLUMNS)

    def spot_items(self, x: float, y: float, radius: float | None = None) -> set[int]:
        from ..market.relevance import SPOT_RADIUS, spot_items  # noqa: PLC0415

        return spot_items(self.t.npcs, self.t.spawns, x, y, SPOT_RADIUS if radius is None else radius)

    def givers(self, item_ids: list[int], level_min: int = 0, level_max: int = 100) -> list[dict]:
        """The monsters of these levels that give one of the items (:class:`.loot.Loot`)."""
        return self._all_loot().givers(item_ids, int(level_min), int(level_max))

    def chests(self) -> dict:
        """The treasure chests in the fields (:attr:`.loot.Loot.chests`)."""
        return {str(i): row for i, row in self._all_loot().chests.items()}

    def _all_loot(self):
        if self._loot is None:
            from .loot import Loot  # noqa: PLC0415

            self._loot = Loot(self.t)
        return self._loot

    # -- the dungeons' monsters and the raid bosses (:class:`.bestiary.Bestiary`) ------------------------------------

    def dungeon_places(self) -> list[dict]:
        return self.bestiary.dungeon_places()

    def dungeon_spawns(self, name: str) -> list[dict] | None:
        return self.bestiary.dungeon_spawns(name)

    def dungeon_kind(self, npc_id: int) -> dict | None:
        return self.bestiary.dungeon_kind(npc_id)

    def raid_kind(self, npc_id: int) -> dict | None:
        return self.bestiary.raid_kind(npc_id)

    def raid_boss(self, npc_id: int) -> dict | None:
        return self.bestiary.raid_boss(npc_id)

    def raid_bosses(self, least: int = 1, most: int = 99) -> list[int]:
        return self.bestiary.raid_bosses(int(least), int(most))

    def rift(self) -> dict:
        return self.bestiary.rift()

    def rift_rooms(self, tier: int) -> dict | None:
        return self.bestiary.rift_rooms(tier)

    def rift_loot(self, tier: int) -> list | None:
        return self.bestiary.rift_loot(tier)

    def pets(self) -> dict:
        return self.bestiary.pets()

    def pet_levels(self, npc_id: int) -> list | None:
        return self.bestiary.pet_levels(npc_id)

    def soul_book(self) -> dict:
        """The book with ``hours``: what an hour of hunting brings where each next stage is grown (the last entry: a stage 9 to 10)."""
        from ..market.prices import NPC_BUYS_AT  # noqa: PLC0415
        from ..market.time_cost import TimeCost  # noqa: PLC0415

        if self._soul_hours is None:
            price = self.t.items["price"].to_dict()
            time = TimeCost(self._all_loot().rows(), lambda i: (p if (p := price.get(i)) and p == p else 0.0) * NPC_BUYS_AT)
            self._soul_hours = [round(time.hour(level)) for level in self.bestiary.soul_book()["from_level"]]
        return {**self.bestiary.soul_book(), "hours": self._soul_hours}

    def soul_variants(self, item_id: int) -> list[dict]:
        return self.bestiary.soul_variants(item_id)

    def gear_exchanges(self) -> dict:
        return self.bestiary.gear_exchanges()

    def scroll_sources(self) -> dict:
        return self.bestiary.scroll_sources()

    # -- trade -----------------------------------------------------------------------------------------------------

    def buylists_of(self, npc_id: int) -> list[dict]:
        return _records(self.t.buylists_of(int(npc_id)))

    def buylist_rows(self, item_ids: list[int] | None = None, npc_ids: list[int] | None = None) -> list[dict]:
        """Rows of the merchants' lists holding one of ``item_ids`` and sold by one of ``npc_ids`` (either: any)."""
        b = self.t.buylists
        if item_ids is not None:
            b = b[b["item_id"].isin([int(i) for i in item_ids])]
        if npc_ids is not None:
            wanted = {int(n) for n in npc_ids}
            b = b[b["npc_ids"].apply(lambda ids: bool(wanted & {int(n) for n in ids}))]
        return _records(b)

    def sellers_of(self, item_id: int, area: Area | None = None) -> list[int]:
        return self.t.sellers_of(int(item_id), area)

    def cost_prices(self, unsold: list[int] | None = None) -> dict[int, list]:
        """
        Item id -> what it costs in resources and time: the least, the most and the way (:class:`l2_agent.knowledge.Cost`).
        ``unsold``: what is taken for not sold by any merchant.
        """
        key = tuple(sorted(int(i) for i in unsold or ()))
        if key not in self._costs:
            self._costs[key] = self._work_out_costs(set(key))
        return self._costs[key]

    def _work_out_costs(self, unsold: set[int]) -> dict[int, list]:
        from ..market.cost_price import CostPrice  # noqa: PLC0415
        from ..market.prices import NPC_BUYS_AT, NPC_TAX  # noqa: PLC0415
        from ..market.time_cost import ADENA, TimeCost  # noqa: PLC0415

        t = self.t
        price = {int(i): float(p) for i, p in t.items["price"].items() if p is not None and p == p and p > 0 and int(i) != ADENA}
        stand = {int(n) for n in t.spawns["npc_id"]}
        sold: dict[int, float] = {}
        for row in t.buylists.itertuples():
            item_id = int(row.item_id)
            if item_id in unsold or row.count == row.count and row.count or not stand & {int(n) for n in row.npc_ids}:
                continue  # hidden, a few pieces a day, or a merchant who stands nowhere
            ask = float(row.price) if row.price == row.price and row.price else price.get(item_id, 0.0)
            if ask > 0:
                sold[item_id] = min(sold.get(item_id, math.inf), ask * NPC_TAX)
        gear = t.items[t.items["type"].isin(["Weapon", "Armor"])] if "crystal_count" in t.items.columns else t.items[:0]
        crystals = {int(i): (g, int(n)) for i, g, n in zip(gear.index, gear.get("crystal_type", ()), gear.get("crystal_count", ()))
                    if n is not None and n == n and n > 0}

        kinds = t.items["etcitem_type"] if "etcitem_type" in t.items.columns else {}
        materials = {int(i) for i, kind in kinds.items() if kind == "MATERIAL"}

        def pays(item_id: int) -> float:
            return price.get(item_id, 0.0) * NPC_BUYS_AT

        costs = CostPrice(TimeCost(self._all_loot().rows(), pays), sold, self.recipes(), crystals, materials, pays).table(price)
        return {i: [round(c.least, 3), round(c.most, 3), c.way] for i, c in costs.items()}

    def recipes(self, ids: list[int] | None = None, item_ids: list[int] | None = None,
                products: list[int] | None = None) -> list[dict]:
        """The recipes with one of the numbers, of the recipe items, making one of ``products`` (each: any)."""
        r = self.t.recipes
        for column, wanted in (("id", ids), ("item_id", item_ids), ("product_id", products)):
            if wanted is not None:
                r = r[r[column].isin([int(i) for i in wanted])]
        return _records(r)

    # -- quests ----------------------------------------------------------------------------------------------------

    def quests_starting_in(self, area: Area, level: int) -> list[int]:
        return [int(q) for q in self.t.quests_starting_in(area, level).index]

    def quest(self, quest_id: int) -> dict | None:
        q = self.t.quests
        if int(quest_id) not in q.index:
            return None
        row = q.loc[int(quest_id)]
        return {k: _plain(v) for k, v in row.items() if k != "htmls"}

    def quest_html(self, quest_id: int, file: str) -> str | None:
        return self.t.quest_html(int(quest_id), file)

    # -- skills, teleports -------------------------------------------------------------------------------------------

    def skill_tree(self, class_id: int) -> list[dict]:
        t = self.t.skill_trees
        return _records(t[t["class_id"] == int(class_id)],
                        ("class_id", "skill_id", "skill_level", "get_level", "sp", "learned_by_npc", "items"))

    def trainers(self) -> list[dict]:
        return _records(self.t.trainers)

    def teleports_of(self, npc_id: int) -> list[dict]:
        t = self.t.teleports
        return _records(t[t["npc_id"] == int(npc_id)],
                        ("npc_id", "type", "list_name", "name", "x", "y", "z", "fee_item_id", "fee_count"))

    def gatekeepers(self) -> list:
        """(gatekeeper, where it stands, its ordinary destinations) - :func:`l2_agent.travel.gatekeeper_network`."""
        from ..travel import gatekeeper_network  # noqa: PLC0415

        return gatekeeper_network(self.t)

    def signs_dungeons(self) -> list:
        """The necropolises and catacombs (:class:`l2_agent.signs.catalog.SignsCatalog`)."""
        from ..signs.catalog import SignsCatalog  # noqa: PLC0415

        return SignsCatalog(self.t).dungeons

    # -- the language model's look-ups ---------------------------------------------------------------------------------

    @cached_property
    def tools(self):
        from ..kb import KB  # noqa: PLC0415
        from ..llm.tools import Tools  # noqa: PLC0415

        return Tools(KB(knowledge=self.t))

    def tool(self, name: str, args: dict | str | None = None, ctx: dict | None = None) -> str:
        """One of the model's tools (:meth:`l2_agent.llm.tools.Tools.call`); ``ctx``: its :class:`Context` fields."""
        from ..llm.tools import Context  # noqa: PLC0415

        return self.tools.call(name, args, Context(**ctx) if ctx else None)

    def preload(self) -> None:
        """Read every table and build the derived answers now, before the first agent asks."""
        self.t.preload()
        self.bestiary.preload()
        self.localref()
        self.t._threats  # noqa: B018
        self.t._threats_spread  # noqa: B018
        self.t._company  # noqa: B018
        self.t._aggressive  # noqa: B018
        self.t._packs  # noqa: B018


#: the methods a client may call (``hello`` and ``stats`` are the server's own)
METHODS = frozenset({
    "localref", "npc_name", "item_name", "item_price", "spawn_points", "nearest_spawn", "threats", "dangerous", "dangerous_at",
    "harsh_ways", "fierce_at", "packs_at", "tough_at", "way_to",
    "npcs_in", "hunting_grounds", "hunting_places", "spawns_of", "spot_items", "givers", "buylists_of", "buylist_rows", "sellers_of",
    "quests_starting_in", "quest", "quest_html", "skill_tree", "trainers", "teleports_of", "gatekeepers",
    "signs_dungeons", "tool", "recipes", "cost_prices",
    "dungeon_places", "dungeon_spawns", "dungeon_kind", "raid_kind", "raid_boss", "raid_bosses", "gear_exchanges",
    "scroll_sources", "chests", "rift", "rift_rooms", "rift_loot",
    "pets", "pet_levels", "soul_book", "soul_variants",
})
#: answers not kept in the server's cache (big ones are built once in the store anyway, or vary)
UNCACHED = frozenset({"localref", "tool"})

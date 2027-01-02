"""
The agent's knowledge of the game world: what the datapack says (``l2_NN/tools/*2parquet.py``), asked of the
knowledge service (:mod:`l2_agent.kbservice`), one process a machine for all agents.

:class:`Knowledge` keeps the item and NPC columns the play reads every second here (:class:`~.kbservice.localref.
LocalRef`); spawns, threats, merchants' lists, quests, teleports and skill trees it asks for, cached. When the service
does not answer, an answer is "do not know" (an empty list, ``None``): the agent hunts where it stands and puts off
travel, trade and quests until the service is back (:attr:`Knowledge.available`).

``L2_KB=local`` keeps the tables in the process instead (:class:`~.kbservice.tables.KbTables`: tests, tools, one agent).
A territory spawn has no fixed point: :meth:`Knowledge.spawn_points` gives the centre of its polygon, which is where
the agent goes to find those monsters.
"""

from __future__ import annotations

import logging
import math
import os
import time
from dataclasses import dataclass
from difflib import get_close_matches
from pathlib import Path
from typing import Any, NamedTuple

#: The Parquet files lie in the repository root, next to the ``l2_agent`` project.
DATA_DIR = Path(__file__).resolve().parents[2]
ADENA = 57


class Cost(NamedTuple):
    """
    What a thing costs in resources and the time to get them (:mod:`l2_agent.market.cost_price`). ``least``: what a seller has
    to get for one, ``most``: what a buyer gives at most; ``way``: how it is got cheapest (buy, hunt, craft, break).
    """

    least: float
    most: float
    way: str


@dataclass(frozen=True)
class Point:
    """A spot of the map."""

    x: int
    y: int
    z: int

    def distance(self, x: float, y: float) -> float:
        return math.hypot(self.x - x, self.y - y)


@dataclass(frozen=True)
class Area:
    """A rectangle of the map (x / y) with a name, e.g. a hunting ground or a town."""

    name: str
    x_min: int
    x_max: int
    y_min: int
    y_max: int

    def contains(self, x: float, y: float) -> bool:
        return self.x_min <= x <= self.x_max and self.y_min <= y <= self.y_max

    def away(self, x: float, y: float) -> float:
        """The distance from a spot outside to the rectangle's edge."""
        return math.hypot(max(self.x_min - x, 0.0, x - self.x_max), max(self.y_min - y, 0.0, y - self.y_max))


#: an aggressive monster this many levels above the character within DANGER_RADIUS makes a spot dangerous
DANGER_LEVELS = 1
#: a way is harsh by which aggressive monsters so many levels above the character stand, at levels under HARSH_YOUNG fewer,
#: so near to it
HARSH_LEVELS, HARSH_LEVELS_YOUNG, HARSH_YOUNG, HARSH_REACH = 5, 2, 20, 1000.0
DANGER_RADIUS = 1200.0
#: the aggressive monsters around a spot are those this near to it, on its floor, not more than so many levels under the
#: character's (:mod:`.density`)
FIERCE_REACH, FIERCE_FLOOR, FIERCE_BELOW = 1500.0, 300.0, 4
#: the packs around a spot (monsters that call each other for help) are looked at this near, so far above and below it, down
#: to so many levels under the character's
PACK_REACH, PACK_FLOOR, PACK_BELOW = 900.0, 500.0, 6

#: Talking Island with its village, to the end of the map in the west (Almors stands at x -118618); the test region of
#: the agent.
TALKING_ISLAND = Area("Talking Island", -131072, -60000, 200000, 262000)




log = logging.getLogger(__name__)

#: the soulshots, spiritshots and blessed spiritshots of the grades D to S: no merchant of the default shops has them
GRADED_SHOTS = frozenset((1463, 1464, 1465, 1466, 1467, 2510, 2511, 2512, 2513, 2514, 3948, 3949, 3950, 3951, 3952))
#: crystals, D to S: no merchant has them, no monster drops them
CRYSTAL_IDS = frozenset((1458, 1459, 1460, 1461, 1462))
#: the recipes of the graded shots, as items
SHOT_RECIPES = frozenset((1804, 1805, 1806, 1807, 1808, 3032, 3033, 3034, 3035, 3036, 3953, 3954, 3955, 3956, 3957))


def too_strong_from(level: int) -> int:
    """From this level on a monster is far above a character of ``level``."""
    return level + (HARSH_LEVELS_YOUNG if level < HARSH_YOUNG else HARSH_LEVELS)


def unsold() -> frozenset[int]:
    """
    What the agent takes for not sold by any merchant, whatever the lists say: ``L2_UNSOLD`` holds item ids, or
    ``shots`` for :data:`GRADED_SHOTS` (to play as in the default shops before the server has them).
    """
    out: set[int] = set()
    for word in os.environ.get("L2_UNSOLD", "").replace(",", " ").split():
        out |= GRADED_SHOTS if word == "shots" else {int(word)}
    return frozenset(out)


#: NPCs that a script of the server puts into the world, not its spawn lists: Miss Queen (``custom/MissQueen``)
OF_SCRIPTS = {31760: ((114885, -178092, -832), (45472, 49312, -3072), (10968, 17540, -4572), (-14048, 123184, -3120),
                      (-44979, -113508, -199), (-84119, 243254, -3730), (-82032, 150160, -3127))}

#: how long the agent waits before asking again for the local reference it could not get
REF_RETRY_S = 30.0
#: the language model's answer to a look-up while the service is down
UNAVAILABLE = "The game reference is unavailable right now."


#: the answer to a journey to a place no feet reach
NO_WAY = "no way"


def find_place(name: str, places: list[dict]) -> dict | None:
    """The place of ``places`` meant by ``name`` as a player writes it: exact, or a part of it either way."""
    def plain(text: str) -> str:
        return " ".join(w for w in text.lower().replace("'", "").split() if w not in ("the", "of"))

    want = plain(name)
    if not want:
        return None
    return next((p for p in places if plain(p["place"]) == want), None) \
        or next((p for p in places if want in plain(p["place"]) or plain(p["place"]) in want), None) \
        or next((p for p in places if get_close_matches(want, [plain(p["place"])], 1, 0.8)), None)  # a typo


class _InProcess:
    """The service's store in this process (``L2_KB=local``): the same answers, no socket."""

    available = True

    def __init__(self, store=None):
        if store is None:
            from .kbservice.store import KbStore  # noqa: PLC0415

            store = KbStore()
        self.store = store
        self.addr = "local"

    def call(self, method: str, **args) -> Any:
        return getattr(self.store, method)(**args)

    def stats(self) -> dict:
        return {"local": True}


class Knowledge:
    """
    The world as the agent knows it. Every method answers at once: from what the agent keeps, from the client's cache
    or from the service; while the service is down a method gives its "do not know" (see the module).
    """

    _shared: Knowledge | None = None

    def __init__(self, addr: str | None = None, client=None, store=None):
        """
        ``addr``: ``unix:///path``, ``tcp://host:port`` or ``local`` (default ``L2_KB``); or a ready ``client`` /
        ``store`` (the service's :class:`~.kbservice.store.KbStore` in this process).
        """
        from .kbservice.client import KbClient, KbUnavailable  # noqa: PLC0415

        self._unavailable = KbUnavailable
        #: the questions about the monsters around a spot that the service, an old one, does not know
        self._unknown: set[str] = set()
        addr = addr or os.environ.get("L2_KB")
        if store is not None or (client is None and addr == "local"):
            self.kb = _InProcess(store)
        else:
            self.kb = client or KbClient(addr)
        self._ref = None
        self._ref_at = -REF_RETRY_S
        #: item id -> what it costs (:meth:`cost_price`), when it was asked for
        self._costs: dict[int, list] | None = None
        self._costs_at = -math.inf
        #: what was read of the bestiary, and the version of the reference it is of
        self._read: dict[tuple, Any] = {}
        self._read_of: str | None = None

    @classmethod
    def shared(cls) -> Knowledge:
        """The one instance of the process (one connection, one cache)."""
        if cls._shared is None:
            cls._shared = cls()
        return cls._shared

    @property
    def available(self) -> bool:
        """Whether the service answers (or is due to be tried again): plans that need it wait while not."""
        return self.kb.available

    def _ask(self, default, method: str, **args):
        try:
            return self.kb.call(method, **args)
        except self._unavailable:
            return default() if callable(default) else default

    # -- what the agent keeps --------------------------------------------------------------------------------------

    @property
    def ref(self):
        """The local reference (:class:`~.kbservice.localref.LocalRef`), ``None`` until it could be had."""
        if self._ref is None:
            now = time.monotonic()
            if now - self._ref_at >= REF_RETRY_S:
                self._ref_at = now
                from .kbservice.localref import LocalRef  # noqa: PLC0415

                if isinstance(self.kb, _InProcess):
                    self._ref = LocalRef.of(self.kb.store.localref())
                else:
                    self._ref = LocalRef.fetch(self.kb)
        return self._ref

    def preload(self) -> None:
        """Have the local reference now."""
        _ = self.ref

    def item(self, item_id: int) -> dict | None:
        """The item's row (:meth:`~.kbservice.localref.LocalRef.item`), ``None`` when unknown."""
        ref = self.ref
        return ref.item(item_id) if ref is not None else None

    def npc(self, npc_id: int) -> dict | None:
        """The NPC's ``name``, ``type``, ``level``, ``is_aggressive``; ``None`` when unknown."""
        ref = self.ref
        return ref.npc(npc_id) if ref is not None else None

    def npc_name(self, npc_id: int) -> str:
        row = self.npc(npc_id)
        return str(row["name"]) if row is not None else f"npc {npc_id}"

    def item_name(self, item_id: int) -> str:
        row = self.item(item_id)
        return str(row["name"]) if row is not None and row["name"] is not None else f"item {item_id}"

    def gear_names(self) -> dict[int, str]:
        """The weapons and the armor of a grade that players trade: item id -> name; empty: the reference is not there."""
        ref = self.ref
        return ref.gear_names() if ref is not None else {}

    def item_price(self, item_id: int) -> int:
        """The item's reference price: a merchant buys it for half of it."""
        row = self.item(item_id)
        if row is None:
            return 0
        price = row["price"]
        return 0 if math.isnan(price) else int(price)

    # -- places ----------------------------------------------------------------------------------------------------

    def spawn_points(self, npc_id: int, area: Area | None = None) -> list[Point]:
        """Where ``npc_id`` spawns (the centre of a territory spawn), optionally inside ``area``."""
        if npc_id in OF_SCRIPTS:
            return [Point(*p) for p in OF_SCRIPTS[npc_id] if area is None or area.contains(*p[:2])]
        return self._ask(list, "spawn_points", npc_id=int(npc_id), area=area)

    def nearest_spawn(self, npc_id: int | None, x: float, y: float, area: Area | None = None) -> Point | None:
        if npc_id is None:  # the caller's own search found no NPC, as while the service is away
            return None
        if npc_id in OF_SCRIPTS:
            return min(self.spawn_points(npc_id, area), key=lambda p: p.distance(x, y), default=None)
        return self._ask(None, "nearest_spawn", npc_id=int(npc_id), x=float(x), y=float(y), area=area)

    def threats(self, a: Point, b: Point, level: int, margin: float = 4000.0, company: bool = False,
                spread: bool = False) -> list[tuple]:
        """
        (x, y, z, range) of the aggressive monsters of ``level`` or higher round the way from ``a`` to ``b``;
        ``company``: and of the peaceful ones among them, that help them; ``spread``: those of a territory all over its
        ground, not at its middle only. An old service knows one of these or none.
        """
        wishes = {"company": company, "spread": spread}
        for wish in ({k: True for k, v in wishes.items() if v}, {"company": True} if company and spread else {}):
            if not wish:
                continue
            from .kbservice.client import KbError  # noqa: PLC0415

            try:
                return self._ask(list, "threats", a=a, b=b, level=int(level), margin=float(margin), **wish)
            except KbError as e:
                log.warning("The knowledge service does not know the monsters' %s: %s", " and ".join(wish), e)
        return self._ask(list, "threats", a=a, b=b, level=int(level), margin=float(margin))

    def dangerous(self, x: float, y: float, level: int, radius: float = DANGER_RADIUS) -> bool:
        """An aggressive monster more than ``DANGER_LEVELS`` above ``level`` lives within ``radius``."""
        return self._ask(False, "dangerous", x=float(x), y=float(y), level=int(level), radius=float(radius))

    def dangerous_at(self, points: list[Point], level: int, radius: float = DANGER_RADIUS) -> list[bool]:
        """:meth:`dangerous` for each point, in one request (``False`` for all while the service is down)."""
        if not points:
            return []
        return self._ask(lambda: [False] * len(points), "dangerous_at",
                         points=[(int(p.x), int(p.y)) for p in points], level=int(level), radius=float(radius))

    def harsh_ways(self, ways: list[tuple[Point, Point]], level: int) -> list[bool]:
        """Whether aggressive monsters far above ``level`` stand by each straight way; ``False`` while nobody can tell."""
        if not ways or "harsh_ways" in self._unknown:
            return [False] * len(ways)
        from .kbservice.client import KbError  # noqa: PLC0415

        try:
            return self._ask(lambda: [False] * len(ways), "harsh_ways", level=int(level),
                             ways=[tuple((int(p.x), int(p.y), int(p.z)) for p in way) for way in ways])
        except KbError as e:
            self._unknown.add("harsh_ways")
            log.warning("The knowledge service does not know the harsh ways: %s", e)
            return [False] * len(ways)

    def fierce_at(self, points: list[Point], level: int) -> list[int] | None:
        """
        How many aggressive monsters live around each point (:meth:`.kbservice.tables.KbTables.fierce_at`); ``None``
        while the service is down, or when it is an old one that does not know the question.
        """
        return self._around("fierce_at", points, level)

    def packs_at(self, points: list[Point], level: int) -> list[int] | None:
        """
        How many monsters come at once for one that is hit, around each point
        (:meth:`.kbservice.tables.KbTables.packs_at`); ``None`` as with :meth:`fierce_at`.
        """
        return self._around("packs_at", points, level)

    def tough_at(self, points: list[Point], level: int) -> list[float] | None:
        """
        How many times the HP of an ordinary monster of their level those around each point have
        (:meth:`.kbservice.tables.KbTables.tough_at`); ``None`` as with :meth:`fierce_at`.
        """
        return self._around("tough_at", points, level)

    def way_to(self, point: Point, level: int) -> dict | None:
        """``exit`` of the gatekeeper next to a point, and the monsters on the ``way`` from it; ``None`` as with :meth:`fierce_at`."""
        found = self._around("way_to", [point], level)
        return found[0] if found else None

    def _around(self, question: str, points: list[Point], level: int) -> list[int] | None:
        if not points:
            return []
        if question in self._unknown:
            return None
        from .kbservice.client import KbError, KbUnavailable  # noqa: PLC0415

        try:
            return self.kb.call(question, points=[(int(p.x), int(p.y), int(p.z)) for p in points], level=int(level))
        except KbUnavailable:
            return None
        except KbError as e:
            self._unknown.add(question)
            log.warning("The knowledge service does not count the monsters around a spot (%s): %s", question, e)
            return None

    def npcs_in(self, area: Area, types: tuple[str, ...] | None = None) -> list[dict]:
        """
        The spawns of ``area`` (``npc_id``, ``cx``, ``cy``, ``cz``, ``count``) with the NPC's ``name``, ``type``,
        ``level``, ``is_aggressive``; optionally only some NPC ``types``.
        """
        return self._ask(list, "npcs_in", area=area, types=list(types) if types is not None else None)

    def hunting_grounds(self, area: Area, level: int, spread: int = 2, below: int | None = None,
                        above: int | None = None, passive_only: bool = False) -> list[dict]:
        """The monster spawns to hunt at ``level`` in ``area``, best first (rows as :meth:`npcs_in`)."""
        return self._ask(list, "hunting_grounds", area=area, level=int(level), spread=spread, below=below,
                         above=above, passive_only=passive_only)

    def hunting_places(self, level: int, limit: int = 12) -> list[dict]:
        """The named places (``place``, ``x``, ``y``, ``z``, ``count``, ``crowd``) for a party of ``level``, the
        richest first."""
        return self._ask(list, "hunting_places", level=int(level), limit=int(limit))

    def spawns_of(self, npc_ids: list[int]) -> list[dict]:
        """The spawn rows (``npc_id``, ``cx``, ``cy``, ``cz``, ``count``) of these NPCs."""
        return self._ask(list, "spawns_of", npc_ids=sorted(int(n) for n in npc_ids))

    def spot_items(self, x: float, y: float) -> set[int]:
        """What the monsters around (x, y) drop or give to a spoil."""
        return self._ask(set, "spot_items", x=float(x), y=float(y))

    def givers(self, item_ids: list[int], level_min: int = 0, level_max: int = 100) -> list[dict]:
        """The monsters that give one of the items: ``npc_id``, ``level``, ``item_id``, ``kind`` (drop / spoil),
        ``count`` (pieces a kill, on the average)."""
        return self._ask(list, "givers", item_ids=sorted(int(i) for i in item_ids), level_min=int(level_min),
                         level_max=int(level_max))

    # -- the dungeons' monsters and the raid bosses --------------------------------------------------------------------

    def _look_up(self, make, method: str, **args):
        """An answer of the bestiary made into the agent's own class by ``make`` and kept; ``None``: there is no such
        thing, or the service is down (that is not kept)."""
        self._forget_old()
        key = (method, *args.values())
        if key in self._read:
            return self._read[key]
        if method in self._unknown:
            return None
        from .kbservice.client import KbError  # noqa: PLC0415

        try:
            raw = self.kb.call(method, **args)
        except self._unavailable:
            return None
        except KbError as e:
            self._unknown.add(method)
            log.warning("The knowledge service has no bestiary (%s), it is older than the agent: %s", method, e)
            return None
        self._forget_old()  # the answer may be of a newer reference, the first one always is
        made = self._read[key] = make(raw) if raw is not None else None
        return made

    def _forget_old(self) -> None:
        version = getattr(self.kb, "version", None)
        if version != self._read_of:
            self._read.clear()
            self._read_of = version

    def dungeon_places(self, make) -> tuple:
        """The catacombs and necropolises, each made by ``make`` of its ``name``, ``inside`` and ``box``."""
        return self._look_up(lambda rows: tuple(make(r) for r in rows), "dungeon_places") or ()

    def dungeon_spawns(self, name: str, make) -> tuple:
        """The spawn areas of one of them."""
        return self._look_up(lambda rows: tuple(make(r) for r in rows), "dungeon_spawns", name=name) or ()

    def dungeon_kind(self, npc_id: int, make):
        """How strong a monster of the dungeons is."""
        return self._look_up(make, "dungeon_kind", npc_id=int(npc_id))

    def raid_kind(self, npc_id: int, make):
        """How strong a raid boss or its guard is."""
        return self._look_up(make, "raid_kind", npc_id=int(npc_id))

    def raid_boss(self, npc_id: int, make):
        """All about one raid boss."""
        return self._look_up(make, "raid_boss", npc_id=int(npc_id))

    def raid_bosses(self, least: int = 1, most: int = 99) -> list[int]:
        """The ids of the raid bosses of these levels, the lowest first."""
        return self._look_up(list, "raid_bosses", least=int(least), most=int(most)) or []

    def rift(self, make):
        """The Dimensional Rift as a whole: the waiting room, the times of a trip, the tiers."""
        return self._look_up(make, "rift")

    def rift_rooms(self, tier: int, make):
        """The rooms of one tier and the monsters in them."""
        return self._look_up(make, "rift_rooms", tier=int(tier))

    def rift_loot(self, tier: int, make):
        """What the monsters of one tier drop and give when spoiled."""
        return self._look_up(make, "rift_loot", tier=int(tier))

    def pets(self, make):
        """Every kind of pet and what it eats."""
        return self._look_up(make, "pets")

    def pet_levels(self, npc_id: int, make):
        """What one kind needs and is, level by level."""
        return self._look_up(make, "pet_levels", npc_id=int(npc_id))

    def soul_book(self, make):
        """What there is to know of soul crystals: their ids, the monsters, the smiths, made by ``make``."""
        return self._look_up(make, "soul_book")

    def soul_variants(self, item_id: int, make) -> tuple:
        """The special abilities a weapon can get (for one that has one: that one), each made by ``make``."""
        return self._look_up(lambda rows: tuple(make(r) for r in rows), "soul_variants", item_id=int(item_id)) or ()

    def gear_exchanges(self, make):
        """What the merchants of the first towns exchange, made by ``make`` of ``npcs`` and ``offers`` ([given, adena, got])."""
        return self._look_up(make, "gear_exchanges")

    def scroll_sources(self, make):
        """The quests whose tokens are traded for scrolls, made by ``make`` of the table."""
        return self._look_up(make, "scroll_sources")

    def chests(self, make):
        """The treasure chests in the fields and what they hold, made by ``make``."""
        return self._look_up(make, "chests")

    # -- trade, quests, skills, teleports ----------------------------------------------------------------------------

    def buylists_of(self, npc_id: int) -> list[dict]:
        """The rows of the merchant's lists: ``list_id``, ``item_id``, ``price``, ``count``, ``npc_ids``."""
        return self._sold(self._ask(list, "buylists_of", npc_id=int(npc_id)))

    def buylist_rows(self, item_ids: list[int] | None = None, npc_ids: list[int] | None = None) -> list[dict]:
        return self._sold(self._ask(list, "buylist_rows", item_ids=sorted(item_ids) if item_ids is not None else None,
                                    npc_ids=sorted(npc_ids) if npc_ids is not None else None))

    @staticmethod
    def _sold(rows: list[dict]) -> list[dict]:
        hidden = unsold()
        return [row for row in rows if int(row["item_id"]) not in hidden] if hidden else rows

    def sellers_of(self, item_id: int, area: Area | None = None) -> list[int]:
        """Merchants (NPC ids) whose lists hold ``item_id``, those with a spawn in ``area`` when given."""
        if int(item_id) in unsold():
            return []
        return self._ask(list, "sellers_of", item_id=int(item_id), area=area)

    def cost_price(self, item_id: int) -> Cost | None:
        """
        What a thing costs in resources and the time to get them; ``None``: nobody can tell (a reward, a rare drop), the service
        does not know, or ``L2_COST_PRICES=0`` (the prices before 2026-12-31, to compare).
        """
        if self._costs is None:
            if os.environ.get("L2_COST_PRICES", "1") == "0" or time.monotonic() - self._costs_at < REF_RETRY_S:
                return None
            self._costs_at = time.monotonic()
            self._costs = self._ask(dict, "cost_prices", unsold=sorted(unsold())) or None
        row = self._costs.get(int(item_id)) if self._costs is not None else None
        return Cost(*row) if row is not None else None

    def recipes(self, ids: list[int] | None = None, item_ids: list[int] | None = None,
                products: list[int] | None = None) -> list[dict]:
        """
        The recipes (``id``, ``item_id``, ``level``, ``dwarven``, ``product_id``, ``product_count``, ``mp``,
        ``ingredients`` ...) by number, by the recipe's item or by what they make; no argument: all of them.
        """
        return self._ask(list, "recipes", **{k: sorted(int(i) for i in v) if v is not None else None for k, v in
                                             (("ids", ids), ("item_ids", item_ids), ("products", products))})

    def quests_starting_in(self, area: Area, level: int) -> list[int]:
        """Ids of the quests whose start NPC stands in ``area`` and whose minimum level is reached."""
        return self._ask(list, "quests_starting_in", area=area, level=int(level))

    def quest(self, quest_id: int) -> dict | None:
        """The quest's row (``name``, ``min_level``, ``start_npcs`` ...; no dialogs), ``None`` when unknown."""
        return self._ask(None, "quest", quest_id=int(quest_id))

    def quest_html(self, quest_id: int, file: str) -> str | None:
        return self._ask(None, "quest_html", quest_id=int(quest_id), file=file)

    def skill_tree(self, class_id: int) -> list[dict]:
        """The class's rows of the skill trees: ``skill_id``, ``skill_level``, ``get_level``, ``sp``, ``items`` ..."""
        return self._ask(list, "skill_tree", class_id=int(class_id))

    def trainers(self) -> list[dict]:
        return self._ask(list, "trainers")

    def teleports_of(self, npc_id: int) -> list[dict]:
        return self._ask(list, "teleports_of", npc_id=int(npc_id))

    def gatekeepers(self) -> list:
        """The gatekeepers' network (:func:`l2_agent.travel.gatekeeper_network`)."""
        return self._ask(list, "gatekeepers")

    def signs_dungeons(self) -> list:
        """The Seven Signs dungeons (:class:`l2_agent.signs.catalog.Dungeon`)."""
        return self._ask(list, "signs_dungeons")

    def tool(self, name: str, args: dict | str | None = None, ctx: dict | None = None) -> str:
        """A look-up of the language model (:meth:`l2_agent.llm.tools.Tools.call`)."""
        return self._ask(UNAVAILABLE, "tool", name=name, args=args, ctx=ctx)

    def stats(self) -> dict:
        return self.kb.stats()

    @property
    def tables(self):
        """
        The reference tables in this process (:class:`~.kbservice.tables.KbTables`), for the tools and tests that
        read whole tables (exploration, the village tests): never in the play.
        """
        if isinstance(self.kb, _InProcess):
            return self.kb.store.t
        from .kbservice.tables import KbTables  # noqa: PLC0415

        return KbTables.shared()

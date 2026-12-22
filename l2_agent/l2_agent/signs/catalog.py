"""
What a player of the Seven Signs knows by heart: the priests of the towns, the stones and what they are worth, the
necropolises and catacombs (where they lie, how deep, which monsters, which gatekeepers) and where the Mammon
merchants stand.

The underground places are read from the datapack (``l2jc6_spawns``, ``l2jc6_teleports``, ``l2jc6_zones``):

* the monsters of ``Catacombs/<Name>.xml`` make the place, its area and its levels;
* the Gatekeeper Ziggurat whose teleport lands among them lets the character in (``necro`` / ``cata`` link), the one
  standing among them lets it out (``exit``);
* the way down from the surface is under water: the pool ``<Name> Smooth Entrance``, a shaft below it and a tunnel at
  its bottom that comes up in the hall of the entrance gatekeeper. Nothing of that way is in the geodata.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from ..knowledge import Area, Knowledge, Point

if TYPE_CHECKING:
    from ..kbservice.tables import KbTables

# -- the cabals, seals and periods (SevenSigns.java) ---------------------------------------------------------------
NULL, DUSK, DAWN = 0, 1, 2
CABALS = {DUSK: "dusk", DAWN: "dawn"}
AVARICE, GNOSIS, STRIFE = 1, 2, 3
SEALS = {AVARICE: "Avarice", GNOSIS: "Gnosis", STRIFE: "Strife"}
RECRUITING, COMPETITION, RESULTS, VALIDATION = 0, 1, 2, 3
PERIODS = {RECRUITING: "recruiting", COMPETITION: "competition", RESULTS: "results", VALIDATION: "validation"}

# -- items -----------------------------------------------------------------------------------------------------------
ADENA, ANCIENT_ADENA = 57, 5575
BLUE_STONE, GREEN_STONE, RED_STONE = 6360, 6361, 6362
#: a stone's worth in Ancient Adena (the same in contribution points)
STONE_VALUE = {BLUE_STONE: 3, GREEN_STONE: 5, RED_STONE: 10}
#: the number of a stone in the priest's links ("SevenSigns 6 1" contributes blue ones)
STONE_LINK = {BLUE_STONE: 1, GREEN_STONE: 2, RED_STONE: 3}
#: Lord of Manor's Certificate of Approval: Dawn for nothing (SevenSignsManorsAgreementId)
CERTIFICATE = 6388
#: what joining Dawn costs without a certificate (SevenSignsJoinDawnFee)
DAWN_FEE = 50000
RECORD_OF_SEVEN_SIGNS = 5707
ANCIENT_SCROLL, BLANK_SCROLL = 5902, 5965
SIGNS_ITEMS = {ANCIENT_ADENA, BLUE_STONE, GREEN_STONE, RED_STONE, CERTIFICATE, RECORD_OF_SEVEN_SIGNS, ANCIENT_SCROLL}

# -- NPCs ------------------------------------------------------------------------------------------------------------
DAWN_PRIESTS = (31078, 31079, 31080, 31081, 31082, 31083, 31084, 31168, 31692, 31694, 31997)
DUSK_PRIESTS = (31085, 31086, 31087, 31088, 31089, 31090, 31091, 31169, 31693, 31695, 31998)
BLACK_MARKETEER = 31092
MAMMON_MERCHANT, MAMMON_BLACKSMITH = 31113, 31126
#: the Gatekeepers Ziggurat that let a character in (``necro`` / ``cata``) and out (``exit``)
ENTRANCE_KEEPERS = (*range(31095, 31103), *range(31114, 31120))
EXIT_KEEPERS = (*range(31103, 31111), *range(31120, 31126))
#: where the Mammon merchants turn up (random_spawn_loc groups 11 and 12): necropolises / catacombs
MAMMON_SPOTS = {
    MAMMON_MERCHANT: (Point(-52172, 78884, -4741), Point(-41350, 209876, -5087), Point(-21657, 77164, -5173),
                      Point(45029, 123802, -5413), Point(83175, 208998, -5439), Point(111337, 173804, -5439),
                      Point(118343, 132578, -4831), Point(172373, -17833, -4901)),
    MAMMON_BLACKSMITH: (Point(-19360, 13278, -4901), Point(-53131, -250502, -7909), Point(46303, 170091, -4981),
                        Point(-20485, -251008, -8165), Point(12669, -248698, -9581), Point(140519, 79464, -5429)),
}
#: the multisells of the Mammon NPCs (their dialogs' links)
MERCHANT_SHOP, BLACKSMITH_SHOP, MARKETEER_SHOP = 311132501, 311262509, 310922002

#: the place an underground water zone must at least be tall to be a shaft, and at most to be a tunnel
SHAFT_HEIGHT, TUNNEL_HEIGHT = 1500, 800
#: the hall of the entrance gatekeeper lies this far past the end of the tunnel at most
HALL_REACH = 1500


def cabal_name(cabal: int) -> str:
    return CABALS.get(cabal, "none")


@dataclass(frozen=True)
class Box:
    """A water zone: its rectangle and heights."""

    x0: int
    x1: int
    y0: int
    y1: int
    z0: int
    z1: int

    @property
    def centre(self) -> tuple[int, int]:
        return (self.x0 + self.x1) // 2, (self.y0 + self.y1) // 2

    def touches(self, other: "Box", gap: int = 64) -> bool:
        return self.x0 - gap <= other.x1 and other.x0 - gap <= self.x1 and self.y0 - gap <= other.y1 \
            and other.y0 - gap <= self.y1


@dataclass(frozen=True)
class Dungeon:
    """A necropolis or a catacomb."""

    name: str
    #: ``necro`` or ``cata``: the gatekeeper's link and the seal that opens it in the seal validation period
    kind: str
    entrance_keeper: int
    exit_keeper: int
    #: where the entrance gatekeeper stands (in the hall at the end of the dive)
    hall: Point
    #: where its teleport puts the character: the first spot inside
    inside: Point
    area: Area
    levels: tuple[int, int, int]
    #: the dive: the pool on the surface, the shaft below it, the tunnel to the hall
    pool: Point
    shaft: Box
    tunnel: Box
    #: the pool's water zone: the dive begins on its floor, where the character already swims
    basin: Box | None = None

    @property
    def seal(self) -> int:
        return AVARICE if self.kind == "necro" else GNOSIS

    @property
    def title(self) -> str:
        """``NecropolisOfSacrifice`` -> ``Necropolis Of Sacrifice``."""
        return "".join(" " + c if c.isupper() and i else c for i, c in enumerate(self.name))

    def contains(self, x: float, y: float) -> bool:
        return self.area.contains(x, y)


class SignsCatalog:
    """The places and NPCs of the Seven Signs, read once from the knowledge."""

    def __init__(self, knowledge: Knowledge | KbTables):
        self.k = knowledge
        self._dungeons: list[Dungeon] | None = None

    @property
    def dungeons(self) -> list[Dungeon]:
        """From the knowledge service (built there once), or built from the tables (the service's side)."""
        if self._dungeons is None:
            if hasattr(self.k, "signs_dungeons"):
                found = self.k.signs_dungeons()
                if found:  # none while the service is down: asked again later
                    self._dungeons = found
                return found
            self._dungeons = self._build()
        return self._dungeons

    def _build(self) -> list[Dungeon]:
        k = self.k
        sp, tp = k.spawns, k.teleports
        mobs = sp[sp["file"].astype(str).str.startswith("Catacombs/")].merge(
            k.npcs[["level", "type"]], left_on="npc_id", right_index=True)
        mobs = mobs[mobs["type"] == "Monster"]
        water = self._water()
        out = []
        for file, rows in mobs.groupby("file"):
            area = Area(file, int(rows.cx.min()) - 600, int(rows.cx.max()) + 600, int(rows.cy.min()) - 600,
                        int(rows.cy.max()) + 600)
            entrance = exit_ = None
            for npc_id in ENTRANCE_KEEPERS:
                dest = tp[tp["npc_id"] == npc_id]
                if len(dest) and _near(area, dest.iloc[0].x, dest.iloc[0].y):
                    entrance = (npc_id, Point(int(dest.iloc[0].x), int(dest.iloc[0].y), int(dest.iloc[0].z)))
            for npc_id in EXIT_KEEPERS:
                if any(_near(area, p.x, p.y) for p in k.spawn_points(npc_id)):
                    exit_ = npc_id
            if entrance is None or exit_ is None:
                continue
            hall = k.spawn_points(entrance[0])[0]
            dive = self._dive(hall, water)
            if dive is None:
                continue
            levels = (int(rows.level.min()), int(rows.level.median()), int(rows.level.max()))
            name = str(file).split("/")[-1].removesuffix(".xml")
            out.append(Dungeon(name, "necro" if entrance[0] <= 31102 else "cata", entrance[0], exit_, hall, entrance[1],
                               area, levels, *dive))
        return out

    def _water(self) -> list[tuple[str, Box]]:
        z = self.k.zones
        out = []
        for r in z[z["type"] == "WaterZone"].itertuples():
            nodes = np.array([[p["x"], p["y"]] if isinstance(p, dict) else list(p) for p in r.nodes], dtype=float)
            if not len(nodes):
                continue
            out.append((str(r.name), Box(int(nodes[:, 0].min()), int(nodes[:, 0].max()), int(nodes[:, 1].min()),
                                         int(nodes[:, 1].max()), int(r.min_z), int(r.max_z))))
        return out

    @staticmethod
    def _dive(hall: Point, water: list[tuple[str, Box]]) -> tuple[Point, Box, Box, Box] | None:
        """The pool, shaft and tunnel that lead down to ``hall``."""
        pools = [b for name, b in water if name.endswith("Smooth Entrance")]
        deep = [b for _, b in water if b.z0 < hall.z - 200 and b.z1 > hall.z - 900 and _gap(b, hall.x, hall.y) < HALL_REACH]
        for tunnel in sorted(deep, key=lambda b: (b.z1 - b.z0 > TUNNEL_HEIGHT, _gap(b, hall.x, hall.y))):
            shafts = [b for _, b in water if b != tunnel and b.z1 - b.z0 >= SHAFT_HEIGHT and b.touches(tunnel)
                      and abs(b.z0 - tunnel.z0) < 100 and any(p.touches(b) for p in pools)]
            for shaft in shafts:
                pool = next(p for p in pools if p.touches(shaft))
                # the part of the pool over the shaft: there the way goes down
                x = (max(pool.x0, shaft.x0) + min(pool.x1, shaft.x1)) // 2
                y = (max(pool.y0, shaft.y0) + min(pool.y1, shaft.y1)) // 2
                return Point(x, y, pool.z1), shaft, tunnel, pool
        return None

    # -- lookups ---------------------------------------------------------------------------------------------------

    def dungeon_at(self, x: float, y: float) -> Dungeon | None:
        """The dungeon the spot lies in (its monsters' area)."""
        return next((d for d in self.dungeons if d.contains(x, y)), None)

    def dungeon_of_keeper(self, npc_id: int) -> Dungeon | None:
        return next((d for d in self.dungeons if npc_id in (d.entrance_keeper, d.exit_keeper)), None)

    def in_hall(self, x: float, y: float, z: float) -> Dungeon | None:
        """The dungeon whose entrance hall (around its gatekeeper, under the surface) the spot is in."""
        return next((d for d in self.dungeons if math.hypot(d.hall.x - x, d.hall.y - y) < HALL_REACH
                     and abs(d.hall.z - z) < 400), None)

    def fitting(self, level: int, kinds: tuple[str, ...] = ("necro", "cata")) -> list[Dungeon]:
        """The dungeons whose monsters suit ``level``, the best fit first."""
        fit = [d for d in self.dungeons if d.kind in kinds and d.levels[0] - 6 <= level <= d.levels[2] + 4]
        return sorted(fit, key=lambda d: abs(d.levels[1] - level))

    def priests(self, cabal: int) -> tuple[int, ...]:
        return DAWN_PRIESTS if cabal == DAWN else DUSK_PRIESTS


def _gap(box: Box, x: float, y: float) -> float:
    return math.hypot(max(box.x0 - x, 0.0, x - box.x1), max(box.y0 - y, 0.0, y - box.y1))


def _near(area: Area, x: float, y: float, margin: float = 2000.0) -> bool:
    return area.x_min - margin <= x <= area.x_max + margin and area.y_min - margin <= y <= area.y_max + margin

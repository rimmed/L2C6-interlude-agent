"""
The Dimensional Rift as the datapack has it: six tiers of nine rooms, what stands in them, what it gives and what the entry
costs. The knowledge service holds it (:class:`..kbservice.bestiary.Bestiary`), an agent keeps the tier it asked for.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..knowledge import Knowledge, Point
from ..raid.book import Drop
from ..rooms.table import Mob

#: the item every member pays with
FRAGMENT = 7079


@dataclass(frozen=True)
class Wave:
    """Monsters of one kind in a room; each comes back so many seconds after its corpse is gone."""

    kind: Mob
    count: int
    back_s: int


@dataclass(frozen=True)
class Room:
    """One of the nine rooms of a tier."""

    number: int
    #: x, x, y, y, z, z
    box: tuple[int, int, int, int, int, int]
    #: where the party is put in
    at: Point
    #: the npc id of the guardian who changes the room or lets the party out, and where it stands
    guardian: int
    guardian_at: Point
    boss: bool
    waves: tuple[Wave, ...]
    #: chests: npc id, how many
    chests: tuple[tuple[int, int], ...]

    def holds(self, x: float, y: float, z: float) -> bool:
        a, b, c, d, e, f = self.box
        return a <= x <= b and c <= y <= d and e <= z <= f

    @property
    def monsters(self) -> int:
        return sum(w.count for w in self.waves)


@dataclass(frozen=True)
class Tier:
    """One of the six parts of the Rift."""

    number: int
    name: str
    #: fragments each member pays
    fragments: int
    #: the Rift Post who lets the party in, and where it stands
    post: int
    post_at: Point
    #: the npc id of its raid boss
    boss: int
    #: whom it suits: nobody weaker, and nobody whom the boss would curse
    levels: tuple[int, int]


@dataclass(frozen=True)
class Trip:
    """The server's rules for one."""

    least_party: int
    rooms: int
    #: seconds in a room, at the least and at the most; so many times longer with the boss
    stay: tuple[int, int]
    boss_stay: float
    #: seconds until the monsters are there
    spawn_after: float


@dataclass(frozen=True)
class Loot:
    """What one monster gives."""

    drops: tuple[Drop, ...]
    spoil: tuple[Drop, ...]


@dataclass(frozen=True)
class _Rift:
    waiting: Point
    box: tuple[int, int, int, int, int, int]
    trip: Trip
    tiers: tuple[Tier, ...]


def _rift(r: dict) -> _Rift:
    t = r["trip"]
    tiers = tuple(Tier(i["tier"], i["name"], i["fragments"], i["post"], Point(*i["post_at"]), i["boss"], tuple(i["levels"]))
                  for i in r["tiers"])
    return _Rift(Point(*r["waiting"]["at"]), tuple(r["waiting"]["box"]),
                 Trip(t["least_party"], t["rooms"], tuple(t["stay"]), t["boss_stay"], t["spawn_after"]), tiers)


def _rooms(r: dict) -> tuple[Room, ...]:
    kinds, chests = {i: Mob(i, **k) for i, k in r["kinds"]}, set(r["chests"])
    return tuple(Room(room["room"], tuple(room["box"]), Point(*room["at"]), room["guardian"], Point(*room["guardian_at"]), room["boss"],
                      tuple(Wave(kinds[i], n, back) for i, n, back in room["npcs"] if i not in chests),
                      tuple((i, n) for i, n, _ in room["npcs"] if i in chests)) for room in r["rooms"])


def _loot(rows: list) -> dict[int, Loot]:
    return {i: Loot(tuple(Drop(item, group / 100 * within / 100, (least + most) / 2)
                          for group, items in of["drop"] for item, within, least, most in items),
                    tuple(Drop(item, chance / 100, (least + most) / 2) for item, chance, least, most in of["spoil"]))
            for i, of in rows}


class RiftBook:
    """Answers about the Rift; empty ones while the knowledge service is down."""

    def __init__(self, knowledge: Knowledge | None = None):
        self._knowledge = knowledge

    @property
    def knowledge(self) -> Knowledge:
        return self._knowledge or Knowledge.shared()

    @property
    def _all(self) -> _Rift | None:
        return self.knowledge.rift(_rift)

    @property
    def tiers(self) -> tuple[Tier, ...]:
        return self._all.tiers if self._all else ()

    @property
    def trip(self) -> Trip | None:
        return self._all.trip if self._all else None

    @property
    def waiting(self) -> Point | None:
        """The waiting room, where the Rift Posts stand."""
        return self._all.waiting if self._all else None

    def waits(self, x: float, y: float, z: float) -> bool:
        """Whether the place is in the waiting room: the server lets in only a party that is there as a whole."""
        if not self._all:
            return False
        a, b, c, d, e, f = self._all.box
        return a <= x <= b and c <= y <= d and e <= z <= f

    def tier(self, level: int) -> Tier | None:
        """The one that suits a character of this level; ``None``: too low, or between two of them."""
        return next((t for t in self.tiers if t.levels[0] <= level <= t.levels[1]), None)

    def rooms(self, tier: int) -> tuple[Room, ...]:
        return self.knowledge.rift_rooms(tier, _rooms) or ()

    def room_at(self, tier: int, x: float, y: float, z: float) -> Room | None:
        return next((r for r in self.rooms(tier) if r.holds(x, y, z)), None)

    def loot(self, tier: int) -> dict[int, Loot]:
        """Npc id -> what it gives, at the datapack's own rates."""
        return self.knowledge.rift_loot(tier, _loot) or {}

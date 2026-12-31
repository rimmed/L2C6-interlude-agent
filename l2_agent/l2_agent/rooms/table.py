"""
The catacombs and necropolises as the datapack has them: the spawn areas, the monsters and how strong they are. The
knowledge service holds them (:class:`..kbservice.bestiary.Bestiary`); an agent keeps the outlines of the dungeons and the
kinds it has met.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..knowledge import Knowledge, Point


@dataclass(frozen=True)
class Mob:
    """A kind of monster: the numbers the server counts a blow with."""

    npc_id: int
    name: str
    level: int
    hp: int
    patk: int
    pdef: int
    #: attack speed: a blow each 500 / speed seconds
    speed: int
    #: it attacks whoever it sees this near (0: it does not)
    aggro: int
    #: its kind within this distance helps it
    help: int
    #: what stands against spells
    mdef: int = 0
    #: how hard it is to hit, 0: not known (the raid bosses only: some evade half of the blows)
    evasion: int = 0


@dataclass(frozen=True)
class Spawn:
    """A spawn area: its outline, floor and monsters."""

    poly: tuple[tuple[int, int], ...]
    z: int
    npcs: tuple[tuple[int, int], ...]
    #: a dead monster is back after this many seconds, more or less so many
    respawn: tuple[int, int]

    @property
    def count(self) -> int:
        return sum(n for _, n in self.npcs)

    @property
    def middle(self) -> Point:
        return Point(sum(x for x, _ in self.poly) // len(self.poly), sum(y for _, y in self.poly) // len(self.poly), self.z)


@dataclass(frozen=True)
class Dungeon:
    name: str
    #: where the gatekeeper puts a character in
    inside: Point
    #: the box around it: x, x, y, y, z, z
    box: tuple[int, int, int, int, int, int]

    @property
    def spawns(self) -> tuple[Spawn, ...]:
        """Empty while the knowledge service is down."""
        return Knowledge.shared().dungeon_spawns(self.name, _spawn)

    def contains(self, x: float, y: float, z: float) -> bool:
        x0, x1, y0, y1, z0, z1 = self.box
        return x0 <= x <= x1 and y0 <= y <= y1 and z0 <= z <= z1


def _spawn(s: dict) -> Spawn:
    return Spawn(tuple(map(tuple, s["poly"])), sum(s["z"]) // 2, tuple(map(tuple, s["npcs"])), tuple(s["respawn"]))


def _dungeon(d: dict) -> Dungeon:
    return Dungeon(d["name"], Point(*d["inside"]), tuple(d["box"]))


def dungeons() -> dict[str, Dungeon]:
    return {d.name: d for d in Knowledge.shared().dungeon_places(_dungeon)}


def mob(npc_id: int | None) -> Mob | None:
    return Knowledge.shared().dungeon_kind(npc_id, lambda m: Mob(npc_id, **m)) if npc_id else None


def dungeon_at(x: float, y: float, z: float) -> Dungeon | None:
    """The catacomb or necropolis a place lies in: the rules of the rooms hold there only."""
    return next((d for d in Knowledge.shared().dungeon_places(_dungeon) if d.contains(x, y, z)), None)

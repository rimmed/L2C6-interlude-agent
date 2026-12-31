"""
The catacombs and necropolises as the datapack has them: the spawn areas, the monsters and how strong they are
(``dungeons.json``, written by ``geo.dungeons``). Small enough to be read without the knowledge service.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ..knowledge import Point

FILE = Path(__file__).with_name("dungeons.json")
#: the walls lie this much farther out than the spawn areas, the floor this much above and below their heights
EDGE, EDGE_Z = 800, 300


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
    spawns: tuple[Spawn, ...]
    #: where the gatekeeper puts a character in
    inside: Point
    #: the box around it: x, x, y, y, z, z
    box: tuple[int, int, int, int, int, int]

    def contains(self, x: float, y: float, z: float) -> bool:
        x0, x1, y0, y1, z0, z1 = self.box
        return x0 <= x <= x1 and y0 <= y <= y1 and z0 <= z <= z1


@lru_cache(maxsize=1)
def _table() -> tuple[dict[str, Dungeon], dict[int, Mob]]:
    raw = json.loads(FILE.read_text())
    places = {}
    for name, d in raw["dungeons"].items():
        spawns = tuple(Spawn(tuple(map(tuple, s["poly"])), sum(s["z"]) // 2, tuple(map(tuple, s["npcs"])), tuple(s["respawn"]))
                       for s in d["spawns"])
        xs, ys = [x for s in spawns for x, _ in s.poly], [y for s in spawns for _, y in s.poly]
        zs = [s.z for s in spawns]
        places[name] = Dungeon(name, spawns, Point(*d["inside"]), (
            min(xs) - EDGE, max(xs) + EDGE, min(ys) - EDGE, max(ys) + EDGE, min(zs) - EDGE_Z, max(zs) + EDGE_Z))
    return places, {int(i): Mob(int(i), **m) for i, m in raw["monsters"].items()}


def dungeons() -> dict[str, Dungeon]:
    return _table()[0]


def mob(npc_id: int | None) -> Mob | None:
    return _table()[1].get(npc_id or 0)


def dungeon_at(x: float, y: float, z: float) -> Dungeon | None:
    """The catacomb or necropolis a place lies in: the rules of the rooms hold there only."""
    return next((d for d in dungeons().values() if d.contains(x, y, z)), None)

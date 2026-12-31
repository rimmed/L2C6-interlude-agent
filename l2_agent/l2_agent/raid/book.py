"""
The raid bosses as the datapack has them (``bosses.json``, written by ``geo.raids``): where a boss stands, how strong it
and its guards are, what it drops. What a player looks up on a fan site before a trip.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ..knowledge import Point
from ..rooms.table import Mob

FILE = Path(__file__).with_name("bosses.json")
#: a dead guard is back beside its living boss after this long (NPC.ini, RaidMinionRespawnTime)
GUARD_BACK_S = 300.0


@dataclass(frozen=True)
class Drop:
    """An item of the drop: how likely it falls and how many on average."""

    item_id: int
    chance: float
    count: float


@dataclass(frozen=True)
class Boss:
    kind: Mob
    spot: Point
    #: its guards and how many of each
    guards: tuple[tuple[Mob, int], ...]
    drops: tuple[Drop, ...]
    #: dead, it is back after so many seconds at the least and at the most
    respawn: tuple[int, int]

    @property
    def npc_id(self) -> int:
        return self.kind.npc_id

    @property
    def name(self) -> str:
        return self.kind.name

    @property
    def level(self) -> int:
        return self.kind.level

    @property
    def ids(self) -> frozenset[int]:
        """The boss and its guards."""
        return frozenset({self.npc_id, *(g.npc_id for g, _ in self.guards)})


@lru_cache(maxsize=1)
def _book() -> tuple[dict[int, Boss], dict[int, Mob]]:
    raw = json.loads(FILE.read_text())
    kinds = {int(i): Mob(int(i), **m) for i, m in raw["kinds"].items()}
    bosses = {}
    for i, b in raw["bosses"].items():
        drops = tuple(Drop(item, group / 100 * within / 100, (least + most) / 2)
                      for group, items in b["drops"] for item, within, least, most in items)
        bosses[int(i)] = Boss(kinds[int(i)], Point(*b["at"]), tuple((kinds[g], n) for g, n, _ in b["guards"]), drops,
                              tuple(b["respawn"]))
    return bosses, kinds


def bosses() -> dict[int, Boss]:
    return _book()[0]


def boss(npc_id: int | None) -> Boss | None:
    return _book()[0].get(npc_id or 0)


def kind(npc_id: int | None) -> Mob | None:
    """The numbers of a boss or a guard."""
    return _book()[1].get(npc_id or 0)

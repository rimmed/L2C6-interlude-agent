"""
The raid bosses as the datapack has them: where a boss stands, how strong it and its guards are, what it drops. What a
player looks up on a fan site before a trip. The knowledge service holds them all (:class:`..kbservice.bestiary.Bestiary`),
an agent keeps those it asked for.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..knowledge import Knowledge, Point
from ..rooms.table import Mob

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


def _boss(b: dict) -> Boss:
    drops = tuple(Drop(item, group / 100 * within / 100, (least + most) / 2)
                  for group, items in b["drops"] for item, within, least, most in items)
    return Boss(Mob(b["npc_id"], **b["kind"]), Point(*b["at"]), tuple((Mob(i, **g), n) for i, g, n in b["guards"]), drops,
                tuple(b["respawn"]))


def bosses(least: int = 1, most: int = 99) -> list[int]:
    """The ids of the bosses of these levels, the lowest first."""
    return Knowledge.shared().raid_bosses(least, most)


def boss(npc_id: int | None) -> Boss | None:
    return Knowledge.shared().raid_boss(npc_id, _boss) if npc_id else None


def kind(npc_id: int | None) -> Mob | None:
    """The numbers of a boss or a guard."""
    return Knowledge.shared().raid_kind(npc_id, lambda m: Mob(npc_id, **m)) if npc_id else None

"""The monsters a tactic is for: how many, which of them attack by themselves, how soon they are back."""

from __future__ import annotations

from dataclasses import dataclass

from ...rooms.map import Room
from ...rooms.table import Mob


@dataclass(frozen=True)
class PackProfile:
    """The living monsters of a room, or one group in a field."""

    mobs: tuple[tuple[Mob, int], ...]
    #: a dead one is back after so many seconds
    respawn_s: float = 60.0
    boss: bool = False

    @classmethod
    def of_room(cls, room: Room) -> PackProfile:
        return cls(tuple(room.mobs), sum(room.respawn_s) / 2)

    @property
    def count(self) -> int:
        return sum(n for _, n in self.mobs)

    @property
    def wild(self) -> int:
        """So many attack whoever they see."""
        return sum(n for m, n in self.mobs if m.aggro)

    @property
    def calm(self) -> int:
        return self.count - self.wild

    @property
    def level(self) -> float:
        return sum(m.level * n for m, n in self.mobs) / max(self.count, 1)

    def take(self, count: int, wild_first: bool = True) -> list[Mob]:
        """So many of them, those that attack by themselves first, of each sort the strongest: what to be ready for."""
        order = sorted((m for m, n in self.mobs for _ in range(n)),
                       key=lambda m: (not m.aggro if wild_first else 0, -m.patk * m.hp))
        return order[:count]

    def left(self, count: int, wild_first: bool = True) -> tuple[int, int]:
        """(those that attack by themselves, the calm ones) that stay behind when so many are taken."""
        gone = self.take(count, wild_first)
        wild = sum(1 for m in gone if m.aggro)
        return self.wild - wild, self.calm - (len(gone) - wild)

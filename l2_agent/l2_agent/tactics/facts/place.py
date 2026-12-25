"""
Where a fight can be: every kind of place is read by its own reader, a tactic knows only :class:`Place`. A new kind of
location is a new reader here and nothing else.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from ...knowledge import Point
from ...rooms.map import Room, RoomMap, SafeSpot


@dataclass(frozen=True)
class Place:
    """One place to fight at."""

    #: ``inside`` a room, in its ``corner``, in the ``corridor`` before it, ``apart`` from the other groups of a field
    kind: str
    #: how much of the fight the monsters left behind notice: 1 all of it, 0 nothing
    seen: float = 1.0
    #: the way the monsters are led there (units)
    way: float = 0.0
    #: something in the back: nobody gets behind us
    wall: bool = False
    point: Point | None = None


class PlaceReader(Protocol):
    """What a location offers."""

    #: a place with walls: a step aside is out of sight
    walls: bool

    def places(self) -> tuple[Place, ...]: ...


@dataclass(frozen=True)
class RoomPlace:
    """A room of a dungeon and the passages before it."""

    spots: tuple[Place, ...]
    walls: bool = True

    #: out of sight round a corner; still, who is led away draws its neighbours at the first step
    HIDDEN = 0.0

    def places(self) -> tuple[Place, ...]:
        return self.spots

    @classmethod
    def plain(cls, corridor: float | None = 700.0) -> RoomPlace:
        """A room as most are: a corridor so far away (``None``: none that is out of sight)."""
        out = [Place("inside", 1.0), Place("corner", 1.0, 200.0, wall=True)]
        if corridor is not None:
            out.append(Place("corridor", cls.HIDDEN, corridor))
        return cls(tuple(out))

    @classmethod
    def read(cls, rooms: RoomMap, room: Room, start: Point) -> RoomPlace:
        """The room as the geodata has it: the passages no monster sees, a far corner."""
        return cls.of(room, rooms.safe_spots(start))

    @classmethod
    def of(cls, room: Room, spots: list[SafeSpot]) -> RoomPlace:
        """The room and the places of rest around it that are known already."""
        out = [Place("inside", 1.0, point=room.middle)]
        for spot in spots:
            hidden = spot.kind == "passage"
            out.append(Place("corridor" if hidden else "corner", cls.HIDDEN if hidden else 1.0, spot.way, not hidden, spot.point))
        return cls(tuple(out))


@dataclass(frozen=True)
class FieldPlace:
    """An open field: groups of monsters so far from one another."""

    apart: float = 900.0
    walls: bool = False

    def places(self) -> tuple[Place, ...]:
        return Place("inside", 1.0), Place("apart", 0.2 if self.apart >= 600 else 0.6, min(self.apart / 2, 600.0))

"""The picture a tactic is built from: it does not change while the rules look at it."""

from __future__ import annotations

from dataclasses import dataclass

from .pack import PackProfile
from .party import PartyProfile
from .place import PlaceReader


@dataclass(frozen=True)
class Situation:
    """Who we are, where, against whom, and in what state."""

    party: PartyProfile
    place: PlaceReader
    pack: PackProfile
    #: what we are here for
    goal: str = "hunt"
    #: strangers hold the place
    taken: bool = False
    #: soulshots and the like for so many seconds of fighting
    supplies_s: float = 3600.0
    #: we stand among them already: those that come back are met here, not led out again
    entered: bool = False
    #: so many come along with the monster that stands the best for being led out, by where they stand now; ``None``: not seen
    comes: int | None = None
    #: how much the one who decides likes risk (persona)
    risk: float = 0.5

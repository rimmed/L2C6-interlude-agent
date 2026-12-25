"""
The movements a tactic is carried out with, a file for each. A maneuver does one step when it is asked and says whether it
took the tick; the combat model keeps choosing how to hit. The way out of a fight that goes badly is the keeper's
(:meth:`..rooms.keeper.RoomKeeper.retreat`), it is above every tactic.
"""

from __future__ import annotations

from typing import Callable, Protocol

from ..tactic import Tactic


class Maneuver(Protocol):
    """One movement."""

    #: what the party reads in the status while it lasts
    note: str

    def step(self, play, now: float, stop: Callable[[], bool]) -> bool: ...


def can(tactic: Tactic) -> bool:
    """Whether there are movements for a tactic (gathering, the servitor, kiting and sleep by plan come later)."""
    return tactic.pull.how in ("show", "strike") and tactic.control.how in ("none", "hold") \
        and tactic.place.kind in ("inside", "corridor")

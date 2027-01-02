"""What a player has at hand when it thinks about what to do: the same for a real agent and a simulated one."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PlayerView:
    """All characters of the player together; ``level`` is the main one's."""

    level: int = 1
    adena: int = 0
    #: a dwarf that makes things (an Artisan or later), and one that spoils, among its characters
    crafter: bool = False
    spoiler: bool = False
    #: the one it plays most is a dwarf crafter
    main_crafter: bool = False
    #: the main one is a healer or a buffer
    support: bool = False
    clan: bool = False
    #: it is the head of its clan
    leader: bool = False
    #: accounts of its own beside the main one
    twinks: int = 0
    #: players it has played with more than once
    friends: int = 0
    #: it can go to raid bosses: its level and its character allow for it
    raids: bool = False
    #: there is a place at its side for a pet, and one it could still wish for (:mod:`..pets`)
    pets: bool = False

    @property
    def wealth(self) -> float:
        """Adena in the terms of its level: 1 is what a usual player of the level has at hand."""
        return self.adena / usual_adena(self.level)


def usual_adena(level: int) -> float:
    """Adena at hand of a player of ``level`` (estimate: 150k at 20, 1.5M at 40, 15M at 61)."""
    return 150e3 * 10.0 ** ((max(level, 1) - 20) / 20.5)

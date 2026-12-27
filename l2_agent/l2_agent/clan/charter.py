"""
What a clan is for, as its founder sees it: the kind of clan, whom it takes, and its name.

The kind follows the founder's strongest motive, so clans differ as their founders do:

* ``friends``: company first, takes nearly anybody;
* ``progress``: levels and hunting together, asks for a level near the founder's;
* ``trade``: crafters and merchants, wants dwarves and gives more to the warehouse;
* ``fame``: wants a clan hall and a high level, the most demanding.

(A war clan needs fights between players, which the agents do not have yet.)
"""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass

KINDS = ("friends", "progress", "trade", "fame")
#: the founder's motive behind each kind
MOTIVE = {"friends": "social", "progress": "progress", "trade": "economy", "fame": "status"}
#: how many levels below its founder a clan of each kind still takes
BELOW_FOUNDER = {"friends": 99, "progress": 5, "trade": 12, "fame": 3}
#: a clan name: 3 to 16 letters and digits (the server wants 2 to 16)
NAME_LEAST, NAME_MOST = 3, 16
#: the academy takes players below this level
ACADEMY_BELOW = 40
_HEADS = ("Iron", "Night", "Silver", "Storm", "Dawn", "Raven", "Wolf", "Ember", "Frost", "Oak", "Black", "Crimson",
          "Stone", "Wild", "Lone", "Dusk", "Gold", "Ash", "North", "Free")
_TAILS = ("Guard", "Watch", "Blades", "Pact", "Hearth", "Riders", "Order", "Company", "Wolves", "Hawks", "Forge",
          "Legion", "Wardens", "Circle", "Brothers", "Banner", "Hunters", "Lions", "Oath", "Host")


@dataclass
class ClanCharter:
    """The purpose and the rules of one clan."""

    kind: str = "friends"
    #: the lowest level of a new member of the main clan
    min_level: int = 10
    #: the clan takes players below 40 into its academy once it has one: its graduates bring the reputation that the
    #: levels from 6 on and the clan skills take, so every kind of clan wants one
    academy: bool = True
    #: the clan saves for a clan hall
    wants_hall: bool = False

    @classmethod
    def draw(cls, persona, level: int, rng: random.Random | None = None) -> "ClanCharter":
        """The charter a founder of this persona and level writes."""
        rng = rng or random.Random()
        motives = getattr(persona, "motives", {})
        weights = [max(float(motives.get(MOTIVE[k], 0.5)), 0.05) ** 3 for k in KINDS]
        kind = rng.choices(KINDS, weights=weights)[0]
        return cls(kind, max(10, level - BELOW_FOUNDER[kind]), True,
                   kind == "fame" or float(motives.get("status", 0.5)) > 0.6)

    @classmethod
    def load(cls, data: dict | None) -> "ClanCharter":
        known = {k: v for k, v in (data or {}).items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def dump(self) -> dict:
        return asdict(self)

    def main_from(self, academy_open: bool = False) -> int:
        """
        The lowest level of the main clan. With room in the academy those below 40 go there first; a clan of friends
        takes them as before.
        """
        if academy_open and self.academy and self.kind != "friends":
            return max(self.min_level, ACADEMY_BELOW)
        return self.min_level

    def takes(self, level: int | None, academy_open: bool = False) -> bool:
        """Does the clan take a player of this level (unknown: yes, the talk will tell)?"""
        if level is None or level >= self.min_level:
            return True
        return academy_open and self.academy and level < ACADEMY_BELOW


def clan_name(rng: random.Random, taken: set[str] | frozenset = frozenset()) -> str:
    """A name for a new clan that is not among ``taken`` (compared without case)."""
    low = {t.lower() for t in taken}
    for _ in range(50):
        name = rng.choice(_HEADS) + rng.choice(_TAILS)
        if NAME_LEAST <= len(name) <= NAME_MOST and name.lower() not in low:
            return name
    return (rng.choice(_HEADS) + str(rng.randrange(10, 99)))[:NAME_MOST]

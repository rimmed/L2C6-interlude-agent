"""
Which character suits a player. The first class (level 20) is what a player chooses for, the race and the starting class
come with it. The persona moves the odds and settles nothing: a greedy player may well take a knight. Nothing here goes
back into the persona, and nothing keeps a quota: a server may have few healers.
"""

from __future__ import annotations

import math
import random
from collections.abc import Collection
from dataclasses import dataclass, field

from ..persona import Persona
from ..profession import PROFESSIONS, Profession

#: how strongly the persona speaks against the popularity, and the spread of a trait among players (``Persona.draw``)
KEEN, SPREAD = 0.8, 0.2


@dataclass(frozen=True)
class Appeal:
    """How many take a class anyway (an estimate, not counted anywhere), and whom it draws."""

    popularity: float
    draws: dict[str, float] = field(default_factory=dict)


_KNIGHT = {"teamplay": 0.8, "conscientiousness": 0.4, "stability": 0.4}
_HEALER = {"agreeableness": 0.7, "teamplay": 0.6, "social": 0.4}
_MAGE = {"progress": 0.6, "status": 0.6}
_DAGGER = {"pvp": 0.8, "risk": 0.6}

APPEALS = {
    1: Appeal(1.0, {"progress": 0.6, "risk": 0.5}),  # Warrior
    4: Appeal(0.7, _KNIGHT),
    7: Appeal(1.2, _DAGGER),  # Rogue
    11: Appeal(1.1, _MAGE),
    15: Appeal(0.7, _HEALER),  # Cleric
    19: Appeal(0.5, _KNIGHT),
    22: Appeal(1.1, {"pvp": 0.6, "risk": 0.4, "exploration": 0.4}),  # Elven Scout
    26: Appeal(0.8, _MAGE),
    29: Appeal(0.6, _HEALER),  # Elven Oracle
    32: Appeal(0.5, {**_KNIGHT, "pvp": 0.4}),  # Palus Knight
    35: Appeal(1.0, _DAGGER),  # Assassin
    39: Appeal(1.0, {**_MAGE, "risk": 0.3}),
    42: Appeal(0.5, _HEALER),  # Shillien Oracle
    45: Appeal(0.8, {"progress": 0.5, "risk": 0.7}),  # Orc Raider
    47: Appeal(0.8, {"progress": 0.6, "risk": 0.5, "openness": 0.3}),  # Monk
    50: Appeal(0.5, {"agreeableness": 0.5, "teamplay": 0.7, "social": 0.5}),  # Orc Shaman
    54: Appeal(0.8, {"economy": 0.9, "progress": 0.4}),  # Scavenger
    56: Appeal(0.6, {"economy": 0.9, "conscientiousness": 0.7}),  # Artisan
}


class CharacterTaste:
    """The liking of one player."""

    def __init__(self, persona: Persona):
        self.persona = persona

    def odds(self, open_to: Collection[int] | None = None) -> dict[int, float]:
        """First class -> its share of the player's liking; ``open_to``: the starting classes the server offers."""
        likes = {c: a.popularity * math.exp(KEEN * sum(self._pull(a).values()))
                 for c, a in APPEALS.items() if open_to is None or PROFESSIONS[c].base in open_to}
        whole = sum(likes.values())
        return {c: v / whole for c, v in likes.items()}

    def choose(self, rng: random.Random, open_to: Collection[int] | None = None) -> Profession:
        odds = self.odds(open_to)
        if not odds:
            raise ValueError(f"no class to choose from: the server offers {sorted(open_to or ())}")
        return PROFESSIONS[rng.choices(list(odds), list(odds.values()))[0]]

    def reason(self, class_id: int) -> str:
        """What of the player spoke for the class the loudest."""
        pulls = sorted(self._pull(APPEALS[class_id]).items(), key=lambda p: -p[1])
        loud = [f"{name} {float(getattr(self.persona, name)):.2f}" for name, pull in pulls[:2] if pull > 0]
        return ", ".join(loud) or "just likes it"

    def _pull(self, appeal: Appeal) -> dict[str, float]:
        return {name: weight * (float(getattr(self.persona, name)) - 0.5) / SPREAD
                for name, weight in appeal.draws.items()}

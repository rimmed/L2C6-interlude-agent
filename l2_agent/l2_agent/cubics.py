"""
The cubics a character summons for itself: what the reference of the skills does not carry (which cubic a skill brings,
what it consumes). By skill, for every class that learns one; ``tests/test_cubics.py`` checks it against the datapack.
"""

from __future__ import annotations

from dataclasses import dataclass

from .roles import _data

#: they last this long (seconds), every one of them
LASTS_S = 900.0
CRYSTAL_D, SPIRIT_ORE = 1458, 3031
CUBIC_MASTERY = 143


@dataclass(frozen=True)
class Cubic:
    """``cubic``: its id in UserInfo; ``counts``: pieces of ``item`` per skill level."""

    skill: int
    cubic: int
    item: int
    counts: tuple[int, ...]

    def count(self, level: int) -> int:
        return self.counts[min(max(level, 1), len(self.counts)) - 1]


#: the most useful first, for who knows more than it may hold: Life, Phantom, Vampiric, Attractive, Viper, Storm,
#: Spark, Binding, Aqua
OWN = {c.skill: c for c in (
    Cubic(67, 3, CRYSTAL_D, (6, 7, 8, 9, 11, 12, 13)),
    Cubic(33, 5, CRYSTAL_D, (2, 3, 4, 4, 5, 6, 6, 7)),
    Cubic(22, 2, CRYSTAL_D, (6, 7, 8, 9, 11, 12, 13)),
    Cubic(449, 9, CRYSTAL_D, (10, 11, 12, 13)),
    Cubic(278, 4, CRYSTAL_D, (3, 4, 5, 6, 6, 6)),
    Cubic(10, 1, CRYSTAL_D, (5, 6, 8, 9, 11, 12, 13, 14)),
    Cubic(1281, 8, CRYSTAL_D, (5, 6, 7, 8, 9, 9, 11, 12, 13)),
    Cubic(1279, 6, CRYSTAL_D, (5, 6, 7, 8, 9, 9, 11, 12, 13)),
    Cubic(1280, 7, SPIRIT_ORE, (2, 2, 2, 3, 3, 4, 5, 5, 6)),
)}


def summons(skill: int) -> bool:
    """Whether the skill brings a cubic (the party's Mass Summons too), by its effect."""
    attrs, _ = _data(skill)
    return attrs is not None and "SummonCubic" in attrs.effects


def allowed(levels: dict[int, int]) -> int:
    """How many cubics who has these skills (id -> level) holds at once: one more would drive out another."""
    return 1 + levels.get(CUBIC_MASTERY, 0)

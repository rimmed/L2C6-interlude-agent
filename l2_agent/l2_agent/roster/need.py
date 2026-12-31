"""One thing a player does without, and what that costs it."""

from __future__ import annotations

from dataclasses import dataclass

GEAR, SHOTS, MATERIALS, HEALING, BUFFS, MANA, RECIPES, ROLE, NOVELTY = KINDS = (
    "gear", "shots", "materials", "healing", "buffs", "mana", "recipes", "role", "novelty")


@dataclass(frozen=True)
class Need:
    """``loss``: hours that ten hours of play lose to it; ``sessions``: how many in a row it has been felt."""

    kind: str
    loss: float
    sessions: int = 0

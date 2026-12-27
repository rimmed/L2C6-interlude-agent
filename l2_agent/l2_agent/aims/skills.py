"""What a player is good at, apart from its character's level: it grows with practice."""

from __future__ import annotations

import random

from ..persona import clamp

SKILLS = ("trade", "craft", "talk", "team", "fight")
#: event -> (the skill it trains, how much of what is still missing one of it brings)
PRACTICE = {"sold": ("trade", 0.01), "bargain": ("trade", 0.015), "resold": ("trade", 0.02), "haggled": ("trade", 0.01),
            "crafted": ("craft", 0.01), "served": ("craft", 0.015), "work_worn": ("craft", 0.02),
            "talked": ("talk", 0.004), "spoke_first": ("talk", 0.008), "friend": ("talk", 0.02),
            "party_hour": ("team", 0.012), "led_hour": ("team", 0.012), "hunt_hour": ("fight", 0.008)}


def draw(seed: str) -> dict[str, float]:
    """What the player brings along from the games it played before."""
    rng = random.Random(f"skills/{seed}")
    return {name: round(clamp(rng.gauss(0.3, 0.15), 0.05, 0.9), 3) for name in SKILLS}


def practise(skills: dict[str, float], event: str, amount: float = 1.0) -> None:
    if event in PRACTICE and amount > 0.0:
        name, gain = PRACTICE[event]
        skills[name] = round(clamp(skills.get(name, 0.0) + (1.0 - skills.get(name, 0.0)) * min(gain * amount, 0.2)), 4)

"""The names players give their pets: at most eight letters, no two of a kind alike on the server."""

from __future__ import annotations

import random

#: for who takes the game seriously, and for who does not
PROUD = ("Fang", "Shadow", "Storm", "Ghost", "Blaze", "Drago", "Thor", "Odin", "Loki", "Hunter", "Ember", "Frost", "Raven", "Titan",
         "Viper", "Onyx", "Rune", "Saphir", "Zephyr", "Vega", "Orion", "Kraken", "Wyrm", "Talon")
FUNNY = ("Borsch", "Varenyk", "Pampuh", "Salo", "Tuzik", "Sirko", "Barsik", "Murchik", "Ryabko", "Kuzya", "Bublik", "Pyrizhok", "Kotleta",
         "Pelmen", "Kartopla", "Noob", "Lagger", "Nyam", "Bobik", "Korzhik", "Ponchik", "Halushka", "Kavun", "Chipsik")
LENGTH = 8


def pet_name(rng: random.Random, serious: float, tries: int = 0) -> str:
    """``serious``: 0-1. After ``tries`` that were taken a number comes behind it, as players do."""
    name = rng.choice([n for n in (PROUD if rng.random() < serious else FUNNY) if len(n) <= LENGTH])
    tail = str(rng.choice((7, 13, 77, 88, 99)) if tries == 1 else rng.randint(2, 999)) if tries else ""
    name = name[:LENGTH - len(tail)] + tail
    return name.lower() if rng.random() < 0.25 else name

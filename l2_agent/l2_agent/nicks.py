"""Character names like players choose them, always the same one for an account."""

from __future__ import annotations

import random

_FIRST = ("Dark", "Silent", "Red", "Iron", "Lone", "Mad", "Old", "Grim", "Storm", "Night", "Frost", "Wild", "Lucky",
          "Black", "Steel", "Crazy", "Last", "Holy")
_LAST = ("Wolf", "Hunter", "Blade", "Raven", "Fox", "Knight", "Bear", "Arrow", "Ghost", "Hawk", "Viking", "Smith",
         "Viper", "Monk", "Rider", "Tiger")
_SYLLABLES = ("ar", "el", "mi", "ra", "vo", "ka", "len", "dor", "ti", "sha", "ne", "ri", "gal", "os", "ya", "zu",
              "mor", "lin", "da", "ven", "ko", "sai", "thar", "bo")


def nick(account: str) -> str:
    """A name of at most 16 letters and digits for ``account``."""
    rng = random.Random(f"nick:{account}")
    if rng.random() < 0.45:
        name = rng.choice(_FIRST) + rng.choice(_LAST)
    else:
        name = "".join(rng.choice(_SYLLABLES) for _ in range(rng.choice((2, 3, 3)))).capitalize()
    if rng.random() < 0.5:
        name = name.lower()
    if rng.random() < 0.35:
        name += str(rng.choice((7, 13, 21, 77, 88, 99, rng.randint(1980, 2005))))
    return name[:16]

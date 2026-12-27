"""The numbers the simulated world stands on: measured on runs (``rates.json``), and guesses for what no run had yet."""

from __future__ import annotations

import json
import math
import random
from bisect import bisect_right
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Guesses:
    """Nothing here was measured: the agents could not do it, or the runs did not write it down."""

    #: hours of play until a second character, a dwarf, crafts
    twink_hours: float = 8.0
    #: resale: the chance of a bargain in a look at the stores for a player without any skill, and what skill adds; the
    #: chance that a stay sells it; the profit of an unskilled and of a skilled trader, as shares of the price
    bargain: tuple[float, float] = (0.10, 0.5)
    resale: float = 0.25
    profit: tuple[float, float] = (-0.05, 0.3)
    #: customers an hour of a dwarf that crafts for others, and what one pays in minutes of hunting
    customers: float = 1.5
    customer_pays: float = 4.0
    #: conversations an hour of a usual player: in a party, and standing in a town to talk
    talks: tuple[float, float] = (2.0, 8.0)
    #: the chance that a conversation makes a friend
    friend: float = 0.04
    #: hours of hunting until a new piece of gear can be paid
    gear_hours: float = 6.0
    #: the share of the shots players buy of each other while the merchants have them, and when they have none
    shots_share: tuple[float, float] = (0.05, 1.0)
    #: adena an hour of hunting costs in shots
    shots_an_hour: float = 7000.0
    #: the share of the income that is goods, not adena
    goods_share: float = 0.3


@dataclass
class Rates:
    """The measured numbers by level, and the guesses."""

    bands: dict[int, dict]
    common: dict
    guess: Guesses = field(default_factory=Guesses)

    @classmethod
    def load(cls, path: Path | None = None) -> "Rates":
        raw = json.loads((path or Path(__file__).with_name("rates.json")).read_text(encoding="utf-8"))
        return cls({int(k): v for k, v in raw["bands"].items()},
                   {k: v for k, v in raw.items() if k != "bands"})

    def of(self, level: int) -> dict:
        """The band of ``level``; over the highest one measured that one."""
        starts = sorted(self.bands)
        return self.bands[starts[max(bisect_right(starts, level) - 1, 0)]]

    @staticmethod
    def drawn(quartiles: list[float], rng: random.Random) -> float:
        """A length with these quartiles (p25, median, p75), as a lognormal."""
        low, mid, high = quartiles
        return mid * math.exp(rng.gauss(0.0, math.log(high / low) / 1.35))

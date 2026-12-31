"""
What the time to get a thing is worth. A resource nobody sells is paid for in time: an hour of hunting at the level of the
monster that gives most of it, shared among the pieces that hour gives.

With adena drops five times the usual, an hour of hunting gives adena for the most part, so the user chose (2026-12-31) that
half of the hour is charged to the resource: the least a seller takes. The whole hour is the most a buyer pays: for more he
would go hunting himself.

A thing that falls less than once an hour and is no part of anything (a recipe, a scroll, a sword) nobody hunts for: it comes
along with the rest and has no such price. With the half hour for itself a Recipe: Great Sword would cost 218 million.
"""

from __future__ import annotations

import statistics
from collections.abc import Callable, Iterable
from dataclasses import dataclass

ADENA = 57
#: monsters one kills in an hour (an estimate: 75 to 100 alone at the levels to 30, measured 2026-12-30), and the share of it
#: while spoiling
KILLS_H, SPOILING = 90.0, 0.85
#: the share of an hour of hunting a resource has to bring
HALF, WHOLE = 0.5, 1.0
#: a thing that falls less often an hour than this is not hunted for
RARE = 1.0
#: monsters of so many levels up or down make the income of a level, those of no lower level than the first are counted
AROUND, LOWEST = 3, 5
#: monsters over this level are raid company: nobody gathers there
HIGHEST = 78
#: what an hour at the bench is worth (an estimate: hunting at the levels to 30 brought 56 000, 2026-12-30), and the MP that
#: comes back a minute while the crafter sits
BENCH_H, MP_A_MIN = 60_000.0, 105.0


def bench(mp: float) -> float:
    """What the time for a craft of ``mp`` costs: a crafter waits for its MP."""
    return mp / MP_A_MIN / 60.0 * BENCH_H


@dataclass(frozen=True)
class Hunt:
    """The best way to hunt for a thing."""

    #: what an hour at that place is worth, and the pieces it gives
    hour: float
    pieces: float
    npc_id: int
    level: int
    kind: str

    @property
    def rare(self) -> bool:
        return self.pieces < RARE

    def price(self, share: float) -> float:
        return self.hour * share / self.pieces


class TimeCost:
    """
    The price in time of whatever monsters give. ``rows``: what they give (``npc_id``, ``level``, ``item_id``, ``kind``,
    ``count`` a kill, :class:`~l2_agent.kbservice.loot.Loot`), ``npc_pays``: what a merchant gives for a thing.
    """

    def __init__(self, rows: Iterable[dict], npc_pays: Callable[[int], float]):
        self._level: dict[int, int] = {}
        self._brings: dict[int, float] = {}
        self._gives_adena: set[int] = set()
        #: item id -> monster -> pieces a kill, dropped and spoiled
        self._gives: dict[int, dict[int, list[float]]] = {}
        self._hours: dict[int, float] = {}
        for row in rows:
            npc, item, spoil = int(row["npc_id"]), int(row["item_id"]), row["kind"] == "spoil"
            self._level[npc] = int(row["level"])
            self._gives.setdefault(item, {}).setdefault(npc, [0.0, 0.0])[spoil] += float(row["count"])
            if not spoil:
                self._brings[npc] = self._brings.get(npc, 0.0) + row["count"] * (1.0 if item == ADENA else npc_pays(item))
                if item == ADENA:
                    self._gives_adena.add(npc)

    def hour(self, level: int) -> float:
        """What an hour of hunting brings at ``level``: the usual monster of it."""
        level = max(int(level), LOWEST)
        if level not in self._hours:
            worth = [self._brings[n] for n in self._gives_adena if abs(self._level[n] - level) <= AROUND]
            self._hours[level] = KILLS_H * statistics.median(worth) if worth else 0.0
        return self._hours[level]

    def hunt(self, item_id: int) -> Hunt | None:
        """The monster that gives the thing for the least time; ``None``: no monster has it."""
        found = []
        for npc, (drop, spoil) in self._gives.get(int(item_id), {}).items():
            level = self._level[npc]
            hour = self.hour(level)
            if level > HIGHEST or hour <= 0:
                continue
            ways = ((drop * KILLS_H, "drop"), ((drop + spoil) * KILLS_H * SPOILING if spoil else 0.0, "spoil"))
            found += [Hunt(hour, pieces, npc, level, kind) for pieces, kind in ways if pieces > 0]
        return min(found, key=lambda h: (h.price(WHOLE), h.npc_id), default=None)

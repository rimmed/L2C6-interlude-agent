"""
What one character believes the players buy: who asked for what in the chat, what the buy stores took, what its own
store sold and what lay there untouched. Each agent has its own, as with the prices, and it fades like them.

    chance = (K x base + bought) / (K + bought + left)

``base`` is what an unknown thing's chance is, K how many sightings it weighs; "bought" and "left" are the weights of
the sightings of the item, and less so of its kind (a D-grade chest piece, a material).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable

#: how much a sighting says: its own sale, somebody asking for it in the chat, a buy store with it
SAYS = {"sold": 2.0, "asked": 1.0, "bid": 1.0}
#: an hour on the shelf of the own store without a sale, and the most one sitting says
LEFT_HOUR, LEFT_MOST = 2.0, 3.0
#: the sightings the base chance weighs; what one of the same kind says against one of the item itself
BASE_WEIGHS, SAME_KIND = 3.0, 0.3
#: a sighting's weight halves in this long (seconds); one under this weight is forgotten
HALF_LIFE_S, FORGET = 24 * 3600.0, 0.05
#: the sightings kept
KEPT = 300
#: the same player asks for the same thing again within this long: one wish
SAME_WISH_S = 1800.0


class DemandMemory:
    """The demand one character has seen."""

    def __init__(self, kind_of: Callable[[int], str], path: Path | None = None, clock: Callable[[], float] = time.time):
        #: the kind of an item: things a buyer takes for one another
        self.kind_of = kind_of
        self.path = path
        self.clock = clock
        #: (when, item id, what, weight, who)
        self.seen: list[tuple[float, int, str, float, str]] = []
        if path is not None and path.exists():
            self._load()

    def note(self, item_id: int, what: str, who: str = "", hours: float = 0.0) -> None:
        """Seen: ``sold``, ``asked``, ``bid``, or ``left`` on the own shelf for ``hours``."""
        weight = min(hours * LEFT_HOUR, LEFT_MOST) if what == "left" else SAYS[what]
        now, item_id = self.clock(), int(item_id)
        if weight <= 0.0 or what in ("asked", "bid") and any(
                i == item_id and w == what and p == who and now - at < SAME_WISH_S for at, i, w, _, p in self.seen):
            return
        self.seen.append((now, item_id, what, weight, who))
        self.seen = [s for s in self.seen if self._weight(s, now) >= FORGET][-KEPT:]

    @staticmethod
    def _weight(sighting: tuple, now: float) -> float:
        return sighting[3] * 0.5 ** ((now - sighting[0]) / HALF_LIFE_S)

    def chance(self, item_id: int, base: float) -> float:
        """The chance that the item sells in a store; ``base``: that of a thing it knows nothing about."""
        now, kind = self.clock(), self.kind_of(item_id)
        bought = left = 0.0
        for sighting in self.seen:
            same = 1.0 if sighting[1] == item_id else SAME_KIND if self.kind_of(sighting[1]) == kind else 0.0
            if same:
                weight = same * self._weight(sighting, now)
                if sighting[2] == "left":
                    left += weight
                else:
                    bought += weight
        return (BASE_WEIGHS * base + bought) / (BASE_WEIGHS + bought + left)

    def wished(self, most: int) -> list[int]:
        """What it has seen bought or asked for, the most first."""
        now, weights = self.clock(), {}
        for sighting in self.seen:
            if sighting[2] != "left":
                weights[sighting[1]] = weights.get(sighting[1], 0.0) + self._weight(sighting, now)
        return sorted(weights, key=lambda i: -weights[i])[:most]

    # -- kept between runs ---------------------------------------------------------

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.path.with_suffix(".tmp")
        new.write_text(json.dumps(self.seen), encoding="utf-8")
        new.replace(self.path)

    def _load(self) -> None:
        try:
            rows = json.loads(self.path.read_text(encoding="utf-8"))
            self.seen = [(float(at), int(i), str(w), float(n), str(p)) for at, i, w, n, p in rows]
        except (OSError, ValueError, TypeError):
            self.seen = []

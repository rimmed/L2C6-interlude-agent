"""
Things other players asked for by name and price ("куплю рецепт сс д за 9к, Dion"): who hears it keeps an eye out for the
thing for a day, and once it drops, offers it to who asked instead of selling it to a merchant. Nobody is bound to anything.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

#: an order not heard again for so long is over, and how many it remembers, those heard last
KEPT_S, KEPT = 24 * 3600.0, 40


@dataclass
class Commission:
    """One player's wish for one thing."""

    item_id: int
    buyer: str
    price: int
    town: str
    at: float


class Commissions:
    """What one character was asked for."""

    def __init__(self, path: Path | None = None, clock: Callable[[], float] = time.time):
        self.path = path
        self.clock = clock
        self.orders: dict[tuple[int, str], Commission] = {}
        if path is not None and path.exists():
            self._load()

    def heard(self, item_id: int, buyer: str, price: int, town: str, at: float | None = None) -> None:
        key = (int(item_id), buyer)
        self.orders.pop(key, None)
        self.orders[key] = Commission(int(item_id), buyer, int(price), town, self.clock() if at is None else at)
        self.orders = {k: o for k, o in list(self.orders.items())[-KEPT:] if self._open(o)}
        self._save()

    def done(self, item_id: int, buyer: str) -> None:
        """The buyer has it."""
        if self.orders.pop((int(item_id), buyer), None) is not None:
            self._save()

    def of(self, item_id: int) -> Commission | None:
        """Who pays most for the thing."""
        return max((o for o in self.orders.values() if o.item_id == item_id and self._open(o)), key=lambda o: o.price, default=None)

    def prices(self) -> dict[int, int]:
        """All that is asked for (item id -> the best price)."""
        return {i: self.of(i).price for i in {o.item_id for o in self.orders.values() if self._open(o)}}

    def _open(self, order: Commission) -> bool:
        return self.clock() - order.at < KEPT_S

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.path.with_suffix(".new")
        new.write_text(json.dumps([asdict(o) for o in self.orders.values()]), encoding="utf-8")
        new.replace(self.path)

    def _load(self) -> None:
        try:
            for row in json.loads(self.path.read_text(encoding="utf-8")):
                order = Commission(**row)
                self.orders[(order.item_id, order.buyer)] = order
        except (OSError, ValueError, TypeError):
            self.orders = {}

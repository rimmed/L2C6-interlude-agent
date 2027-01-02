"""
The crystals of one character, in the bag and in the warehouse. With two in the bag none grows, and who has one gets no new
one: so those for sale wait in the warehouse while it hunts.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from .rules import SoulRules

#: the crystals of the warehouse come out for a store on the market so often at the most
FETCH_S = 2 * 3600.0


class CrystalBag:
    """``kept``: what is remembered between runs: ``stored`` (item id -> count), ``fetched``, ``asked``, ``grown``."""

    def __init__(self, session, rules: Callable[[], SoulRules | None], kept: dict, deposit: Callable[[set[int]], list[int]],
                 withdraw: Callable[[set[int]], list[int]], clock: Callable[[], float] = time.time):
        self.session = session
        self.rules = rules
        self.kept = kept
        self._deposit, self._withdraw = deposit, withdraw
        self.clock = clock

    def carried(self) -> dict[int, int]:
        rules = self.rules()
        return rules.carried(self.session.char.items) if rules is not None else {}

    def stored(self) -> dict[int, int]:
        return {int(i): int(n) for i, n in self.kept.get("stored", {}).items()}

    @property
    def one(self) -> int | None:
        """The only crystal of the bag: it can grow; ``None``: there is none, or too many."""
        carried = self.carried()
        return next(iter(carried)) if sum(carried.values()) == 1 else None

    def stow(self, item_ids: set[int]) -> bool:
        """Into the warehouse with all of these; whether any went."""
        before = self.carried()
        done = self._deposit(item_ids & before.keys()) if item_ids & before.keys() else []
        stored = self.stored()
        for i in set(done):
            stored[i] = stored.get(i, 0) + before[i]
        self.kept["stored"] = {str(i): n for i, n in stored.items()}
        return bool(done)

    def fetch(self, item_ids: set[int] | None = None) -> bool:
        """Out of the warehouse with these (all); whether any came."""
        stored = self.stored()
        wanted = set(stored) if item_ids is None else item_ids & stored.keys()
        done = self._withdraw(wanted) if wanted else []
        self.kept["fetched"] = self.clock()
        # what is not there any more is forgotten too: the record was wrong
        self.kept["stored"] = {str(i): n for i, n in stored.items() if i not in wanted}
        return bool(done)

    def to_fetch(self) -> bool:
        """Whether it is time to take the stored ones to the market."""
        return bool(self.stored()) and self.clock() - float(self.kept.get("fetched") or 0.0) >= FETCH_S

    def rest_beside(self, growing: int | None) -> set[int]:
        """What has to go before a hunt for ``growing`` to grow; of two of its kind both would stop, so those go as a whole."""
        carried = self.carried()
        if sum(carried.values()) <= 1:
            return set()
        return {i for i in carried if i != growing or carried[i] > 1}

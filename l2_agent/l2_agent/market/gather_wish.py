"""
What other players buy, turned into a wish to hunt the monsters that give it: an ad ("куплю нитки, вугілля, Dion") or a
buy store seen makes an order, and an order makes the hunting grounds with such loot more liked. Any class gathers what
drops; who knows Spoil counts what a spoil gives as well.

    a kill's orders = sum over the ordered items (pieces a kill x what the buyer pays)
    liking          = 1 + GATHER_LIKED x orders / (orders + what a kill of the level brings anyway)
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

#: an order seen this long ago is over; the chance that the buyer is still there halves in ORDER_HALF_S
ORDER_S, ORDER_HALF_S = 3 * 3600.0, 3600.0
#: who asked for a thing by name takes it so often when it comes a day later (an estimate)
ASKED_MET = 0.5
#: somebody who looks for its buyer in the first minutes meets it this often (an estimate until the logs tell)
ORDER_MET = 0.8
#: a ground whose loot is all ordered is this much more liked, over one without any (estimate)
GATHER_LIKED = 2.0
#: what a kill brings anyway, a level of the character (adena; an estimate from the runs at x5)
KILL_PER_LEVEL = 20.0
#: the levels asked for around the character's: the grounds chosen are never outside
LEVELS_BELOW, LEVELS_ABOVE = 9, 4
#: an ad names no price: a crafter pays about this share of what the thing is worth
NAMED_SHARE = 0.9
#: how often its own needs are looked at
OWN_S = 60.0


@dataclass
class Order:
    """Somebody buys the item: for how much, in which town ("" unknown), when that was seen."""

    price: int
    town: str
    at: float


class GatherWish:
    """The orders one character knows of; it forgets them with the session."""

    def __init__(self, knowledge, prices, spoils: Callable[[], bool], level: Callable[[], int],
                 own: Callable[[], dict[int, int]] = dict, clock: Callable[[], float] = time.time):
        self.knowledge = knowledge
        self.prices = prices
        self.spoils = spoils
        self.level = level
        #: what the character needs itself: item id -> what one is worth to it
        self.own = own
        #: things asked for by name (item id -> price), see :mod:`.commissions`
        self.asked: Callable[[], dict[int, int]] = dict
        #: npc id -> what a kill brings besides its loot (a soul crystal that may grow)
        self.besides: Callable[[int], float] = lambda _npc_id: 0.0
        self._own: tuple[float, dict[int, int]] = (-OWN_S, {})
        self.clock = clock
        self.orders: dict[int, Order] = {}
        #: (ordered items, level, spoils) -> npc id -> [(item id, kind, pieces a kill)]
        self._givers: tuple[tuple, dict[int, list[tuple[int, str, float]]]] = ((), {})

    # -- the orders ------------------------------------------------------------

    def seen(self, item_id: int, price: int | None, town: str, now: float | None = None) -> None:
        """Somebody buys ``item_id``; without a ``price`` the one a crafter is likely to pay."""
        price = int(price or self.prices.value(item_id) * NAMED_SHARE)
        if price > self.prices.npc_buys(item_id):  # else the merchant is as good
            self.orders[int(item_id)] = Order(price, town, self.clock() if now is None else now)

    def in_vain(self, item_id: int) -> None:
        """Its buyer was not there any more."""
        self.orders.pop(int(item_id), None)

    def order(self, item_id: int) -> Order | None:
        order = self.orders.get(int(item_id))
        if order is not None and self.clock() - order.at > ORDER_S:
            del self.orders[int(item_id)]
            return None
        return order

    def needs(self, item_id: int) -> bool:
        """Whether the character needs the thing itself: for its craft or its clan."""
        return int(item_id) in self._needs()

    def met(self, order: Order) -> float:
        """The chance that the buyer of ``order`` is still there."""
        return ORDER_MET * 0.5 ** (max(self.clock() - order.at, 0.0) / ORDER_HALF_S)

    # -- the monsters ------------------------------------------------------------

    def _needs(self) -> dict[int, int]:
        """What it needs itself, looked at now and then."""
        if self.clock() - self._own[0] >= OWN_S:
            self._own = (self.clock(), self.own())
        return self._own[1]

    def _lists(self) -> dict[int, list[tuple[int, str, float]]]:
        wanted = tuple(sorted({i for i in list(self.orders) if self.order(i) is not None} | self._needs().keys() | self.asked().keys()))
        if not wanted:
            return {}
        key = (wanted, self.level(), self.spoils())
        if self._givers[0] != key:
            lists: dict[int, list[tuple[int, str, float]]] = {}
            for row in self.knowledge.givers(list(wanted), key[1] - LEVELS_BELOW, key[1] + LEVELS_ABOVE):
                if row["kind"] == "drop" or key[2]:
                    lists.setdefault(int(row["npc_id"]), []).append((int(row["item_id"]), row["kind"], float(row["count"])))
            if not lists:  # no answer is asked for again
                return {}
            self._givers = (key, lists)
        return self._givers[1]

    def worth(self, npc_id: int) -> float:
        """What the orders pay for the loot of one kill, the chance to meet the buyers counted, and what else it brings."""
        out, own, asked = self.besides(int(npc_id)), self._needs(), self.asked()
        for item_id, _, count in self._lists().get(int(npc_id), ()):
            order = self.order(item_id)
            out += count * max(own.get(item_id, 0), asked.get(item_id, 0) * ASKED_MET, order.price * self.met(order) if order is not None else 0.0)
        return out

    def liking(self, npc_id: int) -> float:
        """How much more a ground of these monsters is liked, 1: not at all."""
        worth = self.worth(npc_id)
        return 1.0 + GATHER_LIKED * worth / (worth + KILL_PER_LEVEL * max(self.level(), 1)) if worth > 0.0 else 1.0

    def place_liking(self, npcs: dict[int, int]) -> float:
        """The same for a place with ``npcs`` (npc id -> how many)."""
        total = sum(npcs.values())
        return sum(self.liking(i) * n for i, n in npcs.items()) / total if total else 1.0

    def to_spoil(self) -> set[int]:
        """The monsters whose spoil is ordered: worth a cast before the kill."""
        return {npc for npc, rows in self._lists().items() if any(kind == "spoil" for _, kind, _ in rows)} \
            if self.spoils() else set()

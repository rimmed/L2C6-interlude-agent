"""
The gear a character would buy: which pieces are better than the worn ones (:class:`l2_agent.gear.GearRater`) and what
it pays a player for one. It pays no more than the merchant of the town asks; for a thing that must be fetched from
another town the way there is on top. For a piece of a grade it looks to the players first and goes to the merchant
when nobody has offered one for a while.
"""

from __future__ import annotations

import time
from typing import Callable

from ..gear import GearRater, _slot
from .disposition import UNDER_MERCHANT
from .places import MARKETS, nearest_market
from .prices import NPC_TAX, PriceBook
from .stock import _flag
from .town_shops import TownShops

#: a piece less better than this (a log ratio of damage) is not worth the bother; one this much better is a great one
WORTH_IT, GREAT = 0.02, 0.25
#: over the value it pays this share for a great piece; a keen trader pays less for everything
EAGER, THRIFT = 0.3, 0.2
#: at most this share of the adena goes to one piece: from an ordinary one to a great one
PURSE = (0.3, 0.6)
#: adena that stays for the shots and potions of the next hunt
LEFT_OVER = 10_000
#: what the way to another town and back is worth when the fare is not known
FARE = 5000
#: how long it looks for a player's offer before it pays the merchant (seconds): an impatient one, a thrifty patient one
LOOKS_FOR_S = (600.0, 3600.0)
#: a piece a player offered in the chat or in the title of a store is remembered as long (seconds)
HEARD_S = 7200.0
#: pieces named at once: in all, for one slot
LISTED, PER_SLOT = 12, 3


class GearWish:
    """What one character would pay for gear."""

    def __init__(self, session, rater: GearRater, prices: PriceBook, shops: TownShops, patience: float = 0.5,
                 fare: Callable[[str], int | None] | None = None, clock: Callable[[], float] = time.time):
        self.session = session
        self.rater = rater
        self.prices = prices
        self.shops = shops
        self.patience = patience
        #: adena that is not for gear (``Equipment.saved``)
        self.saved = lambda: 0
        #: the part of it a much stronger weapon may take (``Equipment.for_weapon``)
        self.for_weapon = lambda: 0
        #: what the way to a market town costs (``None``: not known)
        self.fare = fare or (lambda _town: None)
        self.clock = clock
        #: slot -> since when it looks for a piece among the players
        self.since: dict[str, float] = {}
        #: the pieces players offer -> when it was heard last
        self.heard: dict[int, float] = {}
        self._list: tuple[tuple, list[dict]] | None = None

    @property
    def town(self) -> str:
        """The market town nearest to it: whose merchants it compares a player's price with."""
        return nearest_market(*self.session.position[:2])[0]

    # -- one piece ---------------------------------------------------------------

    def better(self, item_id: int, worn: dict[str, float] | None = None, plus: int = 0) -> float:
        """How much better the piece (at ``plus``) is than the worn one, 0: it does not want it."""
        row = self.session.knowledge.item(item_id)
        if row is None or row.get("type") not in ("Weapon", "Armor") or _flag(row.get("is_questitem")) is True \
                or _flag(row.get("is_tradable")) is False:
            return 0.0
        better = self.rater.better(row, worn, plus)
        return better if better >= WORTH_IT else 0.0

    def limit(self, item_id: int, better: float | None = None, plus: int = 0) -> int:
        """The most it pays a player for the piece, 0: it does not want it."""
        better = self.better(item_id, plus=plus) if better is None else better
        if better <= 0.0:
            return 0
        great = min(better / GREAT, 1.0)
        most = self.prices.value(item_id, plus=plus) * (1.0 + EAGER * great - THRIFT * self.prices.economy)
        if self.prices.cost_of(item_id) is not None:  # nobody makes one for less
            most = max(most, self.prices.most(item_id))
        merchant = self._merchant(item_id)
        if merchant is not None:  # he has the plain one
            most = min(most, merchant + self.prices.pluses(item_id, plus) * (1.0 if plus else 0.0))
        row = self.session.knowledge.item(item_id)
        saved = max(self.saved() - (self.for_weapon() if self.rater.far_better(row) else 0), 0)
        adena = max(self.session.adena - saved, 0)
        purse = min(adena * (PURSE[0] + (PURSE[1] - PURSE[0]) * great), adena - LEFT_OVER)
        stopgap = self.rater.stopgap(row, adena)
        if stopgap is not None:  # until its level allows its own piece again
            purse = min(purse, stopgap)
        return max(int(min(most, purse)), 0)

    def _merchant(self, item_id: int) -> float | None:
        """What it would cost at a merchant's: here a little under the price, elsewhere with the way there and back."""
        town = self.town
        here = self.shops.price(item_id, town)
        if here is not None:
            return here * NPC_TAX * UNDER_MERCHANT
        there = self.shops.elsewhere(item_id, town)
        if there is None:
            return None
        fare = self.fare(there[0])
        return there[1] * NPC_TAX + 2.0 * (FARE if fare is None else fare)

    # -- all of them ---------------------------------------------------------------

    def wishes(self) -> list[dict]:
        """
        The pieces it would buy now, the best for their price first: those the merchants of any market town sell, those
        it has seen at a price and those players offer (2026-12-28: 29 of the B, A and S pieces on sale had a buyer who
        would pay, only 3 knew of them) (``item_id``, ``better``, ``most``, ``slot``).
        """
        char = self.session.char
        worn_ids = tuple(sorted(int(i["item_id"]) for i in char.items if i.get("equipped")))
        now = self.clock()
        self.heard = {i: at for i, at in self.heard.items() if now - at < HEARD_S}
        known = self.shops.all_gear() | set(self.prices.seen) | set(self.heard)
        key = (worn_ids, getattr(char, "level", 0), self.session.adena // 5000, self.town, hash(frozenset(known)))
        if self._list is None or self._list[0] != key:
            self._list = key, self._rate(known)
        self._look(self._list[1])
        return self._list[1]

    def _rate(self, known: set[int]) -> list[dict]:
        worn, found = self.rater.worn(), []
        for item_id in known:
            better = self.better(item_id, worn)
            most = self.limit(item_id, better) if better else 0
            if most > self.prices.npc_buys(item_id):  # nobody sells for less than the merchant gives
                found.append({"item_id": item_id, "better": better, "most": most,
                              "slot": _slot(self.session.knowledge.item(item_id))})
        found.sort(key=lambda w: -w["better"] / w["most"] ** 0.5)
        out, slots = [], {}
        for wish in found:
            if slots.get(wish["slot"], 0) < PER_SLOT:
                slots[wish["slot"]] = slots.get(wish["slot"], 0) + 1
                out.append(wish)
        return out[:LISTED]

    def _look(self, wishes: list[dict]) -> None:
        """The clock of each slot it looks for a piece for."""
        now, slots = self.clock(), {w["slot"] for w in wishes}
        self.since = {slot: self.since.get(slot, now) for slot in slots}

    # -- the merchant ----------------------------------------------------------------

    def from_merchant(self, item) -> bool:
        """Whether it buys the piece (a row of the item table) of a merchant now: players have offered none for long."""
        since = self.since.get(_slot(item))
        if since is None:
            return False
        steady = 0.5 * (self.patience + self.prices.economy)
        great = min(self.rater.better(item) / GREAT, 1.0)
        looks_for = LOOKS_FOR_S[0] + (LOOKS_FOR_S[1] - LOOKS_FOR_S[0]) * steady
        return self.clock() - since >= looks_for * (1.0 - 0.6 * great)


def market_fare(traveller) -> Callable[[str], int | None]:
    """The fare to a market town by the traveller's reckoning."""
    return lambda town: traveller.fare(MARKETS[town]) if traveller is not None else None

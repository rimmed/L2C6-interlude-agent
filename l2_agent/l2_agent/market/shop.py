"""
The character's own private store: open it (sell or buy), sit in it, close it, and what it sold or bought.

The client does what the game window does: the store window (RequestPrivateStoreManage...), the title, then the list.
The server sits the character down and shows the store to everybody around; it closes the store itself when all is
sold or bought.
"""

from __future__ import annotations

import logging
import time
from typing import Callable

from l2_client import packets

from .journal import MarketLog

log = logging.getLogger(__name__)

#: slots of a store (Player.ini MaxPvtStoreSellSlots... / MaxPvtStoreBuySlots...): dwarf, other races
SELL_SLOTS = {True: 4, False: 3}
BUY_SLOTS = {True: 5, False: 4}
DWARF = 4
#: SystemMessages that refuse a store: "You cannot open a Private Store here.", "... engaged in combat ...",
#: "Incorrect item count.", "The purchase price is higher than the amount of money that you have ..."
NO_STORE_HERE = "no store here"
REFUSED = {1296: NO_STORE_HERE, 1135: "in combat", 347: "bad item count", 720: "too little adena"}
OPEN_TYPES = {"sell": (packets.STORE_SELL, packets.STORE_PACKAGE_SELL), "buy": (packets.STORE_BUY,)}


class PrivateShop:
    """The private store of one character."""

    def __init__(self, session, log_: MarketLog | None = None):
        self.session = session
        self.log = log_
        self.opened_at = 0.0
        self.listed: list[dict] = []
        #: the kind of the store opened last (sell / buy), also after it closed
        self.store = ""
        self.refusal = ""

    @property
    def store_type(self) -> int:
        return int(getattr(self.session.char, "private_store_type", 0) or 0)

    @property
    def kind(self) -> str | None:
        """``sell`` or ``buy`` while the store is open."""
        return next((k for k, types in OPEN_TYPES.items() if self.store_type in types), None)

    def slots(self, sell: bool) -> int:
        dwarf = getattr(self.session.char, "race", None) == DWARF
        return (SELL_SLOTS if sell else BUY_SLOTS)[dwarf]

    def _refused(self, since: float) -> str:
        for at, msg_id in self.session.system_messages:
            if at >= since and msg_id in REFUSED:
                return REFUSED[msg_id]
        return ""

    def _open(self, sell: bool, title: str, list_packet: bytes, listed: list[dict]) -> bool:
        s = self.session
        if self.kind is not None:
            self.close()
        asked = time.time()
        self.refusal = ""
        s.send(packets.build_private_store_manage(sell))
        got = s.wait_until(lambda: (s.store_manage or {}).get("received", 0) >= asked or bool(self._refused(asked)), 4.0)
        if not got or self._refused(asked):
            self.refusal = self._refused(asked) or "no store window"
            self._note_refusal(sell, title, listed)
            return False
        s.send(packets.build_private_store_msg(sell, title))
        s.idle(0.3)
        s.transact(list_packet)
        wanted = OPEN_TYPES["sell" if sell else "buy"]
        if not s.wait_until(lambda: self.store_type in wanted or bool(self._refused(asked)), 5.0):
            self.refusal = self._refused(asked) or "the store did not open"
        if self.store_type not in wanted:
            self.refusal = self.refusal or self._refused(asked) or "the store did not open"
            self._note_refusal(sell, title, listed)
            s.send(packets.build_private_store_quit(sell))  # out of the window state
            return False
        self.opened_at, self.listed, self.store = time.time(), listed, "sell" if sell else "buy"
        log.info("Store (%s) open: %r %s", "sell" if sell else "buy", title, listed)
        if self.log:
            self.log.write("store_open", store="sell" if sell else "buy", title=title, items=listed,
                           at=list(s.position))
        return True

    def _note_refusal(self, sell: bool, title: str, listed: list[dict]) -> None:
        log.warning("Store (%s) refused: %s", "sell" if sell else "buy", self.refusal)
        if self.log:
            self.log.write("store_refused", store="sell" if sell else "buy", title=title, items=listed,
                           reason=self.refusal, at=list(self.session.position))

    def open_sell(self, items: list[tuple[int, int, int]], title: str) -> bool:
        """
        Put up (object id, count, price per piece) of the inventory, at most the store's slots; what left the bag on the
        way to the market (sold in the chat, put on) is not put up.
        """
        s = self.session
        names = {i["object_id"]: i.get("item_id") for i in s.char.items if not i.get("equipped")}
        plus = {i["object_id"]: int(i.get("enchant") or 0) for i in s.char.items}
        items = [i for i in items if i[0] in names][:self.slots(True)]
        listed = [{"item_id": names[oid], "object_id": oid, "count": n, "price": p, **({"plus": plus[oid]} if plus[oid] else {})}
                  for oid, n, p in items]
        return bool(items) and self._open(True, title, packets.build_private_store_list_sell(items), listed)

    def open_buy(self, wanted: list[tuple[int, int, int]], title: str) -> bool:
        """Buy (item id, count, price per piece) up to the store's slots, as far as the adena reach."""
        s, budget, order = self.session, self.session.adena, []
        for item_id, count, price in wanted[:self.slots(False)]:
            count = min(count, budget // max(price, 1))
            if count > 0:
                order.append((item_id, count, price))
                budget -= count * price
        listed = [{"item_id": i, "count": n, "price": p} for i, n, p in order]
        return bool(order) and self._open(False, title, packets.build_private_store_list_buy(order), listed)

    def close(self) -> bool:
        s, kind = self.session, self.kind
        if kind is None:
            return True
        s.send(packets.build_private_store_quit(kind == "sell"))
        closed = s.wait_until(lambda: self.kind is None, 4.0)
        if self.log:
            self.log.write("store_close", store=kind, minutes=round((time.time() - self.opened_at) / 60.0, 1),
                           deals=self.sales(self.opened_at))
        return closed

    def sales(self, since: float = 0.0) -> list[dict]:
        """The deals of the store since ``since``: sold from a sell store, bought by a buy store."""
        side = "bought" if self.store == "buy" else "sold"
        return [d for d in self.session.store_deals if d["time"] >= since and d["side"] == side]

    def sit(self, minutes: float, stop: Callable[[], bool] | None = None) -> list[dict]:
        """
        Sit in the open store for ``minutes`` or until it is empty (the server closes it) or ``stop()``; the deals.
        Every deal is written as it happens.
        """
        s, since, kind = self.session, time.time(), self.kind
        if kind is None:
            return []
        seen = len(self.sales(since))
        deadline = since + minutes * 60.0
        while time.time() < deadline and self.kind is not None and not (stop and stop()):
            s.pump(0.5)
            deals = self.sales(since)
            for deal in deals[seen:]:
                log.info("Store deal: %s", deal)
                if self.log:
                    self.log.write("store_deal", store=kind, **deal, price=self.price(deal["item_id"]))
            seen = len(deals)
        emptied = self.kind is None
        if not emptied:
            self.close()
        elif self.log:
            self.log.write("store_close", store=kind, minutes=round((time.time() - self.opened_at) / 60.0, 1),
                           deals=self.sales(self.opened_at), reason="empty")
        return self.sales(since)

    def price(self, item_id: int) -> int:
        """What the store asks, or pays, for one."""
        return next((i["price"] for i in self.listed if i.get("item_id") == item_id), 0)

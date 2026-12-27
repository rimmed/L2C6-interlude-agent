"""
The clan's warehouse: every member puts adena and things in, the leader takes them out. The clan's money for its
levels (the leader carries it to the village master), for the bids on a clan hall and for its lease lies here.
"""

from __future__ import annotations

import logging
import time

from l2_client import packets

from ..session import Session
from ..trade import Trader
from ..travel import Traveller

log = logging.getLogger(__name__)

ADENA = 57
#: the server's fee for a slot put into a warehouse
DEPOSIT_FEE = 30
#: so many keepers of a town are asked for the clan's warehouse
KEEPERS_TRIED = 4


class ClanBank:
    """The character at the clan's warehouse."""

    def __init__(self, session: Session, traveller: Traveller, trader: Trader):
        self.session = session
        self.traveller = traveller
        self.trader = trader
        #: adena of the clan as the leader saw it last (``None``: never looked), and when
        self.adena: int | None = None
        self.seen_at = 0.0
        #: the things of the clan as the leader saw them last: item id -> count
        self.items: dict[int, int] = {}
        self.refusal = ""

    def keeper(self) -> int | None:
        """The warehouse keeper to go to; not a freightman, who keeps nothing for a clan."""
        return self.traveller.nearest_type("Warehouse", exclude=self.trader.no_clan_warehouse)

    def _open(self, kind: str) -> tuple[dict | None, bool]:
        """The list of the clan's warehouse for ``kind``, and whether a keeper was asked for it (an empty one opens no list)."""
        for _ in range(KEEPERS_TRIED):
            npc_id = self.keeper()
            if npc_id is None:
                break
            wh = self.trader._warehouse(npc_id, kind, clan=True)
            if wh is not None or self.trader.warehouse_asked:
                return wh, True
            if npc_id not in self.trader.no_clan_warehouse:
                break  # not reached
        return None, False

    def give(self, amount: int) -> int:
        """Put ``amount`` adena into the clan's warehouse; what went in."""
        s = self.session
        self.refusal = ""
        amount = min(int(amount), s.adena - DEPOSIT_FEE)
        if amount <= 0:
            self.refusal = "nothing to give"
            return 0
        wh, there = self._open("deposit")
        if not there:
            self.refusal = "no warehouse keeper near"
            return 0
        purse = next((i for i in (wh or {}).get("items", []) if i["item_id"] == ADENA), None)
        if purse is None:
            self.refusal = "the clan's warehouse did not open"
            return 0
        before = s.adena
        s.transact(packets.build_warehouse_deposit([(purse["object_id"], amount)]))
        s.wait_until(lambda: s.adena <= before - amount, 4.0)
        given = max(before - s.adena - DEPOSIT_FEE, 0) if s.adena < before else 0
        if given and self.adena is not None:
            self.adena += given
        if not given:
            self.refusal = "the server did not take the adena"
        log.info("Clan warehouse: gave %d adena", given)
        return given

    def put(self, goods: dict[int, int]) -> dict[int, int]:
        """Put things of the bag (item id -> count, adena too) into the clan's warehouse in one go; what went in."""
        s = self.session
        self.refusal = ""
        wh, _ = self._open("deposit")
        order, before = [], {}
        for item in (wh or {}).get("items", []):
            item_id = item["item_id"]
            count = min(goods.get(item_id, 0) - sum(n for _, i, n in order if i == item_id), int(item["count"]))
            if count > 0:
                order.append((item["object_id"], item_id, count))
                before[item_id] = s.item_count(item_id)
        if not order:
            self.refusal = "nothing of it to put there" if wh else "the clan's warehouse did not open"
            return {}
        s.transact(packets.build_warehouse_deposit([(oid, n) for oid, _, n in order]))
        s.wait_until(lambda: all(s.item_count(i) < n for i, n in before.items()), 4.0)
        fee = DEPOSIT_FEE * len(order)
        given = {i: n - s.item_count(i) - (fee if i == ADENA else 0) for i, n in before.items() if s.item_count(i) < n}
        if not given:
            self.refusal = "the server did not take it"
        elif self.adena is not None:
            self.adena += given.get(ADENA, 0)
        log.info("Clan warehouse: put %s", given)
        return given

    def stock(self) -> dict[int, int] | None:
        """The leader looks what lies there (item id -> count), ``None``: no warehouse keeper near."""
        wh, there = self._open("withdraw")
        if not there:
            return None
        out: dict[int, int] = {}
        # an empty warehouse opens no list: the server only says that nothing is deposited
        for item in (wh or {}).get("items", []):
            out[item["item_id"]] = out.get(item["item_id"], 0) + int(item["count"])
        self.adena, self.seen_at = out.get(ADENA, 0), time.time()
        return out

    def look(self) -> int | None:
        """The leader looks how much adena the clan has (``None``: the warehouse did not open)."""
        wh, there = self._open("withdraw")
        if not there:
            return None
        if wh is None:
            # an empty warehouse opens no list: the server only says that nothing is deposited
            self.adena, self.seen_at = 0, time.time()
            return 0
        self._seen(wh)
        return self.adena

    def _seen(self, wh: dict) -> None:
        self.items = {}
        for i in wh["items"]:
            self.items[int(i["item_id"])] = self.items.get(int(i["item_id"]), 0) + int(i["count"])
        self.adena = self.items.pop(ADENA, 0)
        self.seen_at = wh["received"]

    def give_item(self, item_id: int, count: int = 1) -> int:
        """Put ``count`` of a thing the clan needs into its warehouse; how many went in."""
        s = self.session
        self.refusal = ""
        if s.item_count(item_id) <= 0 or s.adena < DEPOSIT_FEE:
            self.refusal = "nothing to give"
            return 0
        wh, there = self._open("deposit")
        if not there:
            self.refusal = "no warehouse keeper near"
            return 0
        stack = next((i for i in (wh or {}).get("items", []) if i["item_id"] == item_id), None)
        if stack is None:
            self.refusal = "the clan's warehouse did not open" if wh is None else "the thing cannot be stored"
            return 0
        before = s.item_count(item_id)
        count = min(int(count), int(stack["count"]))
        s.transact(packets.build_warehouse_deposit([(stack["object_id"], count)]))
        s.wait_until(lambda: s.item_count(item_id) < before, 4.0)
        given = before - s.item_count(item_id)
        if not given:
            self.refusal = "the server did not take the thing"
        log.info("Clan warehouse: gave %d of item %d", given, item_id)
        return given

    def take_item(self, item_id: int, count: int = 1) -> int:
        """The leader takes a thing out (for the clan's level); how many came."""
        s = self.session
        self.refusal = ""
        wh, _ = self._open("withdraw")
        stack = next((i for i in (wh or {}).get("items", []) if i["item_id"] == item_id), None)
        if stack is None:
            self.refusal = "the thing is not in the clan's warehouse"
            if wh is not None:
                self._seen(wh)
            return 0
        self._seen(wh)
        before = s.item_count(item_id)
        count = min(int(count), int(stack["count"]))
        s.transact(packets.build_warehouse_withdraw([(stack["object_id"], count)]))
        s.wait_until(lambda: s.item_count(item_id) > before, 4.0)
        taken = s.item_count(item_id) - before
        if taken:
            self.items[item_id] = max(self.items.get(item_id, 0) - taken, 0)
        else:
            self.refusal = "the server gave no thing (only the leader takes from the clan's warehouse)"
        log.info("Clan warehouse: took %d of item %d", taken, item_id)
        return taken

    def take(self, amount: int) -> int:
        """The leader takes ``amount`` adena out (for the clan's level); what came."""
        s = self.session
        self.refusal = ""
        wh, _ = self._open("withdraw")
        purse = next((i for i in (wh or {}).get("items", []) if i["item_id"] == ADENA), None)
        if purse is None:
            self.refusal = "no adena in the clan's warehouse"
            return 0
        amount = min(int(amount), int(purse["count"]))
        before = s.adena
        s.transact(packets.build_warehouse_withdraw([(purse["object_id"], amount)]))
        s.wait_until(lambda: s.adena > before, 4.0)
        taken = s.adena - before
        self._seen(wh)
        self.adena, self.seen_at = int(purse["count"]) - taken, time.time()
        if not taken:
            self.refusal = "the server gave no adena (only the leader takes from the clan's warehouse)"
        log.info("Clan warehouse: took %d adena", taken)
        return taken

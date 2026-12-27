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


class ClanBank:
    """The character at the clan's warehouse."""

    def __init__(self, session: Session, traveller: Traveller, trader: Trader):
        self.session = session
        self.traveller = traveller
        self.trader = trader
        #: adena of the clan as the leader saw it last (``None``: never looked), and when
        self.adena: int | None = None
        self.seen_at = 0.0
        self.refusal = ""

    def keeper(self) -> int | None:
        """The warehouse keeper to go to."""
        return self.traveller.nearest_type("Warehouse")

    def give(self, amount: int) -> int:
        """Put ``amount`` adena into the clan's warehouse; what went in."""
        s = self.session
        self.refusal = ""
        amount = min(int(amount), s.adena - DEPOSIT_FEE)
        npc_id = self.keeper()
        if amount <= 0 or npc_id is None:
            self.refusal = "nothing to give" if amount <= 0 else "no warehouse keeper near"
            return 0
        wh = self.trader._warehouse(npc_id, "deposit", clan=True)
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

    def look(self) -> int | None:
        """The leader looks how much adena the clan has (``None``: the warehouse did not open)."""
        npc_id = self.keeper()
        if npc_id is None:
            return None
        wh = self.trader._warehouse(npc_id, "withdraw", clan=True)
        if wh is None:
            # an empty warehouse opens no list: the server only says that nothing is deposited
            self.adena, self.seen_at = 0, time.time()
            return 0
        self.adena = sum(int(i["count"]) for i in wh["items"] if i["item_id"] == ADENA)
        self.seen_at = wh["received"]
        return self.adena

    def take(self, amount: int) -> int:
        """The leader takes ``amount`` adena out (for the clan's level); what came."""
        s = self.session
        self.refusal = ""
        npc_id = self.keeper()
        wh = self.trader._warehouse(npc_id, "withdraw", clan=True) if npc_id is not None else None
        purse = next((i for i in (wh or {}).get("items", []) if i["item_id"] == ADENA), None)
        if purse is None:
            self.refusal = "no adena in the clan's warehouse"
            return 0
        amount = min(int(amount), int(purse["count"]))
        before = s.adena
        s.transact(packets.build_warehouse_withdraw([(purse["object_id"], amount)]))
        s.wait_until(lambda: s.adena > before, 4.0)
        taken = s.adena - before
        self.adena, self.seen_at = int(purse["count"]) - taken, time.time()
        if not taken:
            self.refusal = "the server gave no adena (only the leader takes from the clan's warehouse)"
        log.info("Clan warehouse: took %d adena", taken)
        return taken

"""
Buying from and selling to NPC merchants: open the merchant's dialog, take its Buy / Sell link and answer the
BuyList / SellList the server shows. What a merchant sells and for how much comes from the buylist table; the live
list confirms it (the price there includes the tax).
"""

from __future__ import annotations

import logging
import math
import re
import statistics
import time

from l2_client import packets

from .dialog import Talker
from .journal import REFUSED, judge_result, recorded
from .session import Dialog, Session
from .travel import Traveller

log = logging.getLogger(__name__)

ADENA = 57
#: the prices of a town over the reference ones until its lists were seen: a castle takes up to 15-25 %
TAX = 1.2
#: how long a sale waits for the ItemList that takes the sold items out (the server sends it 0.25 s late)
SOLD_GONE_S = 2.0


class Trader:
    """Buys from and sells to NPC merchants."""

    def __init__(self, session: Session, traveller: Traveller, talker: Talker):
        self.session = session
        self.traveller = traveller
        self.talker = talker
        #: NPCs of the Warehouse type without a private warehouse (a freightman)
        self.no_warehouse: set[int] = set()
        #: keepers whose page has no clan warehouse (the freightmen)
        self.no_clan_warehouse: set[int] = set()
        #: the last visit came as far as the warehouse: without a list it is empty, else nobody knows
        self.warehouse_asked = False
        #: a crafter's memory of its warehouse (:class:`~.craft.stockroom.Stockroom`), told what goes in and out
        self.stockroom = None
        #: merchant -> its prices over the reference ones (the castle's tax), as its lists showed
        self.markup: dict[int, float] = {}

    def price(self, npc_id: int, base: float) -> int:
        """What ``npc_id`` asks for goods of the ``base`` price: with its tax, a likely one until a list was seen."""
        return math.ceil(base * self.markup.get(npc_id, TAX))

    def _open(self, npc_id: int, pattern: str, answer: str) -> dict | None:
        """Talk to the merchant and follow links matching ``pattern`` until the ``answer`` list arrives."""
        s, t = self.session, self.talker
        dialog: Dialog | None = self.traveller.visit(npc_id)
        asked = time.time()
        for _ in range(3):
            link = t.choose(dialog, pattern)
            if link is None:
                link = t.choose(dialog, r"^(buy|sell|trade|purchase)", r"merchant/")
            if link is None:
                log.warning("%s offers no %s link", s.knowledge.npc_name(npc_id), answer)
                return None
            def got(since: float = asked) -> bool:
                return (getattr(s, answer) or {}).get("received", 0) >= since

            dialog = t.follow(link, expect=lambda: got() or (s.dialog is not None and s.dialog.received >= asked))
            if got():
                return getattr(s, answer)
            asked = time.time()
        return None

    def open_list(self, npc_id: int, list_id: int) -> dict | None:
        """The live BuyList ``list_id`` of ``npc_id`` (prices with the tax), without buying."""
        return self._open(npc_id, rf"_Buy {list_id}$", "buy_list")

    @recorded("buy", lambda self, npc_id, wanted, *a, **k: {"npc": npc_id, "items": wanted, "adena": self.session.adena},
              lambda self, result, d: judge_result(self, any(result.values()), d))
    def buy(self, npc_id: int, wanted: dict[int, int], list_id: int | None = None) -> dict[int, int]:
        """
        Buy ``wanted`` (item id -> count) from ``npc_id`` (its list ``list_id``, else the one with the most of it) as far
        as the adena reach, in the order of ``wanted``. Returns what was bought.
        """
        s = self.session
        if list_id is None:  # some have dyes on the first list and the potions on the second
            held: dict[int, int] = {}
            for row in s.knowledge.buylists_of(npc_id):
                if row["item_id"] in wanted:
                    held[int(row["list_id"])] = held.get(int(row["list_id"]), 0) + 1
            list_id = max(sorted(held), key=held.get) if held else None
        shop = self._open(npc_id, rf"_Buy {list_id}$" if list_id else r"_Buy\b", "buy_list")
        if shop is None:
            return {}
        prices = {i["item_id"]: i["price"] for i in shop["items"]}
        ratios = [p / s.knowledge.item_price(i) for i, p in prices.items() if s.knowledge.item_price(i) >= 100]
        if ratios:
            self.markup[npc_id] = statistics.median(ratios)
        adena, order = s.adena, []
        for item_id, count in wanted.items():
            price = prices.get(item_id)
            if price is None:
                log.warning("%s does not sell %s", s.knowledge.npc_name(npc_id), s.knowledge.item_name(item_id))
                continue
            count = min(count, adena // max(price, 1))
            if count > 0:
                order.append((item_id, count))
                adena -= count * price
        if not order:
            s.journal.hint(REFUSED, "too little adena or not on the list")
            return {}
        before = {i: s.item_count(i) for i, _ in order}
        asked = time.time()
        s.transact(packets.build_request_buy_item(shop["list_id"], order))
        s.wait_until(lambda: any(s.item_count(i) > before[i] for i, _ in order), 4.0)
        bought = {i: s.item_count(i) - before[i] for i, _ in order}
        log.info("Bought from %s: %s", s.knowledge.npc_name(npc_id),
                 {s.knowledge.item_name(i): c for i, c in bought.items()})
        s.journal.tell(bought=[[i, c, prices[i]] for i, c in bought.items() if c > 0])
        if not any(bought.values()):  # what the server said instead (weight, slots, ...)
            log.warning("Nothing bought from %s; system messages %s", s.knowledge.npc_name(npc_id),
                        [m for t, m in s.system_messages if t >= asked])
        return bought

    @recorded("sell", lambda self, npc_id, *a, **k: {"npc": npc_id})
    def sell(self, npc_id: int, keep: set[int]) -> int:
        """Sell everything the merchant buys except ``keep`` (item ids) and equipped items; return the adena earned."""
        s = self.session
        shop = self._open(npc_id, r"_Sell\b|\bsell\b", "sell_list")
        if shop is None:
            return 0
        equipped = {i.get("object_id") for i in s.char.items if i.get("equipped")}
        order = [(i["object_id"], i["item_id"], i["count"]) for i in shop["items"]
                 if i["item_id"] not in keep and i["item_id"] != ADENA and i["object_id"] not in equipped
                 and i["price"] > 0]
        if not order:
            s.journal.hint(REFUSED, "nothing to sell")
            return 0
        before, sold = s.adena, {object_id for object_id, _, _ in order}
        s.transact(packets.build_request_sell_item(order))
        s.wait_until(lambda: s.adena > before, 4.0)
        # The server takes the sold items out with a whole ItemList a quarter of a second after the adena's
        # InventoryUpdate: until it arrives the client still lists them, and what comes next (the next sale, the
        # warehouse) would count on them.
        if s.adena > before:
            s.wait_until(lambda: not any(i.get("object_id") in sold for i in s.char.items), SOLD_GONE_S)
        log.info("Sold to %s: %s for %d adena", s.knowledge.npc_name(npc_id),
                 [s.knowledge.item_name(i) for _, i, _ in order], s.adena - before)
        if s.adena > before:
            s.journal.tell(sold=[[i["item_id"], i["count"], i["price"]] for i in shop["items"] if i["object_id"] in sold])
        return s.adena - before


    def _warehouse(self, npc_id: int, kind: str, clan: bool = False) -> dict | None:
        """
        Open the private warehouse of ``npc_id`` for ``kind`` (``deposit`` or ``withdraw``); ``clan``: the warehouse
        of the character's clan instead (every member puts in, the leader takes out).
        """
        s, t = self.session, self.talker
        self.warehouse_asked = False
        dialog = self.traveller.visit(npc_id)
        which = "C" if clan else "P"
        pattern = rf"_Deposit{which}$" if kind == "deposit" else rf"_Withdraw{which}$"
        link = t.choose(dialog, pattern)
        if link is None and (page := t.choose(dialog, r"clan warehouse" if clan else r"private warehouse")) is not None:
            link = t.choose(t.follow(page), pattern)  # e.g. Heine, Floran, Schuttgart: a page of its own
        if link is None:
            log.warning("%s offers no %s warehouse", s.knowledge.npc_name(npc_id), "clan" if clan else "private")
            if not clan:
                self.no_warehouse.add(npc_id)
            elif dialog is not None:
                self.no_clan_warehouse.add(npc_id)
            s.journal.hint(REFUSED, "no clan warehouse here" if clan else "no private warehouse here")
            return None
        asked = time.time()
        t.follow(link, expect=lambda: (s.warehouse or {}).get("received", 0) >= asked
                 or (s.dialog is not None and s.dialog.received >= asked))
        self.warehouse_asked = True
        wh = s.warehouse
        return wh if wh and wh["received"] >= asked and wh["kind"] == kind else None

    @recorded("deposit", lambda self, npc_id, item_ids: {"npc": npc_id, "items": sorted(item_ids)})
    def deposit(self, npc_id: int, item_ids: set[int]) -> list[int]:
        """Put the carried items of ``item_ids`` (all of each stack) into the private warehouse; the ids stored."""
        s = self.session
        wh = self._warehouse(npc_id, "deposit")
        if wh is None:
            return []
        order = [(i["object_id"], i["count"]) for i in wh["items"] if i["item_id"] in item_ids]
        if not order:
            s.journal.hint(REFUSED, "none of the items there")
            return []
        ids = [i["item_id"] for i in wh["items"] if i["item_id"] in item_ids]
        before = {i: s.item_count(i) for i in ids}
        s.transact(packets.build_warehouse_deposit(order))
        s.wait_until(lambda: any(s.item_count(i) < before[i] for i in ids), 4.0)
        stored = [i for i in ids if s.item_count(i) < before[i]]
        if self.stockroom is not None:
            for i in dict.fromkeys(stored):
                self.stockroom.moved(i, before[i] - s.item_count(i))
        log.info("Deposited at %s: %s", s.knowledge.npc_name(npc_id), [s.knowledge.item_name(i) for i in stored])
        return stored

    @recorded("exchange", lambda self, npc_id, item_id, *a, **k: {"npc": npc_id, "item": item_id})
    def exchange(self, npc_id: int, item_id: int, link: str = r"multisell") -> bool:
        """
        Get ``item_id`` from the multisell of ``npc_id`` (e.g. a weapon for newbie or shadow coupons): the first
        entry that gives it and whose ingredients the character carries. ``link``: pattern of the dialog's link.
        """
        s = self.session
        shop = self._open(npc_id, link, "multisell")
        if shop is None:
            return False
        s.wait_until(lambda: s.multisell["finished"], 2.0)  # a long list comes in several packets
        offers = [e for e in s.multisell["entries"] if any(p["item_id"] == item_id for p in e["products"])]
        entry = next((e for e in offers if all(s.item_count(i["item_id"]) >= i["count"] for i in e["ingredients"])), None)
        if entry is None:
            s.journal.hint(REFUSED, "cannot pay for it" if offers else "not on the list")
            return False
        before = s.item_count(item_id)
        s.transact(packets.build_multisell_choose(shop["list_id"], entry["id"]))
        got = s.wait_until(lambda: s.item_count(item_id) > before, 4.0)
        log.info("Exchange at %s for %s: %s", s.knowledge.npc_name(npc_id), s.knowledge.item_name(item_id),
                 "done" if got else "nothing")
        return got

    @recorded("withdraw", lambda self, npc_id, item_ids: {"npc": npc_id, "items": sorted(item_ids)})
    def withdraw(self, npc_id: int, item_ids: set[int]) -> list[int]:
        """Take the stored items of ``item_ids`` (whole stacks) out of the private warehouse; the ids taken."""
        s = self.session
        wh = self._warehouse(npc_id, "withdraw")
        if wh is None:
            return []
        if self.stockroom is not None:
            self.stockroom.seen(wh["items"])
        order = [(i["object_id"], i["count"]) for i in wh["items"] if i["item_id"] in item_ids]
        if not order:
            s.journal.hint(REFUSED, "none of the items there")
            return []
        ids = [i["item_id"] for i in wh["items"] if i["item_id"] in item_ids]
        before = {i: s.item_count(i) for i in ids}
        s.transact(packets.build_warehouse_withdraw(order))
        s.wait_until(lambda: any(s.item_count(i) > before[i] for i in ids), 4.0)
        taken = [i for i in ids if s.item_count(i) > before[i]]
        if self.stockroom is not None:
            for i in dict.fromkeys(taken):
                self.stockroom.moved(i, before[i] - s.item_count(i))
        log.info("Withdrew at %s: %s", s.knowledge.npc_name(npc_id), [s.knowledge.item_name(i) for i in taken])
        return taken


def matches(text: str, *patterns: str) -> bool:
    return any(re.search(p, text, re.I) for p in patterns)

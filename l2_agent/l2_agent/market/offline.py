"""
The offline store: at the end of a session the character puts up a store and leaves the game, and the store stays (the
server: ``OfflineTradeEnable``, ``RestoreOffliners``, also over a restart). When the character comes back the server
lets the store go (the new login kicks it); the character counts what went and for how much.

What was left is kept in ``<market dir>/offline/<agent>.json`` until the character is back: the server says nothing
to a player who is not there, so the bag and the adena before and after tell what sold.
"""

from __future__ import annotations

import json
import logging
import time
from itertools import combinations_with_replacement
from pathlib import Path

from ..craft.service import QUEUE

log = logging.getLogger(__name__)

#: adena
ADENA = 57



def jobs_for(earned: int, fees: list[int]) -> int:
    """
    The fewest jobs that bring ``earned``, up to QUEUE: that many customers and more make the crafter busy all the same. 12 runs for
    250 come as 3000 adena, one costly one as its own fee.
    """
    if earned <= 0:
        return 0
    return next((n for n in range(1, QUEUE) if any(sum(c) == earned for c in combinations_with_replacement(set(fees), n))),
                QUEUE if earned >= min(fees) * QUEUE else 1)


class OfflineShop:
    """The offline store of one character, over the market desk's store."""

    def __init__(self, desk, path: Path):
        self.desk = desk
        self.path = path
        #: what the last return found (the mind's status shows it)
        self.returned: dict | None = None
        #: a crafter with nothing to sell leaves a craft store
        self.crafts = False

    # -- what is left -------------------------------------------------------

    @property
    def left(self) -> dict | None:
        """The store left in the game, while the character is away."""
        if not self.path.exists():
            return None
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return None

    def _keep(self, state: dict | None) -> None:
        if state is None:
            self.path.unlink(missing_ok=True)
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False))
        tmp.replace(self.path)

    # -- leaving ------------------------------------------------------------

    def goods(self) -> list[tuple[int, int, int]]:
        """(item id, count, price) worth an offline store: the batches decided for the own store when sitting is free."""
        self.desk.plan(write=True, offline=True)
        return self.desk.sell_items()

    def wanted(self) -> bool:
        """A market in reach and something worth putting up."""
        return self.desk.market_spot() is not None and (bool(self.goods()) or self.serves())

    def serves(self) -> bool:
        """It is a crafter that works for others, and has something to offer them."""
        return self.crafts and self.desk.service is not None and bool(self.desk.service.offers())

    def leave(self, kind: str = "sell", items: list[tuple[int, int, int]] | None = None,
              title: str | None = None) -> bool:
        """
        Open a store (``items``: item id, count, price; a sell store without them: the goods decided for it) and leave
        the game with it open. ``False`` when no store opened or the server kept the character in the game (then the
        store is closed again).
        """
        desk = self.desk
        if kind == "sell" and not items and not (items := self.goods()) and self.serves():
            kind = "craft"
        s, shop = desk.session, desk.craft_shop if kind == "craft" else desk.shop
        if kind == "craft":
            opened = desk.open_service()
        elif kind == "buy":
            opened = bool(items) and desk.open_buy(items, title)
        else:
            opened = desk.open_sell(items, title)
        if not opened:
            return False
        state = {"left_at": time.time(), "kind": kind, "listed": shop.listed, "adena": s.adena,
                 "bag": {str(i["item_id"]): s.item_count(i["item_id"]) for i in shop.listed},
                 "at": [int(c) for c in s.position], "name": getattr(s.conn, "character_name", "")}
        self._keep(state)
        if not s.leave():
            log.warning("The server kept the character in the game: no offline store")
            shop.close()
            self._keep(None)
            return False
        desk.prices.save()
        desk.log.write("offline_leave", store=kind, items=shop.listed, at=state["at"], carried=state["adena"])
        log.info("Left an offline %s store: %s", kind, shop.listed)
        return True

    # -- coming back --------------------------------------------------------

    def back(self) -> dict | None:
        """
        Back in the game after an offline store: what sold (or was bought) and for how much, into the market data set
        and the price book; ``None`` when no store was left.
        """
        state = self.left
        if state is None:
            return None
        desk = self.desk
        s = desk.session
        sell = state["kind"] != "buy"
        deals = []
        hours = (time.time() - state["left_at"]) / 3600.0
        for item in state["listed"] if state["kind"] != "craft" else ():  # what it made for others never was in its bag
            item_id, before = item["item_id"], int(state["bag"].get(str(item["item_id"]), 0))
            moved = (before - s.item_count(item_id)) if sell else (s.item_count(item_id) - before)
            moved = max(min(moved, int(item["count"])), 0)
            if moved:
                deals.append({"item_id": item_id, "count": moved, "price": int(item["price"])})
                desk.prices.see(item_id, int(item["price"]), "deal", state.get("name", ""), moved)
        earned = s.adena - int(state["adena"])
        if state["kind"] == "craft":
            if desk.service is not None and state["listed"]:  # the server tells it nothing of the jobs: the fees do
                desk.service.stayed(hours * 3600.0, [{}] * jobs_for(earned, [int(i["price"]) for i in state["listed"]]))
        elif sell:  # the hours offline count on the shelf clock of what it listed
            desk.shelved(state["listed"], hours, {d["item_id"] for d in deals})
        summary = {"store": state["kind"], "hours": round(hours, 2), "deals": deals,
                   "adena": earned, "listed": state["listed"]}
        desk.log.write("offline_back", **summary)
        desk.prices.save()
        self._keep(None)
        self.returned = summary
        log.info("Back from an offline %s store after %.1f h: %s, adena %+d", state["kind"], hours, deals,
                 summary["adena"])
        return summary

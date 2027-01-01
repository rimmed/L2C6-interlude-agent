"""
Other players' stores: which stand near, what they sell or buy for how much, buying from and selling to them.

Every list looked at goes into the character's PriceBook (``ask`` from a sell store, ``bid`` from a buy store), so a
walk over the market teaches it the prices.
"""

from __future__ import annotations

import logging
import math
import time
from typing import Callable

from l2_client import packets

from .journal import MarketLog
from .prices import PriceBook

log = logging.getLogger(__name__)

#: a store is clicked from this close (the server walks the rest; a deal needs 150)
NEAR = 80.0
#: with no way right up to it, a click from here still opens it
OPENS_FROM = 240.0
#: a store's list looked at this long ago is looked at again; so long after when it still stands there with the same title: some
#: of it may be sold by then
LOOK_AGAIN_S, SAME_S = 600.0, 3600.0
KIND_OF = {packets.STORE_SELL: "sell", packets.STORE_PACKAGE_SELL: "sell", packets.STORE_BUY: "buy",
           packets.STORE_MANUFACTURE: "craft"}


class ShopBrowser:
    """Looks into, buys from and sells to the private stores around one character."""

    def __init__(self, session, walk: Callable[[float, float], bool], prices: PriceBook, log_: MarketLog | None = None):
        self.session = session
        #: walks the character to (x, y); whether it got there
        self.walk = walk
        self.prices = prices
        self.log = log_
        #: store owner -> when its list was looked at last
        self.looked: dict[int, float] = {}
        #: ... and how it stood there then (:meth:`_sign`)
        self.signs: dict[int, tuple] = {}
        #: owner of a sell store -> (when looked at, its items: ``item_id``, ``count``, ``price``)
        self.offers: dict[int, tuple[float, list[dict]]] = {}

    def shops_near(self, kind: str | None = None, radius: float = 3000.0) -> list[dict]:
        """The stores in sight (``kind`` sell / buy / craft), nearest first."""
        s = self.session
        x, y, _ = s.position
        out = []
        for oid, shop in s.shops.items():
            k = KIND_OF.get(shop.get("store"))
            if k is None or kind and k != kind or "x" not in shop:
                continue
            d = math.hypot(shop["x"] - x, shop["y"] - y)
            if d <= radius:
                out.append({"object_id": oid, "kind": k, "distance": round(d), **shop})
        return sorted(out, key=lambda shop: shop["distance"])

    @staticmethod
    def _sign(shop: dict) -> tuple:
        """What tells a store from the next one of the same owner without a look into it: the title and the place."""
        return shop.get("title") or "", shop.get("x"), shop.get("y")

    def visited(self, shop: dict, now: float | None = None) -> None:
        """It looked into the store, or tried to."""
        self.looked[shop["object_id"]], self.signs[shop["object_id"]] = time.time() if now is None else now, self._sign(shop)

    def known(self, shop: dict, now: float | None = None) -> bool:
        """
        Whether it knows what the store has: it looked into it lately, or it stands there still as it did. Nobody can change
        the prices of an open store. 2026-12-30: 6900 of 30000 looks were into a store known already, with the same prices.
        A crafter opens again at the same place under the same title with other fees: its store is looked into sooner.
        """
        now = time.time() if now is None else now
        ago = now - self.looked.get(shop["object_id"], 0.0)
        same = shop.get("kind") != "craft" and self.signs.get(shop["object_id"]) == self._sign(shop)
        return ago <= (SAME_S if same else LOOK_AGAIN_S)

    def look(self, object_id: int) -> dict | None:
        """Walk to the store, open its list and note its prices; the list (``kind`` sell, buy or craft)."""
        s = self.session
        shop = s.shops.get(object_id)
        if not shop or "x" not in shop:
            return None
        if s.distance(shop["x"], shop["y"]) > NEAR * 1.5 and not self.walk(shop["x"], shop["y"]) \
                and s.distance(shop["x"], shop["y"]) > OPENS_FROM:
            log.info("Did not get to the store of %s", shop.get("name"))
            return None
        asked = time.time()

        def opened() -> bool:
            got = s.store_list
            return bool(got) and got["received"] >= asked and got["store_id"] == object_id

        x, y, z = s.position
        s.send(packets.build_action(object_id, x, y, z))  # selects the player ...
        if not s.wait_until(opened, 0.8):
            s.send(packets.build_action(object_id, x, y, z))  # ... and opens its store
        if not s.wait_until(opened, 4.0):
            log.warning("The store of %s did not open", shop.get("name"))
            return None
        got = s.store_list
        self.visited({"object_id": object_id, **shop})
        if got["kind"] == "sell" and not got.get("package"):
            self.offers[object_id] = (time.time(), [{**{k: i[k] for k in ("item_id", "count", "price")},
                                                     **({"plus": i["enchant"]} if i.get("enchant") else {})} for i in got["items"]])
        if got["kind"] == "craft":  # its fees are no prices of things
            if self.log:
                self.log.write("store_seen", owner=shop.get("name"), store="craft", title=shop.get("title", ""),
                               mp=got["mp"], items=got["items"])
            return got
        sighting = "ask" if got["kind"] == "sell" else "bid"
        for item in got["items"]:
            count = item["count"] if got["kind"] == "sell" else item.get("wanted", 0)
            if item.get("enchant"):  # its price tells nothing of the plain piece
                continue
            self.prices.see(item["item_id"], item["price"], sighting, shop.get("name", ""), count)
        if self.log:
            self.log.write("store_seen", owner=shop.get("name"), store=got["kind"], title=shop.get("title", ""),
                           items=[{"item_id": i["item_id"], "count": i["count"] if got["kind"] == "sell"
                                   else i.get("wanted", 0), "price": i["price"]} for i in got["items"]])
        return got

    def buy(self, object_id: int, wanted: dict[int, int], most: dict[int, int] | None = None) -> dict[int, int]:
        """Buy up to ``wanted`` (item id -> count) from a sell store at no more than ``most`` per piece; what was bought."""
        s = self.session
        got = self.look(object_id)
        if not got or got["kind"] != "sell":
            return {}
        most = most or {i: self.prices.most(i) for i in wanted}
        adena, order = s.adena, []
        # the very one that was chosen first: a store may have a plain and an enchanted piece of the same name
        plus = {}
        for item in sorted(got["items"], key=lambda i: i["price"] != most.get(i["item_id"])):
            item_id = item["item_id"]
            if item_id not in wanted or item["price"] > most.get(item_id, 0) or item_id in plus:
                continue
            count = min(item["count"], wanted[item_id], adena // max(item["price"], 1))
            if count > 0:
                order.append((item["object_id"], count, item["price"], item_id))
                if count >= wanted[item_id]:
                    plus[item_id] = int(item.get("enchant") or 0)
                adena -= count * item["price"]
        if not order or got["package"] and len(order) < len(got["items"]):
            return {}
        before = {i: s.item_count(i) for *_, i in order}
        name = self._name(object_id)
        s.transact(packets.build_private_store_buy(object_id, [(o, n, p) for o, n, p, _ in order]))
        s.wait_until(lambda: any(s.item_count(i) > before[i] for i in before), 4.0)
        bought = {i: s.item_count(i) - before[i] for i in before if s.item_count(i) > before[i]}
        self._deals("bought", name, bought, {i: p for _, _, p, i in order}, {i for i, n in plus.items() if n})
        return bought

    def sell_to(self, object_id: int, items: dict[int, int], least: dict[int, int] | None = None) -> dict[int, int]:
        """Sell up to ``items`` (item id -> count) to a buy store that pays at least ``least``; what was sold."""
        s = self.session
        got = self.look(object_id)
        if not got or got["kind"] != "buy":
            return {}
        least = least or {i: self.prices.least(i) for i in items}
        order = []
        for item in got["items"]:
            item_id = item["item_id"]
            mine = s.items_of(item_id)
            if item_id not in items or not mine or item["price"] < least.get(item_id, 0):
                continue
            stack = next((i for i in mine if not i.get("equipped") and not i.get("enchant")), None)
            if stack is None:
                continue
            count = min(int(stack.get("count", 1)), items[item_id], item.get("wanted") or item["count"])
            if count > 0:
                order.append((stack["object_id"], item_id, count, item["price"]))
        if not order:
            return {}
        before = {i: s.item_count(i) for _, i, _, _ in order}
        name = self._name(object_id)
        s.transact(packets.build_private_store_sell(object_id, order))
        since = time.time()
        s.wait_until(lambda: any(d["time"] >= since and d["side"] == "sold" for d in s.store_deals)
                     or any(s.item_count(i) < before[i] for i in before), 4.0)
        s.goods_gone(time.time())
        s.settle_bag()
        sold = {i: before[i] - s.item_count(i) for i in before if s.item_count(i) < before[i]}
        self._deals("sold", name, sold, {i: p for _, i, _, p in order})
        return sold

    def _name(self, object_id: int) -> str:
        """Whose store it is; asked before the deal, as a store that sold out is gone after it."""
        return (self.session.shops.get(object_id) or {}).get("name", "")

    def _deals(self, side: str, name: str, counts: dict[int, int], prices: dict[int, int],
               enchanted: set[int] = frozenset()) -> None:
        for item_id, count in counts.items():
            if item_id not in enchanted:
                self.prices.see(item_id, prices[item_id], "deal", name, count)
            log.info("%s %d x %s at %d from/to %s", side, count, item_id, prices[item_id], name)
            if self.log:
                self.log.write("deal", side=side, **{"with": name}, item_id=item_id, count=count, price=prices[item_id])

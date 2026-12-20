"""
What an item is worth to one character: the NPC price as the floor, the prices it saw on the market, its persona.

Every agent keeps its own book, so two agents see the market differently, as two players do: one has walked the stores
this morning, the other knows only what the merchant pays.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Protocol

#: a merchant pays half of the reference price
NPC_BUYS_AT = 0.5
#: what a merchant asks over the reference price (the castle's tax), until its list was seen
NPC_TAX = 1.2
#: what players pay for a thing nobody has been seen trading, as a share of the reference price. An estimate: crafting
#: materials go for about the reference price between players in Interlude, gear for less
UNSEEN_MARKET = 0.8
#: a price seen this long ago counts half
HALF_LIFE_S = 6 * 3600.0
#: prices older than this are forgotten
FORGET_S = 3 * 24 * 3600.0
#: the sightings kept per item and kind
KEPT = 20
#: kinds of sightings: a sell store asks, a buy store pays, a deal was made, a chat line offered
KINDS = ("ask", "bid", "deal", "chat")


class Knows(Protocol):
    """The item table (:class:`l2_agent.knowledge.Knowledge`)."""

    def item_price(self, item_id: int) -> int: ...


@dataclass
class Seen:
    """A price seen: in a sell store (``ask``), a buy store (``bid``), a deal, a chat line."""

    price: int
    kind: str
    who: str
    time: float
    count: int = 0


class PriceBook:
    """Prices one character knows."""

    def __init__(self, knowledge: Knows, economy: float = 0.5, honesty: float = 0.5, path: Path | None = None,
                 sold_by_npc: Callable[[int], bool] | None = None):
        self.knowledge = knowledge
        #: whether a merchant sells the item: then nobody pays a player more than the merchant asks
        self.sold_by_npc = sold_by_npc or (lambda _item_id: False)
        self.economy = economy
        self.honesty = honesty
        self.path = path
        #: item id -> sightings, newest last
        self.seen: dict[int, list[Seen]] = {}
        if path is not None and path.exists():
            self._load()

    # -- the floor -----------------------------------------------------------

    def reference(self, item_id: int) -> int:
        return int(self.knowledge.item_price(item_id))

    def npc_buys(self, item_id: int) -> int:
        """What a merchant pays for one."""
        return int(self.reference(item_id) * NPC_BUYS_AT)

    def npc_sells(self, item_id: int) -> int:
        """What a merchant asks for one (when it sells it at all)."""
        return math.ceil(self.reference(item_id) * NPC_TAX)

    # -- the market -----------------------------------------------------------

    def see(self, item_id: int, price: int, kind: str, who: str = "", count: int = 0, now: float | None = None) -> None:
        if kind not in KINDS or price <= 0:
            return
        now = time.time() if now is None else now
        rows = self.seen.setdefault(int(item_id), [])
        rows.append(Seen(int(price), kind, who, now, int(count)))
        same = [r for r in rows if r.kind == kind]
        if len(same) > KEPT:
            rows.remove(same[0])

    def _fresh(self, item_id: int, kinds: tuple[str, ...], now: float) -> list[tuple[Seen, float]]:
        return [(r, 0.5 ** ((now - r.time) / HALF_LIFE_S)) for r in self.seen.get(int(item_id), [])
                if r.kind in kinds and now - r.time < FORGET_S]

    def market(self, item_id: int, kinds: tuple[str, ...] = ("ask", "deal"), now: float | None = None) -> float | None:
        """The freshness-weighted mean of the prices seen of ``kinds``; ``None`` when none was seen."""
        rows = self._fresh(item_id, kinds, time.time() if now is None else now)
        weight = sum(w for _, w in rows)
        return sum(r.price * w for r, w in rows) / weight if weight > 0 else None

    def confidence(self, item_id: int, now: float | None = None) -> float:
        """0 when nothing was seen, towards 1 with several fresh sightings."""
        rows = self._fresh(item_id, KINDS, time.time() if now is None else now)
        return 1.0 - math.exp(-sum(w for _, w in rows) / 2.0)

    def best_bid(self, item_id: int, now: float | None = None, within_s: float = 1800.0) -> Seen | None:
        """The buy store that paid the most of late."""
        now = time.time() if now is None else now
        bids = [r for r in self.seen.get(int(item_id), []) if r.kind == "bid" and now - r.time < within_s]
        return max(bids, key=lambda r: r.price) if bids else None

    def value(self, item_id: int, now: float | None = None) -> float:
        """What one is worth between players, as this character believes: the market it saw over the estimate."""
        guess = max(self.reference(item_id) * UNSEEN_MARKET, self.npc_buys(item_id))
        seen = self.market(item_id, now=now)
        if seen is None:
            return guess
        trust = self.confidence(item_id, now)
        return max(trust * seen + (1.0 - trust) * guess, self.npc_buys(item_id))

    # -- the persona's prices -------------------------------------------------

    @property
    def greed(self) -> float:
        """How far over the value it asks: a keen trader and a sly one more (0.0-0.35)."""
        return 0.15 * self.economy + 0.2 * (1.0 - self.honesty)

    def ask(self, item_id: int, now: float | None = None) -> int:
        """The price per piece it puts on its own sell store: never below what a merchant pays."""
        price = self.value(item_id, now) * (1.0 + self.greed)
        return max(int(round(price)), self.npc_buys(item_id) + 1)

    def bid(self, item_id: int, now: float | None = None) -> int:
        """The price per piece it pays in its own buy store: under the value, over what a merchant pays."""
        price = self.value(item_id, now) * (0.85 - self.greed)
        return max(int(round(price)), self.npc_buys(item_id) + 1)

    def least(self, item_id: int, now: float | None = None) -> int:
        """The least it takes when it sells to someone's buy store."""
        return max(int(self.value(item_id, now) * (0.55 + 0.25 * self.economy)), self.npc_buys(item_id))

    def most(self, item_id: int, now: float | None = None) -> int:
        """The most it pays in someone's sell store: about the value (a keen trader less), never over the merchant."""
        most = self.value(item_id, now) * (1.15 - 0.2 * self.economy)
        if self.sold_by_npc(item_id):
            most = min(most, self.npc_sells(item_id))
        return int(most)

    # -- kept between runs ----------------------------------------------------

    def save(self) -> None:
        if self.path is None:
            return
        now = time.time()
        data = {str(i): [asdict(r) for r in rows if now - r.time < FORGET_S] for i, rows in self.seen.items()}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(self.path)

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return
        self.seen = {int(i): [Seen(**r) for r in rows] for i, rows in data.items()}

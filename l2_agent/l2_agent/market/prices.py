"""
What an item is worth to one character: the NPC price as the floor, the prices it saw on the market, its persona.

Every agent keeps its own book, so two agents see the market differently, as two players do: one has walked the stores
this morning, the other knows only what the merchant pays.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Protocol

from .relevance import importance

#: a merchant pays half of the reference price
NPC_BUYS_AT = 0.5
#: what a merchant asks over the reference price (the castle's tax), until its list was seen
NPC_TAX = 1.2
#: what players pay for a thing nobody has been seen trading, as a share of the reference price. An estimate: crafting
#: materials go for about the reference price between players in Interlude, gear for less
UNSEEN_MARKET = 0.8
#: how a price is forgotten (the forgetting curve): a sighting's weight halves every half-life. The half-life is this
#: for an average memory and an average sighting; a good memory, an own deal, an item seen often and a dear item are
#: remembered longer (estimates until the market data tells)
HALF_LIFE_S = 24 * 3600.0
#: an own deal and a chat line, against a store seen
KIND_MEMORY = {"deal": 3.0, "ask": 1.0, "bid": 1.0, "chat": 0.5}
#: each earlier sighting of the item lengthens the half-life by this share (up to REPEATS_MOST of them)
REPEAT_GAIN, REPEATS_MOST = 0.25, 8
#: a sighting weighing less than this is gone
FORGET_WEIGHT = 0.05
#: items remembered at all: a poor memory, a good one (the least important go first)
CAPACITY = (50, 150)
#: a new price this far from an older one (share) puts the old one out, when the old is older than CONTRADICT_AFTER_S
CONTRADICT, CONTRADICT_AFTER_S = 0.3, 600.0
#: how wrong a poor memory is about what the merchant pays and asks (share, fixed per agent and item)
NPC_NOISE = 0.15
#: what a sell store's ask tells of the value: asks are a little over it (the sellers' greed)
ASK_DISCOUNT = 0.88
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
                 sold_by_npc: Callable[[int], bool] | None = None, memory: float = 0.5, seed: str = "",
                 relevance: Callable[[int, bool], float] | None = None, importance_mode: str = "relevance"):
        self.knowledge = knowledge
        #: (item id, own deal) -> 0-1, what the item means to the character (:mod:`.relevance`); none: all alike
        self.relevance = relevance
        #: "relevance" keeps what the character needs; "freshness" (the old rule, for comparison) the freshest and dear
        self.importance_mode = importance_mode
        #: 0-1: how well the character remembers prices (the persona: orderly and keen on trading remember better)
        self.memory = memory
        self.seed = seed or (path.stem if path is not None else "")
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
        """The item's reference price as this character knows it: a poor memory is a little off, always alike."""
        price = int(self.knowledge.item_price(item_id))
        if price <= 0 or self.memory >= 1.0:
            return price
        digest = hashlib.blake2b(f"{self.seed}/{item_id}".encode(), digest_size=4).digest()
        off = (int.from_bytes(digest, "little") / 0xFFFFFFFF * 2.0 - 1.0) * NPC_NOISE * (1.0 - self.memory)
        return max(int(round(price * (1.0 + off))), 1)

    def npc_buys(self, item_id: int) -> int:
        """What a merchant pays for one."""
        return int(self.reference(item_id) * NPC_BUYS_AT)

    def npc_sells(self, item_id: int) -> int:
        """What a merchant asks for one (when it sells it at all)."""
        return math.ceil(self.reference(item_id) * NPC_TAX)

    # -- the market -----------------------------------------------------------

    def see(self, item_id: int, price: int, kind: str, who: str = "", count: int = 0, now: float | None = None) -> None:
        """
        A price seen. One far from what the character remembered puts the old memory out (the market moved), it is not
        averaged with it; the memory forgets what weighs too little and holds only so many items.
        """
        if kind not in KINDS or price <= 0:
            return
        now = time.time() if now is None else now
        rows = self.seen.setdefault(int(item_id), [])
        side = ("bid",) if kind == "bid" else ("ask", "deal", "chat")
        rows[:] = [r for r in rows if not (r.kind in side and now - r.time > CONTRADICT_AFTER_S
                                           and abs(r.price - price) > CONTRADICT * price)]
        rows.append(Seen(int(price), kind, who, now, int(count)))
        same = [r for r in rows if r.kind == kind]
        if len(same) > KEPT:
            rows.remove(same[0])
        self.forget(now)

    def unsold(self, item_id: int, price: int, now: float | None = None) -> None:
        """Nobody bought at ``price``: what made the character believe in it (prices at it or over) is wrong."""
        rows = self.seen.get(int(item_id))
        if rows:
            rows[:] = [r for r in rows if not (r.kind in ("ask", "deal", "chat") and r.price >= price)]

    def half_life(self, item_id: int, kind: str) -> float:
        """How long a sighting of ``kind`` of the item takes to weigh half."""
        repeats = min(len(self.seen.get(int(item_id), [])), REPEATS_MOST)
        dear = 1.0 + 0.15 * math.log10(max(self.knowledge.item_price(item_id), 1))
        return HALF_LIFE_S * (0.4 + 1.2 * self.memory) * KIND_MEMORY.get(kind, 1.0) * (1.0 + REPEAT_GAIN * repeats) * dear

    def weight(self, item_id: int, row: Seen, now: float) -> float:
        return 0.5 ** (max(now - row.time, 0.0) / self.half_life(item_id, row.kind))

    @property
    def capacity(self) -> int:
        return int(CAPACITY[0] + (CAPACITY[1] - CAPACITY[0]) * self.memory)

    def forget(self, now: float | None = None) -> None:
        """Drop the sightings that weigh too little, then the least important items over the capacity."""
        now = time.time() if now is None else now
        for item_id in list(self.seen):
            rows = [r for r in self.seen[item_id] if self.weight(item_id, r, now) >= FORGET_WEIGHT]
            if rows:
                self.seen[item_id] = rows
            else:
                del self.seen[item_id]
        if len(self.seen) > self.capacity:
            for item_id in sorted(self.seen, key=lambda i: self.importance(i, now))[:len(self.seen) - self.capacity]:
                del self.seen[item_id]

    def importance(self, item_id: int, now: float | None = None) -> float:
        """What the item's prices are worth keeping when the memory is full: the least important go first."""
        now = time.time() if now is None else now
        rows = self.seen.get(int(item_id), [])
        strength = sum(self.weight(item_id, r, now) for r in rows)
        price = self.knowledge.item_price(item_id)
        if self.importance_mode == "freshness":
            return strength * (1.0 + math.log10(max(price, 1)))
        own_deal = any(r.kind == "deal" for r in rows)
        rel = self.relevance(int(item_id), own_deal) if self.relevance is not None else (0.2 if own_deal else 0.0)
        return importance(strength, rel, price)

    def _fresh(self, item_id: int, kinds: tuple[str, ...], now: float) -> list[tuple[Seen, float]]:
        rows = [(r, self.weight(item_id, r, now)) for r in self.seen.get(int(item_id), []) if r.kind in kinds]
        return [(r, w) for r, w in rows if w >= FORGET_WEIGHT]

    def market(self, item_id: int, kinds: tuple[str, ...] = ("ask", "deal"), now: float | None = None) -> float | None:
        """
        The freshness-weighted mean of the prices seen of ``kinds``; ``None`` when none was seen. What a store asks is
        a wish, not a price paid: it counts at ASK_DISCOUNT and half as much as a deal, so the sellers' asks do not
        push one another up.
        """
        rows = self._fresh(item_id, kinds, time.time() if now is None else now)
        rows = [(r.price * (ASK_DISCOUNT if r.kind == "ask" else 1.0), w * (0.5 if r.kind == "ask" else 1.0))
                for r, w in rows]
        weight = sum(w for _, w in rows)
        return sum(p * w for p, w in rows) / weight if weight > 0 else None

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
        self.forget()
        data = {str(i): [asdict(r) for r in rows] for i, rows in self.seen.items()}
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
        self.forget()  # what faded while the character was away

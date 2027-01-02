"""
What an item is worth to one character: the NPC price as the floor, the prices it saw on the market, its persona.

Every agent keeps its own book, so two agents see the market differently, as two players do: one has walked the stores
this morning, the other knows only what the merchant pays.
"""

from __future__ import annotations

import hashlib
import math
import time
from dataclasses import asdict, dataclass
from typing import Callable, Protocol

from ..knowledge import Cost
from ..store import Record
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
KIND_MEMORY = {"deal": 3.0, "ask": 1.0, "bid": 1.0, "chat": 0.5, "wtb": 0.5}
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
#: what loot is asked at when the buyers count their adena: gear without a grade, which every merchant has, and materials, for
#: which the crafters offer 0.87 of the reference. About its value, a greedy seller a little over it and an honest one under it: from the first share, by the second one's part of
#: the greed. 2026-12-30: at 0.96 of the reference 47 of 1290 were sold and somebody paid in 29 % of the cases, at 0.8 in 83 %;
#: materials at 1.04 found 4 buyers for 2014
PLAIN_ASK, PLAIN_GREED = 0.88, 0.6
#: the sightings kept per item and kind
KEPT = 20
#: the value from the latest sightings: two or more prices of the last CONSENSUS_H hours that agree (within
#: CONSENSUS_AGREE of their median) are trusted at CONSENSUS_TRUST over the reference price (the market moved; the
#: offline simulation, docs/price_memory_sim.md, found this the quickest to follow a jump without more error)
CONSENSUS_H, CONSENSUS_AGREE, CONSENSUS_TRUST = 24.0, 0.15, 0.9
#: what asks and chat lines alone may make of the value: this much over the reference price, the last deal remembered
#: or the best bid, whichever is higher (asks seen of one another do not drive the price up)
ASK_CEILING = 1.1
#: the shelf clock: an item in the character's store (online and offline added up) without a single sale for this long
#: is marked down by MARKDOWN and the clock starts again, at most MARKDOWN_MOST times until it sells. The time is the
#: longer of SHELF_MIN_H and SHELF_DEALS times the usual time between the deals the character remembers of it; a rare
#: one (no deals remembered and dear or of a high grade) waits SHELF_RARE_H. Estimates, a week of market logs will tell
SHELF_MIN_H, SHELF_DEALS, SHELF_RARE_H = 24.0, 3.0, 168.0
MARKDOWN, MARKDOWN_MOST = 0.05, 4
#: gear: one piece among hundreds, for the few it fits, who pay about 0.7 of the reference price (at most 0.8-1.0) while
#: it is offered at 0.96: of 59 offers in the run of 2026-12-26 none was within the usual buyer's limit, 20 within the
#: most eager one's. So it is marked down by more after an hour in the store (a trader waits longer, an indifferent one
#: less), down to what the merchant pays: 37 of the 59 are within somebody's limit after one step, 50 after two
GEAR_SHELF_H, GEAR_MARKDOWN, GEAR_MARKDOWN_MOST = 1.0, 0.1, 6
#: what "wanted" lines with a price do to the own ask for gear: it comes down towards this over the best of them (they
#: begin low), one player's line half of the way, two players' two thirds
WANTED, WANTED_OVER = "wtb", 1.1
#: of the room between the least and the most a thing is worth in resources and time a buyer goes this far, a thrifty one less
#: (estimates)
GOES_TO, THRIFT_TAKES = 0.75, 0.5
#: an item this dear (reference price) is rare on the market
DEAR_FROM = 100_000
#: kinds of sightings: a sell store asks, a buy store pays, a deal was made, a chat line offered
KINDS = ("ask", "bid", "deal", "chat")


class Knows(Protocol):
    """The item table (:class:`l2_agent.knowledge.Knowledge`)."""

    def item_price(self, item_id: int) -> int: ...


@dataclass
class Seen:
    """A price seen: in a sell store (``ask``), a buy store (``bid``), a deal, a chat line (``wtb``: a wish to buy)."""

    price: int
    kind: str
    who: str
    time: float
    count: int = 0


class PriceBook:
    """Prices one character knows."""

    def __init__(self, knowledge: Knows, economy: float = 0.5, honesty: float = 0.5, record: Record | None = None,
                 sold_by_npc: Callable[[int], bool] | None = None, memory: float = 0.5, seed: str = "",
                 relevance: Callable[[int, bool], float] | None = None, importance_mode: str = "relevance",
                 rare: Callable[[int], bool] | None = None, gear: Callable[[int], bool] | None = None,
                 plain: Callable[[int], bool] | None = None, cost: Callable[[int], Cost | None] | None = None):
        self.knowledge = knowledge
        #: a rare item (dear or of a high grade): it waits longer on the shelf
        self.rare = rare or (lambda item_id: self.knowledge.item_price(item_id) >= DEAR_FROM)
        #: a piece of gear: its price comes down sooner
        self.gear = gear or (lambda _item_id: False)
        #: gear without a grade and materials that it did not make: asked at about their value
        self.plain = plain or (lambda _item_id: False)
        #: item id -> {"hours": on the shelf unsold since the last sale or markdown, "marks": markdowns so far}
        self.shelf: dict[int, dict] = {}
        #: (item id, own deal) -> 0-1, what the item means to the character (:mod:`.relevance`); none: all alike
        self.relevance = relevance
        #: "relevance" keeps what the character needs; "freshness" (the old rule, for comparison) the freshest and dear
        self.importance_mode = importance_mode
        #: 0-1: how well the character remembers prices (the persona: orderly and keen on trading remember better)
        self.memory = memory
        self.seed = seed or (record.key if record is not None else "")
        #: whether a merchant sells the item: then nobody pays a player more than the merchant asks
        self.sold_by_npc = sold_by_npc or (lambda _item_id: False)
        #: (item id, plus) -> what players pay for the pluses of an enchanted piece over the plain one
        self.pluses: Callable[[int, int], float] = lambda _item_id, _plus: 0.0
        #: item id -> what the character reckons one to be worth whatever the merchants pay (0: no idea)
        self.reckons: Callable[[int], float] = lambda _item_id: 0.0
        #: what a thing costs in resources and time (:meth:`l2_agent.knowledge.Knowledge.cost_price`)
        self.cost = cost or (lambda _item_id: None)
        self.economy = economy
        self.honesty = honesty
        self.record = record
        #: item id -> sightings, newest last
        self.seen: dict[int, list[Seen]] = {}
        if record is not None:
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

    def cost_of(self, item_id: int) -> Cost | None:
        """
        What it takes to get one: nobody sells it for less, and for more a buyer gets it himself. ``None``: not known, or the
        merchants have it, whose price is what counts then.
        """
        cost = self.cost(int(item_id))
        return None if cost is None or self.sold_by_npc(int(item_id)) else cost

    def floor(self, item_id: int) -> float:
        """Under this nobody parts with one: its cost, or what a merchant pays for it."""
        cost = self.cost_of(item_id)
        return max(cost.least if cost is not None else 0.0, self.npc_buys(item_id))

    def npc_sells(self, item_id: int) -> int:
        """What a merchant asks for one (when it sells it at all)."""
        return math.ceil(self.reference(item_id) * NPC_TAX)

    # -- the market -----------------------------------------------------------

    def see(self, item_id: int, price: int, kind: str, who: str = "", count: int = 0, now: float | None = None) -> None:
        """
        A price seen. One far from what the character remembered puts the old memory out (the market moved), it is not
        averaged with it; the memory forgets what weighs too little and holds only so many items.
        """
        if kind not in KINDS and kind != WANTED or price <= 0:
            return
        now = time.time() if now is None else now
        rows = self.seen.setdefault(int(item_id), [])
        side = ("bid",) if kind == "bid" else ("ask", "deal", "chat")
        if kind == WANTED:  # each player has a price of its own: only its newer line replaces the older
            side = ()
            rows[:] = [r for r in rows if r.kind != WANTED or r.who != who]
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
        discount = self._discount(item_id)
        rows = [(r.price * (discount if r.kind == "ask" else 1.0), w * (0.5 if r.kind == "ask" else 1.0))
                for r, w in rows]
        weight = sum(w for _, w in rows)
        return sum(p * w for p, w in rows) / weight if weight > 0 else None

    def _discount(self, item_id: int) -> float:
        """What an ask tells of the value: that of plain loot is the value (else the sellers would pull one another down)."""
        return 1.0 if self.plain(int(item_id)) else ASK_DISCOUNT

    def confidence(self, item_id: int, now: float | None = None) -> float:
        """0 when nothing was seen, towards 1 with several fresh sightings."""
        rows = self._fresh(item_id, KINDS, time.time() if now is None else now)
        return 1.0 - math.exp(-sum(w for _, w in rows) / 2.0)

    def best_bid(self, item_id: int, now: float | None = None, within_s: float = 1800.0) -> Seen | None:
        """The buy store that paid the most of late."""
        now = time.time() if now is None else now
        bids = [r for r in self.seen.get(int(item_id), []) if r.kind == "bid" and now - r.time < within_s]
        return max(bids, key=lambda r: r.price) if bids else None

    def value(self, item_id: int, now: float | None = None, plus: int = 0) -> float:
        """
        What one is worth between players, as this character believes: the market it saw over the estimate (the
        latest prices when they agree), not far over the deals it knows, less what its own unsold shelf taught it.
        ``plus``: of a piece enchanted so far; what was seen of the item is always the price of a plain one.
        """
        if plus > 0:
            return self.value(item_id, now) + self.pluses(int(item_id), int(plus)) * self._marked(item_id)
        now = time.time() if now is None else now
        cost, floor = self.cost_of(item_id), self.floor(item_id)
        guess = floor if cost is not None else max(self.reference(item_id) * UNSEEN_MARKET, floor, self.reckons(int(item_id)))
        marked = self._marked(item_id)
        seen = self.market(item_id, now=now)
        if seen is None:
            return max(guess * marked, floor)
        agreed = self.consensus(item_id, now)
        if agreed is not None:
            value = CONSENSUS_TRUST * agreed + (1.0 - CONSENSUS_TRUST) * guess
        else:
            trust = self.confidence(item_id, now)
            value = trust * seen + (1.0 - trust) * guess
        value = min(value, self.ceiling(item_id, now))
        return max(value * marked, floor)

    def _marked(self, item_id: int) -> float:
        """What its unsold shelf leaves of the price."""
        cut = GEAR_MARKDOWN if self.gear(int(item_id)) else MARKDOWN
        return (1.0 - cut) ** self.shelf.get(int(item_id), {}).get("marks", 0)

    def consensus(self, item_id: int, now: float) -> float | None:
        """The mean of the prices of the last CONSENSUS_H hours that agree, when two or more do (asks discounted)."""
        discount = self._discount(item_id)
        recent = [r.price * (discount if r.kind == "ask" else 1.0) for r in self.seen.get(int(item_id), [])
                  if r.kind in ("ask", "deal", "chat") and now - r.time <= CONSENSUS_H * 3600.0]
        if len(recent) < 2:
            return None
        mid = sorted(recent)[len(recent) // 2]
        agree = [x for x in recent if abs(x / mid - 1.0) <= CONSENSUS_AGREE]
        return sum(agree) / len(agree) if len(agree) >= 2 else None

    def ceiling(self, item_id: int, now: float | None = None) -> float:
        """
        The most the value may be: a little over the reference price, the last deal remembered or the best a buy store
        pays (a bid is money on the table: the price is real).
        """
        rows = self.seen.get(int(item_id), [])
        deals = [r for r in rows if r.kind == "deal"]
        last = max(deals, key=lambda r: r.time).price if deals else 0
        bid = max((r.price for r in rows if r.kind == "bid"), default=0)
        cost = self.cost_of(item_id)
        if cost is not None:
            return max(cost.most, last, bid)
        return max(self.reference(item_id), last, bid, self.reckons(int(item_id))) * ASK_CEILING

    # -- the shelf: what its own store did not sell ------------------------------

    def shelf_hours(self, item_id: int) -> float:
        """How long the item waits on the shelf unsold before the character believes its price is too high."""
        if self.gear(int(item_id)):
            return GEAR_SHELF_H * (0.6 + 0.8 * self.economy)
        deals = sorted(r.time for r in self.seen.get(int(item_id), []) if r.kind == "deal")
        if len(deals) >= 2:
            every_h = (deals[-1] - deals[0]) / (len(deals) - 1) / 3600.0
            return min(max(SHELF_MIN_H, SHELF_DEALS * every_h), SHELF_RARE_H)
        return SHELF_RARE_H if self.rare(int(item_id)) else SHELF_MIN_H

    def on_shelf(self, item_id: int, hours: float, sold: bool) -> bool:
        """
        The item sat ``hours`` in the character's store (online or offline); ``sold``: some of it went. A sale starts
        the clock again and takes the markdowns back (the deal is the price now); a full clock unsold marks it down.
        True when it was marked down (gear once for each full clock: a night offline is several).
        """
        item_id = int(item_id)
        if sold:
            self.shelf.pop(item_id, None)
            return False
        clock = self.shelf.setdefault(item_id, {"hours": 0.0, "marks": 0})
        clock["hours"] += max(hours, 0.0)
        wait = self.shelf_hours(item_id)
        if self.gear(item_id):
            steps = min(int(clock["hours"] / wait), GEAR_MARKDOWN_MOST - clock["marks"])
            if steps <= 0:
                return False
            clock["hours"] %= wait
            clock["marks"] += steps
            return True
        if clock["hours"] < wait or clock["marks"] >= MARKDOWN_MOST:
            return False
        clock["hours"] = 0.0
        clock["marks"] += 1
        return True

    # -- the persona's prices -------------------------------------------------

    @property
    def greed(self) -> float:
        """How far over the value it asks: a keen trader and a sly one more (0.0-0.35)."""
        return 0.15 * self.economy + 0.2 * (1.0 - self.honesty)

    def ask(self, item_id: int, now: float | None = None, plus: int = 0) -> int:
        """The price per piece it puts on its own sell store: never below its cost nor what a merchant pays."""
        if plus > 0:
            return self.ask(item_id, now) + int(self.pluses(int(item_id), int(plus)) * self._marked(item_id) * (1.0 + self.greed))
        over = PLAIN_ASK + PLAIN_GREED * self.greed if self.plain(int(item_id)) else 1.0 + self.greed
        price = self.value(item_id, now) * over
        if self.gear(int(item_id)):
            price = self._towards_wanted(item_id, price, time.time() if now is None else now)
        if self.cost_of(item_id) is not None:
            return max(int(round(min(price, self.ceiling(item_id, now)))), math.ceil(self.floor(item_id)), 1)
        return max(int(round(price)), self.npc_buys(item_id) + 1)

    def _towards_wanted(self, item_id: int, price: float, now: float) -> float:
        """``price`` nearer to what players wrote they pay; an offer under the merchant's is nobody's price."""
        wanted = {r.who: r.price for r, _ in self._fresh(item_id, (WANTED,), now) if r.price > self.npc_buys(item_id)}
        if not wanted:
            return price
        target = max(wanted.values()) * WANTED_OVER
        return price + min(target - price, 0.0) * len(wanted) / (len(wanted) + 1.0)

    def bid(self, item_id: int, now: float | None = None) -> int:
        """The price per piece it pays in its own buy store: under the value, over what a merchant pays."""
        price = self.value(item_id, now) * (0.85 - self.greed)
        if self.cost_of(item_id) is not None:
            return max(int(round(price)), math.ceil(self.floor(item_id)))
        return max(int(round(price)), self.npc_buys(item_id) + 1)

    def least(self, item_id: int, now: float | None = None) -> int:
        """The least it takes when it sells to someone's buy store."""
        return max(int(self.value(item_id, now) * (0.55 + 0.25 * self.economy)), math.ceil(self.floor(item_id)))

    def most(self, item_id: int, now: float | None = None) -> int:
        """The most it pays in someone's sell store: about the value (a keen trader less), never over the merchant or its own time to get one."""
        most = self.value(item_id, now) * (1.15 - 0.2 * self.economy)
        cost = self.cost_of(item_id)
        if cost is not None:
            willing = cost.least + (cost.most - cost.least) * (GOES_TO - THRIFT_TAKES * self.economy)
            return math.ceil(min(max(most, willing), self.ceiling(item_id, now)))
        if self.sold_by_npc(item_id):
            most = min(most, self.npc_sells(item_id))
        return int(most)

    # -- kept between runs ----------------------------------------------------

    def save(self) -> None:
        if self.record is None:
            return
        self.forget()
        data = {str(i): [asdict(r) for r in rows] for i, rows in self.seen.items()}
        if self.shelf:
            data["shelf"] = {str(i): c for i, c in self.shelf.items()}
        self.record.save(data)

    def _load(self) -> None:
        try:
            data = self.record.load()
        except (OSError, ValueError):
            return
        if data is None:
            return
        self.shelf = {int(i): c for i, c in data.pop("shelf", {}).items()}
        self.seen = {int(i): [Seen(**r) for r in rows] for i, rows in data.items()}
        self.forget()  # what faded while the character was away

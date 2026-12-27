"""
Where a batch of loot goes: the warehouse, someone's buy store, the character's own sell store or the merchant.

Each way is scored in adena: what it brings, minus the time it takes at what the player's minute is worth, plus what
keeping the thing is worth when the character will need it. The persona moves the scores: a keen trader and a patient
player sit in a store of their own, an impatient one takes what a buy store pays, a careful one and a hoarder stow it.
The decision is written with every score, so the data set shows why.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Callable

from .demand import DemandMemory
from .gather_wish import GatherWish
from .prices import NPC_TAX, PriceBook
from .stock import Batch

PATHS = ("keep", "sell_to_buyshop", "market_sell", "npc_sell")
#: minutes a way takes (estimates): the merchant (on the way: the character shops in town anyway), a buy store,
#: looking for one, the warehouse
NPC_MIN, BUYSHOP_MIN, BROWSE_MIN, WAREHOUSE_MIN = 0.5, 1.5, 3.0, 1.5
#: ... and the way to a buyer in another town and back
ORDER_TRIP_MIN = 6.0
#: a buy store in sight
BUYSHOP_NEAR_MIN = 0.3
#: what a kept thing is worth, as a share of its value: one the character needs saves buying it back at the asking
#: price; one it does not need is sold later, with the hassle and the risk of a worse price
BUY_BACK, LATER = 1.15, 0.5
SIT_MIN = (10.0, 30.0)
#: a minute in a store is worth this share of a minute of play: the player can be away from the keyboard meanwhile
SITTING_COST = 0.3
#: selling to players is a pleasure of its own: worth this share of the goods' value over the plain adena, as long as
#: somebody may buy them; less for what it needs itself
SELLING_LIKED = 0.08
#: chance the goods of a store sell in the time it sits (an estimate until the market data tells): on a market spot
#: with players walking by, elsewhere
SELLS_ON_MARKET, SELLS_ELSEWHERE = 0.7, 0.35
#: ... and an offline store, which stands for hours while the player is away (an estimate as well)
SELLS_OFFLINE = 0.8
#: with a smaller chance the thing is not put up at all
NO_BUYER = 0.15
#: ... and that of gear without a grade which the merchants sell: every player has as good or gets it there. Under
#: NO_BUYER: only somebody who asked for it or a buy store that took it puts it up (:class:`DemandMemory`)
SELLS_COMMON = 0.05
#: a thing the merchants of this very town sell stands in the own store at most at this share of their price
UNDER_MERCHANT = 0.95
#: what an unknown buy store is likely to pay (share of the value) and the chance one in sight takes the item
UNSEEN_BID, UNSEEN_TAKES = 0.7, 0.3
#: a store is not opened with less time than this left in the session (an offline store instead)
MIN_SESSION_MIN = 12.0


@dataclass
class MarketView:
    """What the character knows of the market where it stands."""

    #: on a market spot (players walk by)
    on_market: bool = False
    #: buy stores in sight not looked into yet
    unseen_buyshops: int = 0
    #: minutes left in the session
    minutes_left: float = 120.0
    #: what a minute of play brings (adena)
    minute_value: float = 500.0
    #: owners of the buy stores in sight: selling to one takes a few steps
    buyers_near: frozenset[str] = frozenset()
    #: the store would be an offline one, left when the session ends: it costs no minutes of play
    offline: bool = False
    #: the market town it stands in, "": none
    town: str = ""


@dataclass
class Decision:
    """Where one batch goes, with the scores of every way (adena) it was weighed against."""

    batch: Batch
    path: str
    scores: dict[str, float]
    adena: dict[str, float]
    minutes: dict[str, float]
    #: per piece: the price asked in the own store or paid by the buy store
    price: int = 0
    #: the buy store's owner
    target: str = ""
    why: str = ""
    extra: dict = field(default_factory=dict)

    def line(self) -> dict:
        b = self.batch
        return {"item_id": b.item_id, "name": b.name, "count": b.count, "item_kind": b.kind, "need": round(b.need, 2),
                "path": self.path, "price": self.price, "target": self.target, "why": self.why,
                "scores": {k: round(v) for k, v in self.scores.items()},
                "adena": {k: round(v) for k, v in self.adena.items()},
                "minutes": {k: round(v, 1) for k, v in self.minutes.items()}, **self.extra}


class LootDisposition:
    """Decides, batch by batch, as one player would."""

    def __init__(self, prices: PriceBook, traits: dict[str, float], motives: dict[str, float],
                 rng: random.Random | None = None, demand: DemandMemory | None = None,
                 common: Callable[[int], bool] | None = None, merchant: Callable[[int], float | None] | None = None):
        self.prices = prices
        #: gear without a grade that the merchants sell; what the merchants of this town ask for a thing before the
        #: tax (``None``: they do not sell it)
        self.common = common or (lambda _item_id: False)
        self.merchant = merchant or (lambda _item_id: None)
        #: what it has seen the players buy; none: every thing sells alike
        self.demand = demand
        #: the orders of other players it knows of (:class:`.gather_wish.GatherWish`)
        self.gather: GatherWish | None = None
        self.rng = rng or random.Random()
        self.economy = motives.get("economy", 0.5)
        #: patience: a steady, orderly player waits for a better price
        self.patience = 0.5 * traits.get("conscientiousness", 0.5) + 0.5 * traits.get("stability", 0.5)
        #: hoarding: a careful (low risk), orderly player keeps things
        self.hoard = 0.5 * (1.0 - traits.get("risk", 0.5)) + 0.5 * traits.get("conscientiousness", 0.5)

    def plan(self, batches: list[Batch], view: MarketView, now: float | None = None) -> list[Decision]:
        """
        A decision for each batch. One walk to the warehouse or a buy store, one sitting in a store serves every batch
        that goes there: its minutes are shared among the batches that would go there if time cost nothing.
        """
        first = [self.decide(b, view, now) for b in batches]
        shares: dict[str, int] = {}
        for d in first:
            shares[d.extra["timeless"]] = shares.get(d.extra["timeless"], 0) + 1
        if all(n <= 1 for n in shares.values()):
            return first
        return [self.decide(b, view, now, shares) for b in batches]

    def decide(self, batch: Batch, view: MarketView, now: float | None = None,
               shares: dict[str, int] | None = None) -> Decision:
        """Weigh the ways for one batch; ``shares``: how many batches share the time of each way."""
        p, n = self.prices, batch.count
        value = p.value(batch.item_id, now) * n
        minute = view.minute_value * (1.3 - 0.6 * self.patience)
        adena: dict[str, float] = {}
        minutes: dict[str, float] = {}
        bonus: dict[str, float] = {}
        price, target = 0, ""

        npc = p.npc_buys(batch.item_id)
        made = batch.kind == "product"  # its own work: the merchant pays less than half of what it cost
        if npc > 0 and not made:
            adena["npc_sell"], minutes["npc_sell"] = npc * n, NPC_MIN

        bid = p.best_bid(batch.item_id, now)
        order = self.gather.order(batch.item_id) if self.gather is not None and not made else None
        if bid is not None and bid.price >= npc:
            adena["sell_to_buyshop"] = bid.price * min(n, bid.count or n)
            minutes["sell_to_buyshop"] = BUYSHOP_NEAR_MIN if bid.who in view.buyers_near else BUYSHOP_MIN
            target = bid.who
        elif order is not None:  # somebody bought it lately: it may still sit there
            met = self.gather.met(order)
            adena["sell_to_buyshop"] = met * order.price * n + (1.0 - met) * npc * n
            minutes["sell_to_buyshop"] = BUYSHOP_MIN if order.town in ("", view.town) else ORDER_TRIP_MIN
        elif view.unseen_buyshops > 0:
            adena["sell_to_buyshop"] = UNSEEN_BID * UNSEEN_TAKES * value
            minutes["sell_to_buyshop"] = BROWSE_MIN
        bonus["sell_to_buyshop"] = (0.5 - self.patience) * 0.3 * value

        if view.minutes_left >= MIN_SESSION_MIN or view.offline:
            ask = p.ask(batch.item_id, now)
            here = self.merchant(batch.item_id)
            if here is not None:
                ask = max(min(ask, int(here * NPC_TAX * UNDER_MERCHANT)), 1)
            sells = SELLS_OFFLINE if view.offline else SELLS_ON_MARKET if view.on_market or made else SELLS_ELSEWHERE
            if self.common(batch.item_id):
                sells = SELLS_COMMON
            if self.demand is not None:
                sells = self.demand.chance(batch.item_id, sells)
            sit = SIT_MIN[0] + (SIT_MIN[1] - SIT_MIN[0]) * self.patience
            adena["market_sell"] = ask * n * sells + npc * n * (1.0 - sells)  # what does not sell goes to the merchant
            minutes["market_sell"] = 0.0 if view.offline else sit * SITTING_COST
            bonus["market_sell"] = (SELLING_LIKED * (1.0 - batch.need) + (self.economy - 0.5) * 0.4 + (self.patience - 0.5) * 0.3) * value
            price = ask
            if sells < NO_BUYER:  # it would stand there for nothing, even while the player is away
                del adena["market_sell"], minutes["market_sell"], bonus["market_sell"]

        adena["keep"] = value * (batch.need * BUY_BACK + (1.0 - batch.need) * LATER)
        minutes["keep"] = WAREHOUSE_MIN
        bonus["keep"] = (self.hoard - 0.5) * 0.4 * value
        # a low market now: one who waits keeps it for a better day
        best_now = max(adena.get("sell_to_buyshop", 0.0), adena.get("npc_sell", 0.0))
        bonus["keep"] += max(value - best_now, 0.0) * 0.15 * self.patience

        if made and "market_sell" in adena:  # made to be sold: the warehouse is no choice for it
            del adena["keep"], minutes["keep"], bonus["keep"]

        shares = shares or {}
        for path in minutes:
            minutes[path] /= max(shares.get(path, 1), 1)
        scores, timeless = {}, {}
        for path in PATHS:
            if path not in adena:
                continue
            noise = self.rng.gauss(0.0, 0.05) * max(value, 1.0)
            timeless[path] = adena[path] + bonus.get(path, 0.0) + noise
            scores[path] = timeless[path] - minutes[path] * minute
        path = max(scores, key=scores.get)
        if path == "sell_to_buyshop" and bid is not None:
            price = bid.price
        elif path != "market_sell":
            price = {"npc_sell": npc}.get(path, 0)
        why = self._why(path, batch, value, adena, minute)
        return Decision(batch, path, scores, adena, minutes, price, target if path == "sell_to_buyshop" else "", why,
                        {"value": round(value), "minute": round(minute), "timeless": max(timeless, key=timeless.get)})

    def _why(self, path: str, batch: Batch, value: float, adena: dict, minute: float) -> str:
        if path == "keep":
            return "need it later" if batch.need >= 0.4 else "the market pays too little now"
        if path == "npc_sell":
            return "not worth the time" if value < minute * 3 else "no better buyer"
        if path == "sell_to_buyshop":
            return "a buy store pays well" if adena["sell_to_buyshop"] >= 0.8 * value else "quick money"
        return "worth sitting for"

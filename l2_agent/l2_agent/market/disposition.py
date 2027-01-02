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

from ..knowledge import CRYSTAL_IDS, SHOT_RECIPES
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
#: ... and what a kind of thing began with in the stores of 250 agents (2026-12-30, 6.5 hours; a stay, an offline store): 4 of
#: 2014 materials were sold, 13 of 429 recipes, 47 of 1290 pieces of gear without a grade. Only where everybody begins: what the
#: character sees and sells itself soon counts for more (:class:`DemandMemory`)
SELLS = {"material": (0.0, 0.01), "recipe": (0.03, 0.1), "loot": (0.05, 0.1), "dye": (0.05, 0.1),
         "scroll": (0.2, 0.35), "key": (0.2, 0.35),
         "pet": (0.15, 0.3)}
SELLS_PLAIN = (0.2, 0.35)
#: ... and the recipe of a shot: 2026-12-30 5 of 16 dwarves lacked it and 9 lay in the bags and warehouses of others (an estimate)
SELLS_SHOT_RECIPE = (0.5, 0.6)
#: ... and a material some crafter was seen or heard to buy: 170 of the 185 recipes in the dwarves' books need what no merchant
#: has, so it belongs on the shelves (an estimate: none was offered at a price the crafters pay before)
SELLS_WANTED = (0.25, 0.35)
#: small things no merchant pays for: one alone is not worth a sitting, so they gather in the bag for the next store.
#: 2027-01-02 a single key went to the merchant for 100 adena, though another player opens chests with it
GATHERED = ("key", "scroll")
#: a thing somebody is known to buy, or that it needs itself from this need on, is not for the merchant
NEEDED = 0.5
#: with a smaller chance the thing is not put up at all; in an offline store, which costs nothing, a small one will do
NO_BUYER, NO_BUYER_OFFLINE = 0.15, 0.09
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
    #: the bag is full or there is no adena for shots and potions: only then a merchant gets a material for half of its price
    pressed: bool = True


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
                **({"plus": b.plus} if b.plus else {}),
                "scores": {k: round(v) for k, v in self.scores.items()},
                "adena": {k: round(v) for k, v in self.adena.items()},
                "minutes": {k: round(v, 1) for k, v in self.minutes.items()}, **self.extra}


class LootDisposition:
    """Decides, batch by batch, as one player would."""

    def __init__(self, prices: PriceBook, traits: dict[str, float], motives: dict[str, float],
                 rng: random.Random | None = None, demand: DemandMemory | None = None,
                 plain: Callable[[int], bool] | None = None, merchant: Callable[[int], float | None] | None = None):
        self.prices = prices
        #: gear without a grade that it did not make; what the merchants of this town ask for a thing before the
        #: tax (``None``: they do not sell it)
        self.plain = plain or (lambda _item_id: False)
        self.merchant = merchant or (lambda _item_id: None)
        #: what it has seen the players buy; none: every thing sells alike
        self.demand = demand
        #: the orders of other players it knows of (:class:`.gather_wish.GatherWish`)
        self.gather: GatherWish | None = None
        #: whether a player asked for the thing by name: it stays in the bag for that one (:mod:`.commissions`)
        self.asked_for: Callable[[int], bool] = lambda _item_id: False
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
        value = p.value(batch.item_id, now, batch.plus) * n
        minute = view.minute_value * (1.3 - 0.6 * self.patience)
        adena: dict[str, float] = {}
        hopeless = False  # nobody is likely to buy it, now or later
        minutes: dict[str, float] = {}
        bonus: dict[str, float] = {}
        price, target = 0, ""

        npc = p.npc_buys(batch.item_id)
        made = batch.kind == "product"  # its own work: the merchant pays less than half of what it cost
        # the recipe of a shot stays in the store as well: who asked may never come. 2026-12-31 eighteen lay in the bags so
        if not made and not self._for_crafters(batch) and self.asked_for(batch.item_id):
            return Decision(batch, "keep", {"keep": float(value)}, {"keep": float(value)}, {"keep": 0.0}, 0, "", "somebody asked for it",
                            {"value": round(value), "minute": round(minute), "npc": p.npc_buys(batch.item_id) * n, "talk": True, "timeless": "keep"})
        costed = batch.kind == "material" and p.cost_of(batch.item_id) is not None
        waits = not view.pressed and (costed or batch.kind in GATHERED)
        order = self.gather.order(batch.item_id) if self.gather is not None and not made else None
        if npc > 0 and not made and not waits and not self._for_crafters(batch) and \
                (costed and batch.need < NEEDED or not self._wanted(batch, order is not None)):
            adena["npc_sell"], minutes["npc_sell"] = npc * n, NPC_MIN

        bid = p.best_bid(batch.item_id, now) if not batch.plus else None  # a buy store looks for the plain piece
        if bid is not None and bid.price >= npc:
            adena["sell_to_buyshop"] = bid.price * min(n, bid.count or n)
            minutes["sell_to_buyshop"] = BUYSHOP_NEAR_MIN if bid.who in view.buyers_near else BUYSHOP_MIN
            target = bid.who
        elif order is not None:  # somebody bought it lately: it may still sit there
            met = self.gather.met(order)
            adena["sell_to_buyshop"] = met * order.price * n + (1.0 - met) * npc * n
            minutes["sell_to_buyshop"] = BUYSHOP_MIN if order.town in ("", view.town) else ORDER_TRIP_MIN
        elif view.unseen_buyshops > 0 and not batch.plus:
            adena["sell_to_buyshop"] = UNSEEN_BID * UNSEEN_TAKES * value
            minutes["sell_to_buyshop"] = BROWSE_MIN
        bonus["sell_to_buyshop"] = (0.5 - self.patience) * 0.3 * value

        if view.minutes_left >= MIN_SESSION_MIN or view.offline:
            ask = p.ask(batch.item_id, now, batch.plus)
            here = self.merchant(batch.item_id)
            if here is not None and not batch.plus:
                ask = max(min(ask, int(here * NPC_TAX * UNDER_MERCHANT)), 1)
            sells = self._begins_with(batch, view)
            if self.demand is not None:
                sells = self.demand.chance(batch.item_id, sells, not made)
            sit = SIT_MIN[0] + (SIT_MIN[1] - SIT_MIN[0]) * self.patience
            adena["market_sell"] = ask * n * sells + npc * n * (1.0 - sells)  # what does not sell goes to the merchant
            minutes["market_sell"] = 0.0 if view.offline else sit * SITTING_COST
            bonus["market_sell"] = (SELLING_LIKED * (1.0 - batch.need) + (self.economy - 0.5) * 0.4 + (self.patience - 0.5) * 0.3) * value
            price = ask
            if sells < (NO_BUYER_OFFLINE if view.offline else NO_BUYER):  # it would stand there for nothing
                del adena["market_sell"], minutes["market_sell"], bonus["market_sell"]
                hopeless = batch.need < NEEDED

        # nobody stows a wooden helmet away, nor what no player buys and it does not need itself: "later" would be never.
        # 2026-12-30 they stowed 170 things an hour, bones and thread for the most part, and only crafters fetch any again
        if "npc_sell" not in adena or not hopeless and not self.plain(batch.item_id):
            adena["keep"] = value * (batch.need * BUY_BACK + (1.0 - batch.need) * LATER)
            minutes["keep"] = WAREHOUSE_MIN
            bonus["keep"] = (self.hoard - 0.5) * 0.4 * value
            # a low market now: one who waits keeps it for a better day
            best_now = max(adena.get("sell_to_buyshop", 0.0), adena.get("npc_sell", 0.0))
            bonus["keep"] += max(value - best_now, 0.0) * 0.15 * self.patience

        # a full bag or an empty purse has to let go of it: its cost is no reason to stow it away
        if costed and view.pressed and batch.need < NEEDED and "npc_sell" in adena and "keep" in adena:
            del adena["keep"], minutes["keep"], bonus["keep"]
        # to keep it in the bag is to sell it later, for what a store brings now at the best
        if waits and batch.need < NEEDED and "keep" in adena and "market_sell" in adena:
            adena["keep"], minutes["keep"], bonus["keep"] = LATER * adena["market_sell"], 0.0, 0.0

        # made to be sold, or of use to a crafter only: the warehouse is no choice for it
        if (made or self._for_crafters(batch)) and "market_sell" in adena:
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
        talk = self._talk(batch) or waits and path == "keep" and batch.need < NEEDED  # in the bag, not in the warehouse
        if path == "sell_to_buyshop" and bid is not None:
            price = bid.price
        elif path != "market_sell":
            price = {"npc_sell": npc}.get(path, 0)
        why = self._why(path, batch, value, adena, minute)
        return Decision(batch, path, scores, adena, minutes, price, target if path == "sell_to_buyshop" else "", why,
                        {"value": round(value), "minute": round(minute), "npc": npc * n,
                         "talk": talk, "timeless": max(timeless, key=timeless.get)})

    def _begins_with(self, batch: Batch, view: MarketView) -> float:
        """The chance that a store sells the thing, for who knows nothing about it yet."""
        if batch.kind == "material" and (self._talk(batch) or self.gather is not None and self.gather.order(batch.item_id)):
            return SELLS_WANTED[view.offline]
        if batch.item_id in SHOT_RECIPES | CRYSTAL_IDS:
            return SELLS_SHOT_RECIPE[view.offline]
        if batch.kind in SELLS:
            return SELLS[batch.kind][view.offline]
        if self.plain(batch.item_id):
            return SELLS_PLAIN[view.offline]
        if view.offline:
            return SELLS_OFFLINE
        return SELLS_ON_MARKET if view.on_market or batch.kind == "product" else SELLS_ELSEWHERE

    @staticmethod
    def _for_crafters(batch: Batch) -> bool:
        """
        The recipe of a shot it has no use for: a dwarf without it makes the shots all look for. And crystals, which summoners
        need as well: no merchant has them, and to one they are worth half.
        """
        return batch.item_id in SHOT_RECIPES | CRYSTAL_IDS and batch.need < NEEDED

    def _talk(self, batch: Batch) -> bool:
        """Somebody asked for the material of late: it stays in the bag, at hand for a deal in the chat."""
        return batch.kind == "material" and batch.need < NEEDED and self.demand is not None and self.demand.asked(batch.item_id)

    def _wanted(self, batch: Batch, ordered: bool) -> bool:
        """
        Whether a material is too good for the merchant: a crafter it has seen or heard buys it, or it needs it itself.
        Soulshots of the D grade are made of soul ore and crystals, and the merchants would eat them up.
        """
        return batch.kind == "material" and (
            ordered or batch.need >= NEEDED or self._talk(batch)
            or self.gather is not None and self.gather.needs(batch.item_id))

    def _why(self, path: str, batch: Batch, value: float, adena: dict, minute: float) -> str:
        if path == "keep":
            return "need it later" if batch.need >= 0.4 else "the market pays too little now"
        if path == "npc_sell":
            return "not worth the time" if value < minute * 3 else "no better buyer"
        if path == "sell_to_buyshop":
            return "a buy store pays well" if adena["sell_to_buyshop"] >= 0.8 * value else "quick money"
        return "worth sitting for"

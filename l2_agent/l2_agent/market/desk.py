"""
The market as one character uses it: its prices, what it may part with, the decisions on its loot and the ways to
carry them out (own store, someone's buy store, the warehouse, the merchant).

The character's utility AI (:mod:`l2_agent.character`) and the mind's commands call it; it calls the session, the
NPC trader and the traveller below it.
"""

from __future__ import annotations

import logging
import math
import os
import random
import re
import time
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from l2_client.packets import STORE_MSG_MAX

from ..craft import CraftCircle, CraftPlanner, CraftService, Recipe, RecipeBook, Stockroom
from ..craft.crystals import CrystalTrade
from ..craft.recipes import CREATE_ITEM
from ..craft.saving import WorkSaving
from ..craft.shop import CraftShop
from ..enchant.wish import ScrollWish, Wishes
from ..enchant.worth import paid as paid_for
from ..equipment import BAG_SLOTS, shots_left
from ..gear import GearRater, _slot, grade_of
from ..income import ADENA
from ..knowledge import GRADED_SHOTS, SHOT_RECIPES, Point
from ..pets.goods import PetGoods
from ..pets.trade import PetTrade, reckoner
from ..regions import FAR_LEVEL, TOWNS
from ..rift.book import FRAGMENT
from ..rift.fragments import FragmentStock
from ..roles import SPOIL
from ..store import AgentStore, CharacterStore, open_store
from .browse import ShopBrowser
from .clientele import Clientele
from .commissions import Commissions
from .craft_client import CraftClient
from .craft_wish import CraftPlan, CraftWish
from .crafters import KnownCrafters
from .deal import DealResult, DirectDeal
from .demand import SOLD_OUT_H, DemandMemory
from .disposition import UNDER_MERCHANT, Decision, LootDisposition, MarketView
from .gather_wish import GatherWish
from .gear_wish import GearWish, market_fare
from .journal import MARKET_DIR, MarketLog
from .offline import OfflineShop
from .places import FAR_MARKETS, MARKETS, REACH, TOWN_REACH, nearest_market, no_store_zone, town_in
from .prices import DEAR_FROM, WANTED, PriceBook
from .relevance import Context, Relevance
from .shop import NO_STORE_HERE, PrivateShop
from .sources import CRYSTALS, ItemSources
from .stock import StockPolicy
from .town_shops import TownShops
from .where_sold import LOOKED_IN, WhereSold

if TYPE_CHECKING:
    from ..soulcrystal.wish import CrystalWish

log = logging.getLogger(__name__)

#: within this of a market spot the character is on the market
MARKET_RADIUS = 1500.0
#: places for the store it walks to before it opens where it stands
PLACES_TRIED = 3
#: so many times it opens the store, each at another place, when the server says "not here"
OPENED_AT = 3
#: a store is put at least this far from the spot's centre, and this far from a sitting player / an NPC (the server's
#: limits ShopMinRangeFromPlayer 50, ShopMinRangeFromNpc 100, with a margin)
SPREAD = 80.0
#: a store beside the bench that did not open is tried again after so long
STALL_AGAIN_S = 300.0
#: shots that were in no store are asked for in the chat for so long
MISSED_S = 180.0
FROM_PLAYER, FROM_NPC = 70.0, 130.0
#: the square is full (a hundred offline stores stand there after a night): so far from its centre then, step by step
SPREAD_FULL, PLACES_LOOKED = (400.0, 650.0, 1000.0), 12
#: it stops this near to the place it chose
PLACE_ARRIVE = 30.0
#: what a minute of play brings per character level (adena): an estimate until the journals tell
ADENA_PER_LEVEL_MIN = 40.0
#: store titles: {names} are the goods (cut to the 29 letters the server takes)
SELL_TITLES = ("WTS {names}", "продам {names}", "WTS mats", "{names} недорого", "Продаю {names}")
BUY_TITLES = ("WTB {names}", "куплю {names}", "Скупка {names}", "WTB mats")
#: ... and those of a craft store, the last one when no name fits
CRAFT_TITLES = ("крафт {names}", "Craft {names}", "крафчу {names}", "Крафт, ваші мати")
#: what the players call the goods named by their grade ("Soulshot: D-grade" is "SS D")
ENCHANT_SCROLL = re.compile(r"(Blessed )?Scroll: Enchant (Weapon|Armor) \(Grade ([DCBAS])\)")
SHORT_NAMES = {"soulshot": "SS", "spiritshot": "SPS", "blessed spiritshot": "BSPS", "crystal": "Crystal"}
#: the materials a trader (economy from TRADER_ECONOMY) buys up, and how many of each
TRADE_MATERIALS = (1864, 1867, 1868, 1869, 1870, 1871, 1872, 1865, 1866)
TRADER_ECONOMY, TRADER_WANTS = 0.8, 50
#: a trader pays at most, and sells at least, this share of the value (its margin)
TRADER_BUYS_TO, TRADER_SELLS_FROM = 0.85, 0.95
#: whether merchants sell a thing is asked again after so many seconds, when the answer was no
ASK_AGAIN_S = 600.0
#: with so much of the bag taken, or of the load, or less adena than this a level, materials go to the merchant (estimates; over
#: half of the load a character regenerates worse)
FULL_SLOTS, FULL_LOAD, POOR_PER_LEVEL = 0.7, 0.45, 500
#: at most this share of the adena goes to one purchase from a player
SPENDS = 0.4
#: more of a thing it bought already is worth another click when the purse gives at least this share of what it paid before ...
MORE_FROM = 0.5
#: ... or when no more than this share of what it had after the purchase is left
USED_UP = 0.5
#: it begins to haggle for the shots it needs at this share of the most it pays
SHOTS_BID = 0.85
#: so many shots in a store are bought before the next one is looked into: 2027-01-01 one went on looking and another bought them all
SHOTS_AT_ONCE = 200
#: ... and for the recipe of a shot. 2026-12-31 crafters who could pay 10 000 bid 2 500 where the stores asked 4 200 to 5 400:
#: one of nine talks ended in a deal
SHOT_RECIPE_BID = 0.6
#: a stay in the store this long without a sale was in vain; after this long half of it is forgotten
VAIN_FROM_S, VAIN_HALF_S = 600.0, 3600.0
#: a stay that sold less than this share of the goods: the next one is in another town, and this one left alone so long
SLOW_SALE, NO_SALE_S = 0.1, 3600.0
#: so far it walks to look for shots in the players' stores when a merchant has them too
SHOTS_WALK = 4000.0
#: who came for shots looks into so many stores for them
SHOTS_LOOKS = 25
#: before it pays a merchant for a piece of gear it looks into so many stores near by, not again before so long (seconds)
MERCHANT_LOOKS, MERCHANT_LOOKS_S = 4, 600.0
#: ... for a piece worth the walk (adena)
MERCHANT_LOOKS_FROM = 1500
#: a round over the stores for a wish: so many looked into without anything to buy, then the wish drives it no more, and the
#: rest is looked at less and less; so long after its beginning another round may begin. 2026-12-27: 187 of 202 agents wished for
#: jewels nobody sells and went from store to store, some of them 80 times an hour
ROUND, ROUND_S = 18, 3600.0
#: what the character has, wants and hunts is looked at again this often (for what its price memory keeps)
CONTEXT_S = 60.0
#: so many craft stores it looks into first on each round, who has things made
CRAFTERS_LOOKED = 2
#: with this share of the goods for its piece it asks in the chat who makes it, when it knows nobody
ASKS_FROM = 0.5
#: how often it thinks anew of a piece to ask for
SOUGHT_S = 600.0
#: a crafter without the MP for an order is asked again after so long
NO_MP_S = 600.0
#: farther than this from every market the character is on its hunting spot
HUNTING_FROM_MARKET = 5000.0


class MarketDesk:
    """The market of one character."""

    #: the gear it would buy, by the character's rating of gear (:meth:`dress`); ``None``: it buys none
    gear: GearWish | None = None
    #: puts the best of the bag on, after a purchase
    wear: Callable[[], None] | None = None
    #: what it makes to sell (:meth:`take_up`); ``None``: it is no crafter
    craft: CraftPlanner | None = None
    #: what it makes for others out of their goods (:meth:`serve`)
    service: CraftService | None = None
    #: what it would have others make out of its goods (:meth:`order_out`); ``None``: nothing
    orders: CraftWish | None = None
    #: what it keeps in the warehouse for its work
    stockroom: Stockroom | None = None
    #: the enchant scrolls it would buy (:meth:`take_scrolls`); ``None``: it buys and sells none
    scrolls: ScrollWish | Wishes | None = None
    #: the fragments of the Rift it would buy (:meth:`take_tokens`); ``None``: it neither buys nor sells them
    tokens: FragmentStock | None = None
    #: its soul crystals, in which no merchant deals either (:meth:`take_crystals`); ``None``: it neither buys nor sells them
    crystals: CrystalWish | None = None
    #: what a quest of its own asks for (:meth:`take_goods`)
    quest_goods: PetGoods | None = None
    #: its dealings in pets (:meth:`take_pets`); ``None``: none
    pets: PetTrade | None = None

    def __init__(self, session, agent: str, traits: dict[str, float], motives: dict[str, float],
                 trader=None, traveller=None, keep: set[int] | frozenset = frozenset(), root: Path | None = None,
                 rng: random.Random | None = None, importance_mode: str | None = None,
                 files: tuple[AgentStore, CharacterStore] | None = None):
        self.session = session
        self.trader = trader
        self.traveller = traveller
        self.rng = rng or random.Random()
        root = root or MARKET_DIR
        self.agent = agent
        #: what the player remembers for all its characters, and what is this one's alone
        if files is None:
            store = open_store(market=root)
            files = AgentStore(store, agent), CharacterStore(store, agent)
        self.files, self.own_files = files
        self.log = MarketLog(agent, root)
        self.log.events.store = self.own_files
        k = session.knowledge
        self.relevance = Relevance(self._grade_of, self._is_material)
        #: the hoarding trait (the same as the loot disposition's): a hoarder remembers what it keeps
        self.hoard = 0.5 * (1.0 - traits.get("risk", 0.5)) + 0.5 * traits.get("conscientiousness", 0.5)
        self.wanted_ids: set[int] = set()
        #: the round over the stores: how many it looked into for nothing, when it began
        self._for_nothing: tuple[int, float] = (0, 0.0)
        #: what it would buy from players (:meth:`wants`), by item
        self.wanting: dict[int, dict] = {}
        #: a crafter's work while it waits for the partner of a deal (:class:`DirectDeal`), given what it has promised
        self.bench: Callable[[dict[int, int]], Callable[[Callable[[], bool]], bool] | None] = lambda _promised: None
        #: the items it put into the warehouse
        self.stowed: set[int] = self._stowed_before()
        self.hunt_at: tuple[float, float] | None = None
        self._spot: tuple[tuple[int, int], set[int]] | None = None
        self._context: tuple[float, Context] | None = None
        self.economy = motives.get("economy", 0.5)
        self.risk = traits.get("risk", 0.5)
        #: item id -> whether merchants sell it, and until when that is taken for true
        self._sold_by_npc: dict[int, tuple[bool, float]] = {}
        # the agent's own memory of prices, nobody else reads it; an orderly one keen on trading remembers better
        memory = 0.6 * traits.get("conscientiousness", 0.5) + 0.4 * motives.get("economy", 0.5)
        self.prices = PriceBook(k, motives.get("economy", 0.5), traits.get("honesty", 0.5),
                                self.files.prices, sold_by_npc=self._merchants_have,
                                memory=memory, seed=agent, relevance=self._relevance,
                                importance_mode=importance_mode or os.environ.get("L2_PRICE_IMPORTANCE", "relevance"),
                                rare=self._rare, gear=self._is_gear, plain=self._at_value,
                                cost=getattr(k, "cost_price", None))
        self.stock = StockPolicy(k.item, traits.get("conscientiousness", 0.5), keep, self._craft_level)
        #: what it has seen the players buy, its own as the prices
        self.demand = DemandMemory(self._kind, self.files.demand)
        #: the players it has seen, by what they wear: who could buy a piece at all
        self.clientele = Clientele(k.item, k.item_price, self.files.clientele)
        self._heard_at = time.time()
        #: gear -> (the skeleton of its name, the name); the titles of stores read already
        self._gear_names: dict[int, tuple[str, str]] = {}
        self._titles: deque[tuple[int, str]] = deque(maxlen=200)
        #: what the merchants of the market towns sell, and what a thing costs altogether
        self.town_shops = TownShops(k)
        #: the towns players sell shots in, and who sells them and the gear it heard of
        self.where = WhereSold()
        self.sources = ItemSources(k, self.prices, self.town_shops, lambda: self.town)
        self.disposition = LootDisposition(self.prices, traits, motives, self.rng, self.demand, self._is_plain,
                                           lambda i: self.town_shops.price(i, self.town) if self._is_gear(i) else None)
        #: what the players buy of the loot, and which monsters give it
        #: things the character's clan needs that it would hunt for: item id -> worth (``ClanDesk.wanted``)
        self.clan_wants: Callable[[], dict[int, int]] = dict
        #: what a crafter saves for (:class:`~l2_agent.craft.saving.WorkSaving`)
        self.saving: WorkSaving | None = None
        self.gather = GatherWish(k, self.prices, self._spoils, lambda: int(session.char.level), self._own_order)
        self.disposition.gather = self.gather
        #: the recipes other players asked for
        self.commissions = Commissions(self.own_files.commissions)
        self.gather.asked = self.commissions.prices
        self.disposition.asked_for = lambda i: self.stock.kind(i) == "recipe" and self.commissions.of(i) is not None
        self._recipe_names: dict[int, str] = {}
        self._made_of: dict[int, str] | None = None
        #: all that can be made at all, by name
        self._products: dict[int, str] = {}
        #: the piece it would ask the crafters for when it knows none, and when it looked for it
        self._sought: tuple[float, dict | None] = (0.0, None)
        #: the craft level and what a crafter of it can make, by name
        self._made_by: tuple[int, dict[int, str]] = 0, {}
        self.shop = PrivateShop(session, self.log)
        self.craft_shop = CraftShop(session, self.log)
        #: the stays in the store without a sale, and when the last one ended (:meth:`vain`)
        self._vain = (0.0, 0.0)
        #: market town -> when a stay there sold next to nothing
        self._no_sale: dict[str, float] = {}
        #: the short stays since the last verdict on a town: town -> (seconds, adena sold, when the last one ended)
        self._stood: dict[str, tuple[float, float, float]] = {}
        #: when it last looked around before it paid a merchant
        self._looked_around = 0.0
        #: where the server let it open no store
        #: no store beside the bench before this time; the shots it found in no store, and who told of them
        self._stall_from = 0.0
        self.missed: dict = {}
        self._no_store: deque[tuple[float, float]] = deque(maxlen=20)
        self.browser = ShopBrowser(session, self._walk_to, self.prices, self.log)
        #: thing -> (paid to the stores for it, how many it had then), until most of them are used up
        self._paid: dict[int, tuple[int, int]] = {}
        self.offline = OfflineShop(self, self.own_files.offline)
        self.minutes_left: Callable[[], float] = lambda: 120.0
        self.decisions: list[Decision] = []
        self.decided_at = 0.0
        #: a store opened while it waits for a partner is not closed yet
        self._minds_store = False
        #: what it has agreed to give in deals that wait for their turn (item id -> count). 2027-01-01 a store beside the bench sold the
        #: 3000 shots of such a deal, and it came to nothing
        self.owed: Callable[[], dict[int, int]] = dict

    def dress(self, rater: GearRater, wear: Callable[[], None]) -> GearWish:
        """Let it buy gear: ``rater`` tells what is better than the worn, ``wear`` puts the best of the bag on."""
        self.gear = GearWish(self.session, rater, self.prices, self.town_shops,
                             self.disposition.patience, market_fare(self.traveller))
        self.wear = wear
        self.stock.to_wear = rater.to_wear
        return self.gear

    def take_scrolls(self, wish: ScrollWish | Wishes) -> None:
        """Let it deal in enchant scrolls and ask for the pluses of a piece: ``wish`` tells which scrolls are its own."""
        self.scrolls = wish
        self.stock.scrolls_kept = wish.keeps
        self.prices.pluses = self._pluses

    def take_tokens(self, tokens: FragmentStock) -> None:
        """Let it deal in the fragments of the Rift, in which no merchant does."""
        reckons = self.prices.reckons
        self.tokens, self.stock.tokens = tokens, self._kept_tokens
        self.prices.reckons = lambda item_id: tokens.worth() if item_id == FRAGMENT else reckons(item_id)

    def take_crystals(self, crystals: CrystalWish, reckons: Callable[[Callable[[int], float]], Callable[[int], float]]) -> None:
        """Let it deal in soul crystals, and know what an ability makes a weapon dearer by: ``reckons(before)`` prices them."""
        self.crystals, self.stock.tokens = crystals, self._kept_tokens
        self.prices.reckons = reckons(self.prices.reckons)

    def _kept_tokens(self) -> dict[int, int]:
        """Of the things only players deal in: item id -> how many it keeps."""
        return {i: n for part in (self.tokens, self.crystals) if part is not None for i, n in part.keeps().items()}

    def swaps(self) -> list[dict]:
        """The soul crystals it would swap for others (:meth:`~l2_agent.soulcrystal.wish.CrystalWish.swaps`)."""
        return self.crystals.swaps() if self.crystals is not None else []

    def take_goods(self, goods: PetGoods) -> None:
        """Let it get what a quest of its own asks for: bought of players, found on the monsters that have it, kept in the bag."""
        self.quest_goods, self.stock.goods = goods, goods.keeps

    def take_pets(self, trade: PetTrade) -> None:
        """Let it deal in pets, whose price goes by their level."""
        self.pets, self.stock.pets = trade, trade.spare
        self.prices.reckons, self.prices.pluses = reckoner(trade, self.prices.reckons), self._pluses

    def _pluses(self, item_id: int, plus: int) -> float:
        if self.pets is not None and (more := self.pets.pluses(item_id, plus)):
            return more
        row = self.session.knowledge.item(item_id)
        return paid_for(row, plus, self.prices.value(item_id)) if plus > 0 and row is not None and self._is_gear(item_id) else 0.0

    def _spoils(self) -> bool:
        return any(s["id"] == SPOIL for s in getattr(self.session.char, "skills", ()))

    def _own_order(self) -> dict[int, int]:
        """What it would pay for the goods of its own next piece and for a recipe: got by itself they are not bought."""
        clan = dict(self.clan_wants())  # a thing its clan needs for a level
        if self.saving is not None and self.saving.lacks():  # where the monsters carry more adena
            clan[ADENA] = 1
        if self.orders is not None:  # and the goods for what a crafter is to make for it
            clan = {**{i: most for i, (_, most) in self.orders.lacking().items()}, **clan}
        if self.scrolls is not None:  # the scrolls it would read: the monsters that give them
            clan = {**self.scrolls.hopes(), **clan}
        if self.quest_goods is not None:
            clan = {**self.quest_goods.hopes(), **clan}
        if self.craft is None:
            return clan
        return {**{i: price for i, (_, price) in self.craft.gear_goods().items()}, **self.craft.lacking(),
                **clan}

    def _ingredients(self) -> dict[int, str]:
        """What things are made of, by name: the crafters ask for it in the chat."""
        if not self._made_of:  # no answer is asked for again
            k = self.session.knowledge
            recipes = k.recipes()
            ids = {int(i["item_id"]) for r in recipes for i in r["ingredients"]}
            products = {int(r["product_id"]) for r in recipes}
            self._products = {i: k.item_name(i) for i in products if k.item(i) is not None}
            self._made_of = {i: k.item_name(i) for i in ids if k.item(i) is not None}
        return self._made_of

    def _makeable(self) -> dict[int, str]:
        """All a crafter of its skill can make, by name, whether it has the recipe or not."""
        level = self.craft.book.skill() if self.craft is not None else 0
        if self._made_by[0] != level or level and not self._made_by[1]:
            k = self.session.knowledge
            ids = {int(r["product_id"]) for r in k.recipes() if r["dwarven"] and r["level"] <= level} if level else ()
            self._made_by = level, {i: k.item_name(i) for i in ids if k.item(i) is not None}
        return self._made_by[1]

    def _craft_level(self) -> int:
        return next((int(s["level"]) for s in getattr(self.session.char, "skills", ()) if s["id"] == CREATE_ITEM), 0)

    def take_up(self, book: RecipeBook, own: Callable[[], dict[int, int]],
                goal: Callable[[], int] = lambda: 0) -> CraftPlanner:
        """
        Let it craft: ``book`` holds its recipes, ``own`` what it uses itself (item id -> how much it wants), ``goal``
        the class it goes for.
        """
        account = getattr(getattr(self.session, "cfg", None), "account", "") or self.agent
        self.stockroom = Stockroom(self.trader, self.traveller, self.own_files.stockroom)
        circle = CraftCircle(account, self.files.circle,
                             lambda ids: [Recipe.of(r) for r in self.session.knowledge.recipes(ids=ids)])
        self.craft = CraftPlanner(book, self.sources, self.demand, own, GRADED_SHOTS, self.stockroom.count,
                                  self.clientele.interest, circle, goal)
        self.service = CraftService(self.craft)
        self.craft.to_wear = lambda: self.stock.to_wear()  # set by :meth:`dress`, before this or after
        self.stock.products, self.stock.held_back = self.craft.products, self._keeps
        self.stock.spare_recipes = self.craft.spare_recipes
        self.craft.crystals = CrystalTrade(self.craft, lambda i: max(self.session.item_count(i) - self.craft.keeps().get(i, 0), 0))
        return self.craft

    def order_out(self, shots: Callable[[], dict[int, int]] = dict) -> CraftWish:
        """
        Let it have things made by the crafters it meets: ``shots``, what it uses itself (item id -> how many it wants). After
        :meth:`dress` and, for a crafter, :meth:`take_up`.
        """
        if self.stockroom is None:
            self.stockroom = Stockroom(self.trader, self.traveller, self.own_files.stockroom_of_customer)
        self.crafters = KnownCrafters(self.files.crafters)
        self.orders = CraftWish(
            self.session, self.crafters, lambda i: self.gear.better(i) if self.gear is not None else 0.0, self.sources, self.demand,
            lambda i: self.session.item_count(i) + self.stockroom.count(i), self.risk, shots,
            lambda i: self.craft is not None and self.craft.knows(i), lambda: self.gear.saved() if self.gear is not None else 0,
            self.own_files.orders, self.log)
        self.client = CraftClient(self.session, self.browser, self.log)
        self.stock.held_back = self._keeps
        return self.orders

    def _keeps(self) -> dict[int, int]:
        """What is not for sale (item id -> count): the goods of its own work and of what others are to make for it."""
        out = dict(self.craft.keeps()) if self.craft is not None else {}
        for item_id, count in (self.orders.keeps() if self.orders is not None else {}).items():
            out[item_id] = out.get(item_id, 0) + count
        return out

    # -- what its price memory keeps (:mod:`.relevance`) ----------------------

    def _grade_of(self, item_id: int) -> str | None:
        row = self.session.knowledge.item(item_id)
        if row is None:
            return None
        grade = row["crystal_type"]
        return grade if isinstance(grade, str) and grade in "DCBAS" else None

    def _rare(self, item_id: int) -> bool:
        """Dear or of a high grade: few buy it, it waits longer on the shelf."""
        return self.session.knowledge.item_price(item_id) >= DEAR_FROM or self._grade_of(item_id) in ("B", "A", "S")

    def _kind(self, item_id: int) -> str:
        """What a buyer takes the item for: the slot and the grade of gear, else the sort of thing."""
        row = self.session.knowledge.item(item_id)
        if row is not None and row.get("type") in ("Weapon", "Armor"):
            return f"{_slot(row)}/{grade_of(row)}"
        return self.stock.kind(item_id) if row is not None and row.get("etcitem_type") == "RECIPE" and item_id not in SHOT_RECIPES else str(item_id)

    def _is_gear(self, item_id: int) -> bool:
        row = self.session.knowledge.item(item_id)
        return row is not None and row.get("type") in ("Weapon", "Armor")

    def _is_plain(self, item_id: int) -> bool:
        """Gear without a grade, but for a crafter's own work: that costs what it costs (:meth:`CraftPlanner.price`)."""
        return self._is_gear(item_id) and self._grade_of(item_id) is None \
            and (self.craft is None or item_id not in self.craft.products())

    def _at_value(self, item_id: int) -> bool:
        """Loot it asks no more for than its value: plain gear and materials, none of it its own work."""
        return self._is_plain(item_id) or self._is_material(item_id) and (
            self.craft is None or item_id not in self.craft.products())

    def _is_material(self, item_id: int) -> bool:
        row = self.session.knowledge.item(item_id)
        return row is not None and row["etcitem_type"] == "MATERIAL"

    def context(self, now: float | None = None) -> Context:
        """What the character has, wants and hunts now (looked at once a minute)."""
        now = time.time() if now is None else now
        if self._context is not None and now - self._context[0] < CONTEXT_S:
            return self._context[1]
        s = self.session
        x, y, _ = s.position
        if all(math.hypot(p.x - x, p.y - y) > HUNTING_FROM_MARKET for p in MARKETS.values()):
            self.hunt_at = (x, y)
        spot: set[int] = set()
        if self.hunt_at is not None:
            key = (int(self.hunt_at[0] // 1000), int(self.hunt_at[1] // 1000))
            if self._spot is None or self._spot[0] != key:
                self._spot = (key, s.knowledge.spot_items(*self.hunt_at))
            spot = self._spot[1]
        held = {int(it.get("item_id", 0)) for it in s.char.items} - {0, 57}
        ctx = Context(held=held | self.stowed, wanted=set(self.wanted_ids), spot=spot,
                      level=int(getattr(s.char, "level", 1) or 1), hoard=self.hoard,
                      trader=self.economy >= TRADER_ECONOMY)
        self._context = (now, ctx)
        return ctx

    def _relevance(self, item_id: int, own_deal: bool) -> float:
        try:
            return self.relevance.score(item_id, self.context(), own_deal)
        except Exception:  # the memory must not fail on what the character cannot see now
            log.debug("relevance of %s", item_id, exc_info=True)
            return 0.2 if own_deal else 0.0

    # -- where -------------------------------------------------------------

    def market_spot(self) -> Point | None:
        """The nearest market spot within the character's area (not over half the map)."""
        _, spot, distance = nearest_market(*self.session.position[:2])
        return spot if distance < REACH else None

    @property
    def town(self) -> str:
        """The market in reach by name, ``""``: none."""
        name, _, distance = nearest_market(*self.session.position[:2])
        return name if distance < REACH else ""

    def _next_market(self) -> str:
        """
        The nearest market of its level. 2026-12-31 a crafter of level 30 in Rune, no town of its own, was "there" at once and set
        out again for 43 minutes.
        """
        x, y = self.session.position[:2]
        return min((t for t in MARKETS if self.session.char.level >= FAR_LEVEL or t not in FAR_MARKETS), key=lambda t: MARKETS[t].distance(x, y))

    def go_to(self, town: str = "") -> bool:
        """To the market of ``town`` (the nearest one without it), over the gatekeepers when it is far."""
        spot = MARKETS.get(town) or MARKETS[self._next_market()]
        if self.traveller is None:
            return False
        return self.session.distance(spot.x, spot.y) <= MARKET_RADIUS or bool(self.traveller.reach(spot, arrive=400.0))

    def trip_gain(self) -> float:
        """
        What a trip to the nearest market brings over the merchant here, its fare off; 0: a market is in reach where the
        goods were not in vain yet; 0 too where it could not pay the way back from a town with nothing to hunt for it.
        """
        town = self.other_market()
        if self.market_spot() is not None and not town or self.traveller is None:
            return 0.0
        gain = self.gain("market_sell")
        spot = MARKETS[town or self._next_market()]
        fare = self.traveller.fare(spot) if gain > 0 else None
        if fare is None:
            return 0.0
        there = nearest_market(spot.x, spot.y)[0]
        if 2 * fare > self.session.adena and not any(t.name == there and t.suits(self.session.char.level) for t in TOWNS):
            return 0.0  # nobody may buy a thing
        return max(gain - 2.0 * fare, 0.0)  # there and back

    def other_market(self) -> str:
        """
        The nearest market it has not sat on in vain of late, when it has on the one here; ``""``: that one will do, or
        all were in vain. 2026-12-28 a crafter in Gludio kept 8763 soulshots the fighters at Aden and Rune lacked.
        """
        now, (x, y) = time.time(), self.session.position[:2]
        if now - self._no_sale.get(self.town, -1e9) >= NO_SALE_S:
            return ""
        near = sorted((t for t in MARKETS if self.session.char.level >= FAR_LEVEL or t not in FAR_MARKETS),
                      key=lambda t: MARKETS[t].distance(x, y))[:LOOKED_IN]
        return next((t for t in near if now - self._no_sale.get(t, -1e9) >= NO_SALE_S), "")

    def bargains(self) -> list[tuple]:
        """(seller, item id, count, price, a piece of gear: its plus) of what it wants in the stores it has looked into, at a price it pays."""
        out, now = [], time.time()
        adena = self.session.adena
        for shop in self.browser.shops_near("sell"):
            _, items = self.browser.offers.get(shop["object_id"], (0.0, []))
            if not self.browser.known(shop, now):
                continue
            for item in items:
                scrap = self.craft.scrap_worth(item["item_id"]) if self.craft is not None else 0
                if 0 < item["price"] <= min(scrap, int(adena * SPENDS)):  # a crafter breaks it into crystals
                    out.append((item["price"] / scrap, shop.get("name", ""), item["item_id"], 1, item["price"]))
                    continue
                if self.pets is not None and self.pets.worth(item["item_id"]):
                    most = self.pets.limit(item["item_id"], item.get("plus", 0))
                    if 0 < item["price"] <= most:
                        out.append((item["price"] / most, shop.get("name", ""), item["item_id"], 1, item["price"], item.get("plus", 0)))
                    continue
                want = self.wanting.get(item["item_id"])
                if self.gear is not None and (want is None or want.get("slot")):  # as it stands now, not as listed
                    most = self.gear.limit(item["item_id"], plus=item.get("plus", 0))
                    if 0 < item["price"] <= most:
                        out.append((item["price"] / most, shop.get("name", ""), item["item_id"], 1, item["price"], item.get("plus", 0)))
                    continue
                if want is None or item["price"] > want["most"]:
                    continue
                count = min(item["count"], want["count"], self.purse_for(item["item_id"]) // max(item["price"], 1))
                if count > 0:
                    out.append((item["price"] / max(want["most"], 1), shop.get("name", ""), item["item_id"], count,
                                item["price"]))
        return [bargain[1:] for bargain in sorted(out, key=lambda b: b[0])]

    def purse_for(self, item_id: int) -> int:
        """
        What it may pay the stores for a thing it buys by the piece: a share of its adena, and what it paid for the same thing
        already counts. 2026-12-30: the share was taken of what was left again and again, and one bought 278, 143, 86, 51, 31,
        18, 11, 7, 4, 2 and 2 shots of one store.
        """
        adena = self.session.adena
        paid, held = self._paid.get(item_id, (0, 0))
        if paid and self.session.item_count(item_id) <= held * USED_UP:
            del self._paid[item_id]  # it has shot them since: a new purchase
            paid = 0
        left = int((adena + paid) * SPENDS) - paid
        return left if left >= paid * MORE_FROM else 0

    def _slot_of(self, item_id: int) -> str:
        """The slot of a piece of gear, "" for anything else."""
        row = self.session.knowledge.item(item_id) if self.gear is not None else None
        return _slot(row) if row is not None and row.get("type") in ("Weapon", "Armor") else ""

    def buy_bargains(self) -> int:
        """Buy what :meth:`bargains` found, one store after the other; how many pieces."""
        bought = 0
        for seller, item_id, count, price, *more in self.bargains()[:3]:
            plus = more[0] if more else 0
            gear = self._slot_of(item_id)
            scrap = self.craft.scrap_worth(item_id) if self.craft is not None else 0
            pet = self.pets is not None and bool(self.pets.worth(item_id))
            if pet and price > self.pets.limit(item_id, plus):
                continue  # one is enough
            if gear and self.gear is not None and price > max(self.gear.limit(item_id, plus=plus), scrap):
                continue  # the one bought a moment ago is as good
            if not gear and not pet:
                count = min(count, self.purse_for(item_id) // max(price, 1))  # the store before took its share
            got = self.buy_from(seller, item_id, count, price) if count > 0 else 0
            bought += got
            if got and gear and self.wear is not None:
                self.wear()
            if item_id in self.wanting:
                self.wanting[item_id]["count"] -= got
                if self.wanting[item_id]["count"] <= 0:
                    del self.wanting[item_id]
        self.prices.save()
        return bought

    def before_merchant(self, item_id: int, price: int) -> bool:
        """
        It is about to pay a merchant ``price`` for a piece of gear: do the players' stores near by have it, or one as good for
        the same slot, cheaper? Whether it bought one. 2026-12-30: of 1400 pieces the merchants sold in a night 74 stood in a
        store of the same town at that minute, nearly all of them cheaper.
        """
        if self.gear is None or not self.browser.shops_near("sell"):
            return False
        good, slot, most = self.gear.better(item_id), self._slot_of(item_id), int(price * UNDER_MERCHANT)
        name = self.session.knowledge.item_name(item_id).lower()

        def offers() -> list[tuple[int, str, int]]:
            now, out = time.time(), []
            for shop in self.browser.shops_near("sell"):
                if self.browser.known(shop, now):
                    out += [(i["price"], shop.get("name", ""), i["item_id"])
                            for i in self.browser.offers.get(shop["object_id"], (0.0, []))[1] if 0 < i["price"] <= most
                            and (i["item_id"] == item_id or good > 0 and self._slot_of(i["item_id"]) == slot
                                 and self.gear.better(i["item_id"]) >= good)]
            return sorted(out)

        if price >= MERCHANT_LOOKS_FROM and not offers() and time.time() - self._looked_around >= MERCHANT_LOOKS_S:
            self._looked_around = time.time()
            self.browse("sell", MERCHANT_LOOKS, lambda: bool(offers()), lambda: self._promising() | {
                shop.get("name") for shop in self.browser.shops_near("sell") if name in (shop.get("title") or "").lower()})
        return any(self.buy_from(seller, piece, 1, cost) for cost, seller, piece in offers()[:3])

    @property
    def on_market(self) -> bool:
        spot = self.market_spot()
        return spot is not None and self.session.distance(spot.x, spot.y) <= MARKET_RADIUS

    def _walk_to(self, x: float, y: float, arrive: float = 60.0, z: float | None = None) -> bool:
        if self.traveller is None:
            return False
        return bool(self.traveller.walk(Point(int(x), int(y), int(self.session.position[2] if z is None else z)), arrive=arrive))

    def _go_meet(self, spot: Point, stop: Callable[[], bool]) -> bool:
        """To the place of a deal, over the gatekeepers when it is far, until ``stop()``."""
        if self.traveller is None:
            return False
        far = self.session.distance(spot.x, spot.y) > 2 * TOWN_REACH
        return bool((self.traveller.reach if far else self.traveller.walk)(spot, arrive=150.0, interrupt=stop))

    def _room_at(self, x: float, y: float, margin: float = 0.0) -> bool:
        """Whether a store may stand at (x, y): far enough from who sits there, the stores and the NPCs."""
        s = self.session
        busy = [(shop["x"], shop["y"]) for shop in s.shops.values() if "x" in shop]
        busy += [s.players[o] for o in s.players_sitting | s.players_seated if o in s.players]
        busy += self._no_store
        if no_store_zone(x, y):
            return False
        return all(math.hypot(x - a, y - b) >= FROM_PLAYER + margin for a, b in busy) \
            and all(math.hypot(x - n.x, y - n.y) >= FROM_NPC + margin for n in s.npcs.values())

    def free_place(self) -> Point | None:
        """A spot near the market's centre with room for a store, farther off when the square is full."""
        spot = self.market_spot()
        if spot is None:
            return None
        for most in SPREAD_FULL:
            for _ in range(PLACES_LOOKED):
                angle, r = self.rng.uniform(0, 2 * math.pi), self.rng.uniform(SPREAD, most)
                x, y = spot.x + r * math.cos(angle), spot.y + r * math.sin(angle)
                if self._room_at(x, y, PLACE_ARRIVE):  # it may stop that much short of it
                    return Point(int(x), int(y), spot.z)
        return None

    # -- deciding ------------------------------------------------------------

    def view(self) -> MarketView:
        s = self.session
        buyers = self.browser.shops_near("buy")
        unseen = len(self.unseen("buy"))
        return MarketView(self.on_market, unseen, self.minutes_left(),
                          ADENA_PER_LEVEL_MIN * max(int(getattr(s.char, "level", 1) or 1), 1),
                          frozenset(shop.get("name", "") for shop in buyers), town=self.town, pressed=self._pressed())

    def _merchants_have(self, item_id: int) -> bool:
        """
        Whether some merchant sells the thing: asked for every price, so the answer of the service is kept. A no may only mean
        that the service was away: it is asked again after a while.
        """
        sold, until = self._sold_by_npc.get(item_id, (False, 0.0))
        if time.monotonic() >= until:
            sold = bool(self.session.knowledge.sellers_of(item_id))
            self._sold_by_npc[item_id] = sold, math.inf if sold else time.monotonic() + ASK_AGAIN_S
        return sold

    def _pressed(self) -> bool:
        """The bag is getting full, or the adena is gone: the loot has to go, for whatever a merchant gives."""
        s, char = self.session, self.session.char
        slots = len(char.items) / (getattr(s, "storage", {}).get("inventory") or BAG_SLOTS)
        load = float(getattr(char, "cur_load", 0) or 0) / max(float(getattr(char, "max_load", 0) or 0), 1.0)
        poor = s.adena < POOR_PER_LEVEL * max(int(getattr(char, "level", 1) or 1), 1)
        return slots >= FULL_SLOTS or load >= FULL_LOAD or poor

    def plan(self, write: bool = False, offline: bool = False) -> list[Decision]:
        """
        A decision for every batch in the bag; ``write``: into the market data set; ``offline``: the own store would be
        an offline one, left at the end of the session.
        """
        s = self.session
        self.hear()
        view = self.view()
        view.offline = offline
        self.decisions = [d for d in self.disposition.plan(self.stock.batches(s.char.items), view)
                          if not (d.batch.part and d.path in ("keep", "npc_sell"))]
        for d in self.decisions:
            if self.craft is not None and d.batch.kind == "product" and d.path == "market_sell":
                d.price = self.craft.price(d.batch.item_id)
            elif d.batch.item_id in CRYSTALS and d.path == "market_sell":
                d.price = self._crystal_ask(d.batch.item_id)
        self.decided_at = time.time()
        if write:
            self.clientele.save()
            for d in self.decisions:
                self.log.write("decision", **d.line(), on_market=view.on_market, offline=offline, level=s.char.level,
                               carried=s.adena)
        return self.decisions

    def _crystal_ask(self, crystal: int) -> int:
        """What it asks for one: a crafter knows what it costs to make."""
        trade = self.craft.crystals if self.craft is not None else None
        return trade.ask(crystal) if trade is not None else self.prices.ask(crystal)

    def to_break(self) -> list[dict]:
        """The gear of the bag that would go to the merchant and brings more as crystals."""
        if self.craft is None:
            return []
        return self.craft.crystals.to_break({d.batch.item_id for d in self.chosen("npc_sell") if d.batch.kind == "gear"})

    def hear(self) -> None:
        """
        What the players asked for in the chat since the last time, of the things it has in its bag or could make with
        the recipe, in which town they sell shots, the gear they offer, and who is about.
        """
        # the society knows the market, not the other way
        from ..society.haggle import RECIPE, parse_offer, side_of  # noqa: PLC0415
        from ..society.router import skeleton  # noqa: PLC0415

        self.clientele.look(getattr(self.session, "player_info", {}))
        self._read_titles()
        lines = [c for c in list(getattr(self.session, "chat", ())) if c["time"] > self._heard_at and not c["own"]]
        if not lines:
            return
        self._heard_at = lines[-1]["time"]
        names = {b.item_id: b.name for b in self.stock.batches(self.session.char.items)}
        k = self.session.knowledge
        known = {**{i: k.item_name(i) for i in GRADED_SHOTS if k.item(i) is not None}, **names}
        for line in lines:
            if self._hear_craft(line):
                continue
            called = known
            if side_of(line["text"]) == "wts" and (offered := self._gear_in(line["text"])):
                called = {**offered, **known}
            if side_of(line["text"]) == "wtb":
                words = skeleton(line["text"])
                called = {**{i: n for i, n in (self._ingredients() | self._makeable()).items() if skeleton(n) in words},
                          **known}
                if RECIPE.search(line["text"]):
                    called = self._recipes_by_name()
            for offer in parse_offer(line["text"], called, self.prices.value):
                if offer.side == "wtb" and self.crystals is not None:
                    self.crystals.heard(offer.item_id)
                if offer.side == "wtb" and offer.item_id in self._ingredients():
                    self.gather.seen(offer.item_id, offer.price, town_in(skeleton(line["text"])), line["time"])
                if offer.side == "wtb" and offer.item_id in self._recipe_names and called is self._recipe_names:
                    self._asked_for(offer, line)
                if offer.side == "wts" and offer.item_id in GRADED_SHOTS:
                    self.where.seen(offer.item_id, town_in(skeleton(line["text"])), line["time"], line["name"])
                elif offer.side == "wts" and self.gear is not None and self._is_gear(offer.item_id):
                    self._offered_gear(offer.item_id, line["time"], line["name"], town_in(skeleton(line["text"])))
                    if offer.price:
                        self.prices.see(offer.item_id, offer.price, "chat", line["name"], now=line["time"])
                if offer.side == "wtb" and (offer.item_id in names or offer.item_id in self._makeable()
                                             or offer.item_id in CRYSTALS):
                    self.demand.note(offer.item_id, "asked", line["name"])
                    if offer.price:
                        self.prices.see(offer.item_id, offer.price, WANTED, line["name"], now=line["time"])

    def _recipes_by_name(self) -> dict[int, str]:
        """The recipes of the game as items, by name."""
        if not self._recipe_names:
            k = self.session.knowledge
            self._recipe_names = {i: k.item_name(i) for r in k.recipes() if k.item(i := int(r["item_id"])) is not None}
        return self._recipe_names

    def _asked_for(self, offer, line: dict) -> None:
        """Somebody asks for a recipe: remembered, unless it wants the same one itself or a merchant pays as much."""
        from ..society.router import skeleton  # noqa: PLC0415

        price = int(offer.price or self.prices.value(offer.item_id))
        if price > self.prices.npc_buys(offer.item_id) and not (self.craft is not None and offer.item_id in self.craft.lacking()):
            self.commissions.heard(offer.item_id, line["name"], price, town_in(skeleton(line["text"])), line["time"])

    def _hear_craft(self, line: dict) -> bool:
        """A line about work: who makes what for others, and what somebody would have made. Whether it is one."""
        from ..society.craft_talk import craft_side, fee_of, named_in  # noqa: PLC0415
        from ..society.router import skeleton  # noqa: PLC0415

        text, side = str(line["text"]), craft_side(str(line["text"]))
        if not side or self.orders is None and self.service is None:
            return False
        words, _ = skeleton(text), self._ingredients()
        named = named_in(text, {i: n for i, n in self._products.items() if skeleton(n) in words or i in GRADED_SHOTS})
        if side == "asks":
            for item_id, _percent in named:
                if item_id in self._makeable():
                    self.demand.note(item_id, "asked", line["name"])
        elif self.orders is not None and named:
            rows = [Recipe.of(r) for r in self.session.knowledge.recipes(products=[i for i, _ in named])]
            fees, told = {}, fee_of(text) if len(named) == 1 else None
            for item_id, percent in named:
                fitting = [r for r in rows if r.product_id == item_id and (percent is None or r.success_rate == percent)]
                if fitting:  # who has the recipe that fails says so
                    recipe = max(fitting, key=lambda r: r.success_rate)
                    fees[recipe.id] = told or self.orders.guess_fee(recipe)
            self.crafters.heard(line["name"], town_in(words), fees)
            if told:
                for recipe_id in fees:
                    self.crafters.told(line["name"], recipe_id, told)
            self.orders.look_again()
        return bool(named)

    def crafts(self) -> list[dict]:
        """What it makes for others: the chat talk tells of it (``item_id``, ``name``, ``fee``, ``rate``)."""
        name = self.session.knowledge.item_name
        return [{"item_id": o.recipe.product_id, "name": name(o.recipe.product_id), "fee": o.fee, "rate": o.recipe.success_rate}
                for o in (self.service.offers() if self.service is not None else [])]

    def stall(self, open_: bool, promised: dict[int, int] | None = None) -> bool:
        """A crafter's store while it rests for MP on the market, without what it has ``promised``; whether it sits in one."""
        if not open_:
            self._close_store()
            return False
        if time.time() < self._stall_from or not self.on_market:
            return False
        if not self._sell_beside(promised or {}):  # nothing to sell, or no room: not before every rest
            self._stall_from = time.time() + STALL_AGAIN_S
            return False
        return True

    def to_the_square(self) -> None:
        """The crafter works where its store can stand: 2027-01-01 half of the work was done beside the merchant of the ore."""
        spot = self.market_spot()
        if spot is not None and not self.on_market and self.session.distance(spot.x, spot.y) <= TOWN_REACH:
            self.go_to(self.town)

    def owes_of_store(self) -> bool:
        """Something of its open store is promised since."""
        owed, sold = self.owed(), {}
        for d in self.shop.sales(self.shop.opened_at) if owed else ():
            sold[d["item_id"]] = sold.get(d["item_id"], 0) + d["count"]
        listed: dict[int, int] = {}
        for i in self.shop.listed:
            listed[int(i["item_id"])] = listed.get(int(i["item_id"]), 0) + int(i["count"])
        return any(self.session.item_count(i) - (n - sold.get(i, 0)) < owed[i] for i, n in listed.items() if i in owed and n > sold.get(i, 0))

    def missed_shots(self, kinds: tuple[int, ...]) -> bool:
        """It found none of ``kinds`` in the stores: whom it heard of sells them it asks in the chat (:attr:`missed`)."""
        now = time.time()
        sellers = {i: self.where.heard(i, now) for i in kinds}
        item_id = next((i for i in kinds if sellers[i]), 0)
        self.missed = {"item_id": item_id, "sellers": sellers[item_id], "at": now} if item_id else {}
        return bool(item_id)

    def seeks(self) -> dict | None:
        """
        What it would have made: the piece it gathers for, or, knowing no crafter for any, one it would wear and somebody might
        make (``item_id``, ``name``, ``most``; ``ready``: the goods are there; ``ask``: it knows nobody who could make it now).
        """
        if self.orders is None:
            return None
        name, plan = self.session.knowledge.item_name, self.orders.plan()
        if plan is not None:
            item_id = plan.recipe.product_id
            return {"item_id": item_id, "name": name(item_id), "most": self.orders.most(plan), "ready": not plan.bill.lacks,
                    "ask": plan.there >= ASKS_FROM and not self.crafters.sits(plan.crafter)}
        if time.time() - self._sought[0] >= SOUGHT_S:
            self._sought = time.time(), self._seek()
        return self._sought[1]

    def _seek(self) -> dict | None:
        pieces = {w["item_id"]: w["better"] for w in self.gear.wishes()} if self.gear is not None else {}
        rows = self.session.knowledge.recipes(products=sorted(pieces)) if pieces else []
        found = [(pieces[r.product_id], most, r.product_id) for r in map(Recipe.of, rows) if (most := self.orders.wanted(r)) > 0]
        if not found:
            return None
        _, most, item_id = max(found)
        return {"item_id": item_id, "name": self.session.knowledge.item_name(item_id), "most": most, "ready": False, "ask": True}

    def _gear_in(self, text: str) -> dict[int, str]:
        """The pieces of gear a line may name, by name; none for who buys no gear."""
        from ..society.router import skeleton  # noqa: PLC0415

        if self.gear is None:
            return {}
        if not self._gear_names:  # no answer is asked for again
            self._gear_names = {i: (skeleton(name), name) for i, name in self.session.knowledge.gear_names().items()}
        words = skeleton(text)
        return {i: name for i, (short, name) in self._gear_names.items() if short and short in words}

    def _offered_gear(self, item_id: int, at: float, seller: str, town: str) -> None:
        self.gear.heard[item_id] = max(at, self.gear.heard.get(item_id, 0.0))
        self.where.seen(item_id, town, at, seller)

    def _read_titles(self) -> None:
        """The gear the titles of the stores in sight name."""
        from ..society.haggle import item_of  # noqa: PLC0415

        now = time.time()
        for shop in self.browser.shops_near("sell") if self.gear is not None else ():
            read = shop["object_id"], shop.get("title") or ""
            if read in self._titles:
                continue
            self._titles.append(read)
            for part in read[1].split(","):
                item_id = item_of(part, named) if (named := self._gear_in(part)) else None
                if item_id in named:
                    self._offered_gear(item_id, now, shop.get("name", ""), self.town)

    def chosen(self, path: str) -> list[Decision]:
        return [d for d in self.decisions if d.path == path]

    def to_stow(self) -> set[int]:
        """What goes to the warehouse. What waits for a talk in the chat stays in the bag, and is no reason to go there."""
        return {d.batch.item_id for d in self.chosen("keep") if not d.extra.get("talk")}

    def held(self) -> set[int]:
        """Items the merchant must not get: those going to a store or the warehouse."""
        own = (self.craft.products() if self.craft is not None else set()) | set(self._keeps())
        own |= set(self.stock.scrolls_kept()) if self.stock.scrolls_kept is not None else set()
        own |= {i["item_id"] for i in self.to_break()} | set(self.stock.tokens())
        return own | {d.batch.item_id for d in self.decisions if d.path != "npc_sell"}

    def gain(self, path: str) -> float:
        """What the decisions for ``path`` bring over the merchant (adena)."""
        return sum(d.scores[path] - d.scores.get("npc_sell", 0.0 if d.batch.kind == "product" else d.extra.get("npc", 0.0))
                   for d in self.chosen(path))

    # -- what it would trade (its own prices: the chat talk of the society sees only these) -----------

    @property
    def is_trader(self) -> bool:
        """A trader persona: it lives on the market's margin."""
        return self.prices.economy >= TRADER_ECONOMY

    def goods(self) -> list[dict]:
        """What it would sell: the stacks it may part with, the price it asks and the least it takes."""
        p, out = self.prices, []
        talked: set[int] = set()
        for b in self.stock.batches(self.session.char.items):
            # the talk knows a thing by its name alone: an enchanted piece goes to the store, of the scrolls one at a time
            if b.plus or b.kind == "scroll" and b.item_id in talked:
                continue
            talked.add(b.item_id)
            value = p.value(b.item_id)
            least = max(p.least(b.item_id), p.npc_buys(b.item_id) + 1)
            if self.is_trader:  # it lives on the margin: sells not under what it pays for them
                least = max(least, int(value * TRADER_SELLS_FROM))
            ask = p.ask(b.item_id)
            if self.craft is not None and b.kind == "product":  # not under what it cost to make
                least, ask = max(least, self.craft.least(b.item_id)), self.craft.price(b.item_id)
                if p.sold_by_npc(b.item_id):  # made already: what it cost does not make it dearer than the merchant's
                    least = min(least, ask)
            if b.item_id in CRYSTALS:
                ask = self._crystal_ask(b.item_id)
                least = max(least, self.craft.crystals.least(b.item_id) if self.craft is not None else 0)
            asked = self.commissions.of(b.item_id) if b.kind == "recipe" else None
            if asked is not None:  # what was offered for it, not what it would ask in a store
                ask, least = asked.price, min(least, asked.price)
            out.append({"item_id": b.item_id, "name": b.name, "count": b.count, "ask": max(ask, least),
                        **({"for": asked.buyer, "town": asked.town} if asked is not None else {}),
                        "least": least, "value": round(value),
                        **({"grade": self._grade_of(b.item_id)} if self._is_gear(b.item_id) else {})})
        return out

    def wants(self, shot_item: int = 0, shot_target: int = 0, economy: float = 0.5,
              lacks: dict[int, int] | None = None) -> list[dict]:
        """
        What it would buy: shots under the target, what it ``lacks`` and no merchant has (item id -> count), gear
        better than the worn (with its ``slot``); a trader also the common materials, a crafter crystals, recipes and
        small pieces of gear to break (with their grade as ``scrap``).
        """
        s, p = self.session, self.prices
        wanted: dict[int, int] = dict(lacks or {})
        shots = shots_left(s, shot_item) if shot_item else 0
        if shot_item and shots < shot_target / 2:
            wanted[shot_item] = shot_target - shots
        # the other spiritshot of the grade, when somebody was heard to have only that one
        asked = {shot_item, self.missed.get("item_id", 0) if shot_item in wanted and time.time() - self.missed.get("at", 0.0) < MISSED_S else 0} - {0}
        for item_id in asked - wanted.keys() if shot_item in wanted else ():
            wanted[item_id] = wanted[shot_item]
        wanted = {i: may for i, n in wanted.items() if (may := self.may_buy(i, n)) > 0}
        if economy >= TRADER_ECONOMY:
            for item_id in TRADE_MATERIALS:
                wanted.setdefault(item_id, TRADER_WANTS)
        crafts = self.craft.wants() if self.craft is not None else {}
        for item_id, (count, _) in crafts.items():
            wanted.setdefault(item_id, count)
        for item_id, (count, most) in (self.orders.lacking() if self.orders is not None else {}).items():
            before = crafts.get(item_id, (0, 0))
            crafts = {**crafts, item_id: (before[0] + count, max(before[1], most))}
            wanted[item_id] = max(wanted.get(item_id, 0), crafts[item_id][0])
        scrolls = self.scrolls.wants() if self.scrolls is not None else {}
        if self.tokens is not None:
            scrolls |= self.tokens.wants()
        souls = self.crystals.wants() if self.crystals is not None else {}
        scrolls |= souls
        if self.quest_goods is not None:
            scrolls |= {i: w for i, w in self.quest_goods.wants().items() if i not in crafts}
        wanted.update({i: n for i, (n, _) in scrolls.items()})
        wishes = self.gear.wishes() if self.gear is not None else []
        self.wanted_ids = set(wanted) | {w["item_id"] for w in wishes}
        out = []
        for i, n in wanted.items():
            most = p.most(i)
            if i in asked:
                most = self._most_for_shots(i)
            elif i in crafts:
                most = crafts[i][1]
            elif i in scrolls:
                most = scrolls[i][1]
            elif i in CRYSTALS:  # a summoner cannot make them
                most = self.sources.crystal_worth(i)
            elif economy >= TRADER_ECONOMY:  # bought to be sold again: with a margin
                most = min(most, max(int(p.value(i) * TRADER_BUYS_TO), math.ceil(p.floor(i))))
            bid = p.bid(i)
            if i in asked:  # 6 for what costs a crafter 10 and at the merchant 12 ends every talk
                bid = max(bid, int(most * SHOTS_BID))
            elif i in SHOT_RECIPES and i in crafts:
                bid = max(bid, int(most * SHOT_RECIPE_BID))
            craft = {"recipe" if self.stock.kind(i) == "recipe" else "craft": True} if i in crafts or i in CRYSTALS else {}
            out.append({"item_id": i, "name": s.knowledge.item_name(i), "count": n, "bid": min(bid, most),
                        "most": most, "value": round(p.value(i)), **craft, **({"soul": True} if i in souls else {})})
        for wish in wishes:
            i, most = wish["item_id"], wish["most"]
            if i not in wanted:
                out.append({"item_id": i, "name": s.knowledge.item_name(i), "count": 1, "bid": min(p.bid(i), most),
                            "most": most, "value": round(p.value(i)), "slot": wish["slot"]})
        listed = {w["item_id"] for w in out}
        for i, worth in (self.craft.wanted_scrap() if self.craft is not None else {}).items():
            most = min(worth, int(s.adena * SPENDS))
            if i not in listed and most > p.npc_buys(i):
                out.append({"item_id": i, "name": s.knowledge.item_name(i), "count": 1, "bid": min(p.bid(i), most),
                            "most": most, "value": round(p.value(i)), "scrap": self._grade_of(i)})
        self.wanting = {w["item_id"]: dict(w) for w in out}
        return out

    def deal(self, social, player: str, give: dict[int, int], take: dict[int, int], say=None, spoke=None,
             wait_s: float = 120.0, off=None, place=None, town: str = "", heard=None) -> DealResult:
        """A deal agreed in the chat, window to window (:class:`DirectDeal`); its prices go to the price book."""
        self.close_stores()  # the server lets nobody trade who sits in a store
        dd = DirectDeal(self.session, social, self.prices.honesty, self.rng, say,
                        lambda x, y, z: self._walk_to(x, y, 80.0, z), self.session.knowledge.item_name, self.log,
                        lambda spot, stop: self._go_meet(spot, stop),
                        lambda open_: self._sell_beside(give) if open_ else self._close_store(),
                        lambda: self.bench(give))
        result = dd.run(player, give, take, wait_s, spoke, off, place, town, heard)
        if result.status == "done":
            adena = take.get(57, 0) or give.get(57, 0)
            goods = {i: n for i, n in (give if 57 in take else take).items() if i != 57}
            if (give.keys() - {57}) and (take.keys() - {57}):  # a swap: the adena beside it is no price of anything
                adena, goods = 0, {}
            pieces = sum(goods.values())
            for item_id in goods if 57 in take else ():
                self.commissions.done(item_id, player)
            self.session.settle_bag()  # what comes next is planned with the true bag
            for item_id, count in goods.items():
                if pieces and adena:
                    self.prices.see(item_id, max(int(round(adena / pieces)), 1), "deal", player, count)
                if 57 in take:
                    self.demand.note(item_id, "sold out" if self._sold_out(item_id, count) else "sold", player)
            self.prices.save()
            self.demand.save()
            if 57 in give and self.wear is not None and any(self._slot_of(i) for i in goods):
                self.wear()
        return result

    # -- doing ---------------------------------------------------------------

    def title(self, names: list[str], sell: bool) -> str:
        """A store title of the persona's words with as many of the goods as fit the server's 29 letters."""
        # "mats" says nothing to who looks for a sword, and shots and crystals are no "mats"
        mats = {n.lower() for n in self._ingredients().values() if not n.lower().endswith("grade")}
        only = all(n.lower() in mats for n in names)
        template = self.rng.choice([t for t in (SELL_TITLES if sell else BUY_TITLES) if "{names}" in t or only])
        return self._fitted(template, names)

    @classmethod
    def _fitted(cls, template: str, names: list[str]) -> str:
        short = [cls._short(n) for n in names]
        for n in range(len(short), 0, -1):
            title = template.format(names=", ".join(short[:n]) + (" ..." if n < len(short) else ""))
            if len(title) <= STORE_MSG_MAX:
                return title
        if short and re.match(r"\+\d", short[0]) and len(short[0]) <= STORE_MSG_MAX:  # "mats" says nothing to who looks for a +5 sword
            return short[0]
        return template.format(names="mats")[:STORE_MSG_MAX]

    @staticmethod
    def _short(name: str) -> str:
        scroll = ENCHANT_SCROLL.fullmatch(name)
        if scroll:  # as players write it: EWD, a blessed one for armor BEAD
            return f"{'B' if scroll[1] else ''}E{scroll[2][0]}{scroll[3]}"
        kind, _, rest = (part.strip() for part in name.rpartition(":")) if ":" in name else ("", "", name)
        if rest.lower().endswith("grade") and kind.lower() in SHORT_NAMES:
            grade = rest[:-len("grade")].strip(" -")
            return f"{SHORT_NAMES[kind.lower()]} {'NG' if grade == 'No' else grade}"
        return rest

    def sell_items(self) -> list[tuple[int, ...]]:
        """
        (item id, count, price) of the batches decided for the own store, the dearest first, without what it owes; of an
        enchanted piece its plus as well.
        """
        decisions = sorted(self.chosen("market_sell"), key=lambda d: -d.adena.get("market_sell", 0))
        owed = dict(self.owed())
        out = []
        for d in decisions:
            kept = min(owed.get(d.batch.item_id, 0), d.batch.count) if not d.batch.plus else 0
            if kept:
                owed[d.batch.item_id] -= kept
            if d.batch.count > kept:
                out.append((d.batch.item_id, d.batch.count - kept, d.price, *((d.batch.plus,) if d.batch.plus else ())))
        return out

    def open_sell(self, items: list[tuple[int, ...]] | None = None, title: str | None = None) -> bool:
        """Go to the market and open a sell store with ``items`` (item id, count, price) or the decided batches."""
        s = self.session
        s.settle_bag()
        if items is None:
            if s.bag_at > self.decided_at:  # sold since then: 2026-12-27 two dwarves sat 16 and 20 minutes with a store
                self.plan()  # of shots that were gone or their own
            items = self.sell_items()
        if not items:
            return False
        order, names = [], []
        up: set[int] = set()
        for item_id, count, price, *more in items:
            plus = more[0] if more else 0
            stack = next((i for i in s.items_of(item_id) if not i.get("equipped") and i["object_id"] not in up
                          and int(i.get("enchant") or 0) == plus), None)
            if stack is None:
                continue
            up.add(stack["object_id"])
            order.append((stack["object_id"], min(count, int(stack.get("count", 1))), int(price)))
            names.append((f"+{plus} " if plus else "") + s.knowledge.item_name(item_id))
        order = order[:self.shop.slots(True)]
        title = title or self.title(names[:len(order)], True)
        return bool(order) and self._open_somewhere(lambda: self._put_up(order, title))

    def _put_up(self, order: list[tuple[int, int, int]], title: str) -> bool:
        """Open the store where it stands; a pet goes in only now, as its player has it out again on the way."""
        if self.pets is not None:
            collars = self.pets.collars() & {thing for thing, _, _ in order}
            if collars and not self.pets.ready():
                order = [o for o in order if o[0] not in collars]
        return bool(order) and self.shop.open_sell(order, title)

    def open_buy(self, wanted: list[tuple[int, int, int]], title: str | None = None) -> bool:
        """Go to the market and open a buy store for (item id, count, price)."""
        if not wanted:
            return False
        names = [self.session.knowledge.item_name(i) for i, _, _ in wanted]
        title = title or self.title(names, False)
        return self._open_somewhere(lambda: self.shop.open_buy(wanted, title))

    def market_sell(self, minutes: float | None = None, stop: Callable[[], bool] | None = None,
                    items: list[tuple[int, int, int]] | None = None, title: str | None = None) -> bool:
        """
        Go to the market, open a sell store with ``items`` (item id, count, price) or the batches decided for it,
        sit ``minutes`` (the persona's) or until ``stop()``.
        """
        if not self.open_sell(items, title):
            return False
        sit = minutes if minutes is not None else 10.0 + 20.0 * self.disposition.patience
        listed, since = list(self.shop.listed), time.time()
        deals = self.shop.sit(sit, stop)
        self.session.settle_bag()
        self.shelved(listed, (time.time() - since) / 3600.0, {d["item_id"] for d in deals})
        self.prices.save()
        self._stay_over(time.time() - since, sum(i["count"] * i["price"] for i in listed),
                        sum(d["count"] * self.shop.price(d["item_id"]) for d in deals))
        return True

    def _stay_over(self, seconds: float, worth: float, sold: float) -> None:
        """
        What a stay with goods for ``worth`` tells: one without a sale was in vain, a short one for its part of
        :data:`VAIN_FROM_S` (2026-12-30: half of the stays were cut short, 27 hours in all, and counted for nothing). Once it has
        stood that long in the town, in one stay or in several, a tenth sold decides whether the next one is in another town.
        """
        now = time.time()
        self._vain = (0.0, 0.0) if sold else (self.vain() + min(seconds / max(VAIN_FROM_S, 1.0), 1.0), now)
        if not (town := self.town):
            return
        before, earned, at = self._stood.pop(town, (0.0, 0.0, 0.0))
        if now - at < NO_SALE_S:
            seconds, sold = seconds + before, sold + earned
        if seconds < VAIN_FROM_S:
            self._stood[town] = seconds, sold, now
        elif sold < SLOW_SALE * worth:
            self._no_sale[town] = now
        else:
            self._no_sale.pop(town, None)

    def _sell_beside(self, give: dict[int, int]) -> bool:
        """The own store with the goods that are not promised to the partner it waits for (``give``)."""
        if not self.on_market:
            return False
        self.plan()
        items = [(i, n - give.get(i, 0), price, *plus) for i, n, price, *plus in self.sell_items() if n > give.get(i, 0)]
        self._minds_store = bool(items) and self.open_sell(items)
        return self._minds_store

    def _close_store(self) -> None:
        """The end of a store nobody sat in by :meth:`market_sell`: its deals go to the journal and the shelf clocks."""
        if not self._minds_store:
            return
        self._minds_store = False
        listed, hours = list(self.shop.listed), (time.time() - self.shop.opened_at) / 3600.0
        deals = self.shop.sales(self.shop.opened_at)
        self.shop.close()
        for deal in deals:
            self.log.write("store_deal", store="sell", **deal, price=self.shop.price(deal["item_id"]))
        self.session.settle_bag()
        self.shelved(listed, hours, {d["item_id"] for d in deals})
        self.prices.save()

    def vain(self) -> float:
        """How many stays in its store sold nothing since the last sale, the older ones fading."""
        count, at = self._vain  # a short stay is a part of one
        return count * 0.5 ** ((time.time() - at) / VAIN_HALF_S)

    def shelved(self, listed: list[dict], hours: float, sold: set[int]) -> None:
        """The shelf clock of each item that sat ``hours`` in its sell store (:meth:`PriceBook.on_shelf`)."""
        for item in listed:
            item_id = int(item["item_id"])
            out = item_id in sold and hours <= SOLD_OUT_H and self._sold_out(item_id, item.get("count", 0))
            self.demand.note(item_id, "sold out" if out else "sold" if item_id in sold else "left", hours=hours)
            if self.prices.on_shelf(item_id, hours, item_id in sold):
                log.info("Nothing of %s sold for %.0f h at %s: marked down", item_id,
                         self.prices.shelf_hours(item_id), item.get("price"))
                self.log.write("markdown", item_id=item_id, price=item.get("price"),
                               marks=self.prices.shelf[item_id]["marks"])
        self.demand.save()

    def _sold_out(self, item_id: int, had: int) -> bool:
        return self.craft is not None and self.craft.sold_out(item_id, int(had))

    def close_stores(self) -> bool:
        """Out of whatever store it sits in."""
        return all([self.shop.close(), self.craft_shop.close()])

    def open_service(self) -> bool:
        """Go to the market and open a craft store with what it makes for others."""
        offers = self.service.offers() if self.service is not None else []
        if not offers:
            return False
        names = [self.session.knowledge.item_name(o.recipe.product_id) for o in offers]
        title = next((t for t in self.rng.sample(CRAFT_TITLES[:-1], len(CRAFT_TITLES) - 1)
                      if len(t.format(names=self._short(names[0]))) <= STORE_MSG_MAX - 4), CRAFT_TITLES[-1])
        title = self._fitted(title, names)
        return self._open_somewhere(lambda: self.craft_shop.open(offers, title), self.craft_shop)

    def serve(self, stop: Callable[[], bool] | None = None, minutes: float | None = None) -> bool:
        """Sit in a craft store on the market for ``minutes`` (the persona's) or until ``stop()``."""
        if not self.open_service():
            return False
        since = time.time()
        jobs = self.craft_shop.sit(minutes if minutes is not None else 10.0 + 20.0 * self.disposition.patience, stop)
        self.service.stayed(time.time() - since, jobs)
        for job in jobs:  # somebody wants such things: it may make some for sale as well
            self.demand.note(job["item_id"], "asked", str(job["with"]))
        self.demand.save()
        return True

    def order_craft(self, plan: CraftPlan, stock: Callable[[dict[int, int]], object],
                    stop: Callable[[], bool] | None = None) -> bool:
        """Have ``plan`` made: the goods out of the warehouse and, with ``stock``, from the merchants here, then to the crafter."""
        wish, name = self.orders, plan.crafter.name
        self.close_stores()  # the server serves nobody who sits in a store
        stowed = {i for i, n in plan.bill.taken.items() if n > self.session.item_count(i)}
        if stowed:
            self.stockroom.fetch(stowed)
        if buy := wish.to_buy(plan):
            stock(buy)
        wish.look_again()
        if any(self.session.item_count(i) < n for i, n in plan.goods.items()):
            log.info("Not all goods for %s are there", plan.recipe.name)
            return False
        if plan.crafter.town and plan.crafter.town != self.town and not self.go_to(plan.crafter.town):
            self.crafters.put_off(name)
            return False
        if self._craft_store_of(name) is None and self.market_spot() is not None and not self.on_market:
            self.go_to()
        owner = self._craft_store_of(name)
        result = self.client.order(owner, plan.bill.steps, plan.crafter.fees, stop, name)
        noted = self._note_crafter(name)  # its list may be another one by now
        if result.status == "no mp":
            self.crafters.put_off(name, NO_MP_S)
        elif result.status not in ("done", "failed") and not (noted and result.status in ("dearer", "not offered")):
            self.crafters.put_off(name)
        wish.look_again()
        if result.count and plan.use == "wear" and self.wear is not None:
            self.wear()
        return result.count > 0

    def _note_crafter(self, name: str) -> bool:
        """What the craft store looked into last offers, when it is that of ``name``; whether it is."""
        got = self.session.store_list or {}
        if got.get("kind") == "craft" and (self.session.shops.get(got["store_id"]) or {}).get("name") == name:
            self.crafters.seen(name, self.town, {i["recipe_id"]: i["price"] for i in got["items"]}, got["max_mp"])
            return True
        return False

    def _craft_store_of(self, name: str) -> int | None:
        return next((shop["object_id"] for shop in self.browser.shops_near("craft") if shop.get("name") == name), None)

    def buy_items(self) -> list[tuple[int, int, int]]:
        """
        (item id, count, price) for a crafter's buy store: the goods for its next piece of gear, what costs it most
        first, as far as its purse for one purchase reaches.
        """
        if self.craft is None:
            return []
        purse, out = self.session.adena * SPENDS, []
        goods = sorted(self.craft.gear_goods().items(), key=lambda g: -g[1][0] * g[1][1])
        for item_id, (count, most) in goods[:self.shop.slots(False)]:
            # nobody haggles with a store: it names more than its first word in a talk would be
            price = max((min(self.prices.bid(item_id), most) + most) // 2, self.prices.npc_buys(item_id) + 1)
            count = min(count, int(purse // price))
            if count > 0:
                out.append((item_id, count, price))
                purse -= count * price
        return out

    def market_buy(self, wanted: list[tuple[int, int, int]], minutes: float = 20.0,
                   stop: Callable[[], bool] | None = None, title: str | None = None) -> bool:
        """Open a buy store for (item id, count, price) on the market and sit in it."""
        if not self.open_buy(wanted, title):
            return False
        prices = {i: price for i, _, price in wanted}
        for deal in self.shop.sit(minutes, stop):
            if deal["item_id"] in prices:
                self.prices.see(deal["item_id"], prices[deal["item_id"]], "deal", "", int(deal.get("count", 1)))
        self.prices.save()
        return True

    def _go_to_place(self) -> bool:
        if self.shop.kind is not None:
            return True
        spot = self.market_spot()
        if spot is not None and self.session.distance(spot.x, spot.y) > MARKET_RADIUS:
            self._walk_to(spot.x, spot.y, 300.0)
        if self.on_market and self._room_at(*self.session.position[:2]):
            return True  # 2027-01-01 one beside its bench looked for a place for a minute
        for _ in range(PLACES_TRIED):  # one may lie behind a wall
            place = self.free_place()
            if place is None:
                break
            if self._walk_to(place.x, place.y, PLACE_ARRIVE) and self._room_at(*self.session.position[:2]):
                return True  # nobody sat down there on the way
        return self.on_market and self._room_at(*self.session.position[:2])

    def _open_somewhere(self, open_: Callable[[], bool], shop: PrivateShop | CraftShop | None = None) -> bool:
        """Go to a place on the market and ``open_()`` the store; another place when the server allows none there."""
        for _ in range(OPENED_AT):
            if not self._go_to_place():
                return False
            if open_():
                return True
            if (shop or self.shop).refusal != NO_STORE_HERE:
                return False
            self._no_store.append(tuple(self.session.position[:2]))
        return False

    def unseen(self, kind: str | None = None) -> list[dict]:
        """The stores in sight not looked into of late, nearest first."""
        now = time.time()
        return [shop for shop in self.browser.shops_near(kind) if not self.browser.known(shop, now)]

    def looked_for_nothing(self) -> int:
        """How many stores it has looked into on this round without finding anything to buy."""
        count, began = self._for_nothing
        return count if time.time() - began < ROUND_S else 0

    def go_round(self, stop: Callable[[], bool] | None = None) -> int:
        """A part of the round over the stores by itself, those first whose title names what it wants; how many it saw."""
        before, now = self.looked_for_nothing(), time.time()
        # the craft stores would not come up among the many others
        crafters = self.browse("craft", CRAFTERS_LOOKED, stop) if self.orders is not None else 0
        looked = self.browse(stop=stop, first=self._promising)
        self._for_nothing = (0, now) if self.bargains() else (before + looked, self._for_nothing[1] if before else now)
        return crafters + looked

    def _promising(self) -> set[str]:
        """The owners of the stores in sight whose title names something it wants, and those heard to sell it."""
        now = time.time()
        heard = {name for item_id in self.wanting for name in self.where.sellers(item_id, now)}
        names = [w["name"].lower() for w in self.wanting.values() if w.get("name")]
        return {shop.get("name") for shop in self.browser.shops_near("sell")
                if shop.get("name") in heard or any(name in (shop.get("title") or "").lower() for name in names)}

    def browse(self, kind: str | None = None, limit: int = 6, stop: Callable[[], bool] | None = None,
               first: Callable[[], set[str]] = set) -> int:
        """
        Look into the stores in sight not looked into of late, until ``stop()``; how many. Those of ``first()``, asked
        before each, come before others: an ad may be heard on the way.
        """
        looked, tried = 0, set()
        while len(tried) < limit and not (stop is not None and stop()):
            named = first()
            shop = min((shop for shop in self.unseen(kind) if shop["object_id"] not in tried),
                       key=lambda shop: shop.get("name") not in named, default=None)
            if shop is None:
                break
            tried.add(shop["object_id"])
            got = self.browser.look(shop["object_id"])
            self.browser.visited(shop)  # one that did not open is not tried at once again
            if got is not None:
                looked += 1
                if got["kind"] == "craft" and self.orders is not None:
                    self._note_crafter(shop.get("name", ""))
                    self.orders.look_again()
                for item in got["items"] if got["kind"] != "craft" else ():
                    if got["kind"] == "buy":
                        self.demand.note(item["item_id"], "bid", shop.get("name", ""))
                        if self.crystals is None or not self.crystals.heard(item["item_id"]):
                            self.gather.seen(item["item_id"], item["price"], self.town)
                    elif item["item_id"] in GRADED_SHOTS:
                        self.where.seen(item["item_id"], self.town, time.time(), shop.get("name", ""))
            self.session.idle(self.rng.uniform(1.0, 3.0))  # reads the list as a player does
        self.prices.save()
        return looked

    def _to_buyer(self) -> None:
        """To the town where the dearest of the goods chosen for a buyer was ordered, when that is another one."""
        orders = [(o.price * d.batch.count, o.town) for d in self.chosen("sell_to_buyshop")
                  if not d.target and (o := self.gather.order(d.batch.item_id)) is not None]
        town = max(orders)[1] if orders else ""
        if town and town != self.town:
            self.go_to(town)

    def sell_to_buyshops(self, travel: bool = False) -> int:
        """
        Sell the batches decided for it to the buy store that pays most; the adena earned. ``travel``: also in another
        town, where somebody ordered them.
        """
        s, before = self.session, self.session.adena
        if travel:
            self._to_buyer()
        looked_for = [d.batch.item_id for d in self.chosen("sell_to_buyshop") if d.target == ""]
        if looked_for:
            self.browse("buy")
            for item_id in looked_for:
                order = self.gather.order(item_id)
                if order is not None and order.town in ("", self.town) and self.prices.best_bid(item_id) is None:
                    self.gather.in_vain(item_id)
            self.plan(write=True)
        for d in self.chosen("sell_to_buyshop"):
            owner = next((o for o, shop in s.shops.items() if shop.get("name") == d.target), None)
            if owner is not None:
                self.browser.sell_to(owner, {d.batch.item_id: d.batch.count}, {d.batch.item_id: d.price})
        self.prices.save()
        return s.adena - before

    def buy_from(self, seller: str, item_id: int, count: int, max_price: int | None = None) -> int:
        """Buy from the sell store of ``seller``; how many."""
        owner = next((o for o, shop in self.session.shops.items() if shop.get("name", "").lower() == seller.lower()),
                     None)
        if owner is None:
            return 0
        most, adena = {item_id: max_price} if max_price else None, self.session.adena
        got = self.browser.buy(owner, {item_id: count}, most).get(item_id, 0)
        if got:
            cost = got * max_price if max_price else max(adena - self.session.adena, 0)
            self._paid[item_id] = (self._paid.get(item_id, (0, 0))[0] + cost, self.session.item_count(item_id))
        return got

    def _most_for_shots(self, shot: int) -> int:
        """
        It needs them: any player's under the merchant's price will do, and where no merchant has them more than that
        price as well.
        """
        return max(self.prices.most(shot), round(self.sources.worth(shot)))

    def may_buy(self, item_id: int, count: int) -> int:
        """
        How many of ``count`` it buys of players. A crafter buys none of what it can make now, and no more than its own
        use of what it has the recipe for: two dwarves sold one another the same 2000 soulshots to and fro, and one
        bought 5800 at 11-12 that it then sold at 10 (2026-12-27).
        """
        craft = self.craft
        if craft is None or not craft.knows(item_id):
            return count
        if craft.can_make(item_id):
            return 0
        return max(min(count, craft.supply().get(item_id, 0) - self.session.item_count(item_id)), 0)

    def _offered(self, item_id: int, most: int) -> int:
        """How many the stores in sight, as far as it looked into them of late, have at ``most`` or less."""
        now, offers = time.time(), self.browser.offers
        near = (offers.get(shop["object_id"], (0.0, []))[1] for shop in self.browser.shops_near("sell")
                if self.browser.known(shop, now))
        return sum(i["count"] for items in near for i in items if i["item_id"] == item_id and i["price"] <= most)

    def buy_shots(self, shot: int, count: int, stop: Callable[[], bool] | None = None) -> int:
        """
        Buy up to ``count`` of ``shot`` in the players' stores of the market here, the cheapest first, each under what
        a merchant asks; how many. A market farther off than :data:`SHOTS_WALK` is left when a merchant has them.
        """
        spot, count = self.market_spot(), self.may_buy(shot, count)
        if spot is None or count <= 0:
            return 0
        if not self.on_market:
            far = self.session.distance(spot.x, spot.y) > SHOTS_WALK
            if far and self.session.knowledge.sellers_of(shot) or not self.go_to():
                return 0
        most, bought = self._most_for_shots(shot), 0
        # 2026-12-27: three stood in the town of a seller and left without shots, its store was not among the nearest six
        for _ in range(SHOTS_LOOKS):
            looked = self.browse("sell", SHOTS_LOOKS, lambda: stop is not None and stop()
                                 or self._offered(shot, most) >= min(count - bought, SHOTS_AT_ONCE),  # noqa: B023
                                 lambda: self.hear() or self.where.sellers(shot, time.time()))
            # only now: while it looks around the list of its wants is made anew, without the shots it still has enough of
            self.wanting[shot] = {"item_id": shot, "count": count - bought, "most": most}
            got = 0
            for seller, item_id, pieces, price, *_ in self.bargains():
                pieces = min(pieces, count - bought - got, self.purse_for(shot) // max(price, 1)) if item_id == shot else 0
                if pieces > 0 and not (stop is not None and stop()):
                    got += self.buy_from(seller, shot, pieces, price)
            bought += got
            if bought >= count or not looked or not got or stop is not None and stop():
                break
        if bought >= count:
            self.wanting.pop(shot, None)
        elif shot in self.wanting:
            self.wanting[shot]["count"] = count - bought
        self.prices.save()
        return bought

    def sell_to(self, buyer: str, item_id: int, count: int, min_price: int | None = None) -> int:
        """Sell into the buy store of ``buyer``; how many."""
        owner = next((o for o, shop in self.session.shops.items() if shop.get("name", "").lower() == buyer.lower()),
                     None)
        if owner is None:
            return 0
        least = {item_id: min_price} if min_price else None
        return self.browser.sell_to(owner, {item_id: count}, least).get(item_id, 0)

    def _stowed_before(self) -> set[int]:
        """From the record; an agent of the time before there was one finds it in its log, and writes it down."""
        try:
            known = self.own_files.stowed.load()
        except (OSError, ValueError) as exc:
            log.warning("What lies in the warehouse is not readable: %s", exc)
            known = None
        if known is not None:
            return {int(i) for i in known}
        stowed: set[int] = set()
        for e in self.log.read():
            if e.get("kind") == "deposit":
                stowed.add(int(e["item_id"]))
            elif e.get("kind") == "withdraw":
                stowed.discard(int(e["item_id"]))
        if stowed:
            self.own_files.stowed.save(sorted(stowed))
        return stowed

    def deposit(self, item_ids: set[int] | None = None) -> list[int]:
        """Stow the batches decided for the warehouse (or ``item_ids``) in the nearest private warehouse."""
        if self.trader is None or self.traveller is None:
            return []
        ids = item_ids if item_ids is not None else self.to_stow()
        if not ids:
            return []
        for _ in range(2):  # the nearest may be a freightman: then the next one
            warehouse = self.traveller.nearest_type("Warehouse", exclude=self.trader.no_warehouse)
            if warehouse is None:
                return []
            stored = self.trader.deposit(warehouse, ids)
            if stored or warehouse not in self.trader.no_warehouse:
                for item_id in stored:
                    self.log.write("deposit", item_id=item_id, npc=warehouse)
                    self.stowed.add(int(item_id))
                if stored:
                    self.own_files.stowed.save(sorted(self.stowed))
                self._take_shot_recipes(warehouse)
                return stored
        return []

    def _take_shot_recipes(self, warehouse: int) -> None:
        """
        Standing at the warehouse: take the shot recipes out that it stowed before it sold them. A crafter sees to its own.
        2026-12-30 eight of the ten for D shots lay there.
        """
        if self.craft is None and (there := self.stowed & SHOT_RECIPES):
            self.stowed -= there
            for item_id in self.trader.withdraw(warehouse, there):
                self.log.write("withdraw", item_id=item_id, npc=warehouse)
            self.own_files.stowed.save(sorted(self.stowed))

    def npc_sell(self, keep: set[int]) -> int:
        """Sell the batches decided for the merchant (and nothing in ``keep``) to the nearest grocer."""
        if self.trader is None or self.traveller is None:
            return 0
        grocer = self.traveller.merchant(1060) or self.traveller.nearest_type("Merchant")  # a grocer (potions)
        if grocer is None:
            return 0
        if self.wear is not None:
            self.wear()  # the better pieces of the bag first, so they are not sold
        earned = self.trader.sell(grocer, keep | self.held() | self.stock.to_wear())
        self.log.write("npc_sell", npc=grocer, adena=earned,
                       items=[d.batch.item_id for d in self.chosen("npc_sell")])
        return earned

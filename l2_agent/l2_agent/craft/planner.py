"""What is worth making: which recipe, how often, what it takes, and what of the bag is only there to be used up."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ..gear import grade_of
from .bill import Bill
from .circle import CraftCircle, CraftRole, Smith
from .prospect import Prospect
from .recipes import Recipe, RecipeBook
from .shelf import Choice, RecipeShelf
from .workshop import CRYSTALLIZE, CRYSTALS

if TYPE_CHECKING:
    from ..market.demand import DemandMemory
    from ..market.sources import ItemSources
    from .crystals import CrystalTrade

#: a thing is made to be sold when it brings at least this much more than it costs
MARGIN = 1.1
#: ... a piece of gear, which brings thousands at once, no less than it costs: the goods for it count what they would sell
#: for. 2026-12-28 two to five hundredths kept RedFox99 from the B-grade Pata, whose recipe works six times of ten
GEAR_MARGIN = 1.0
#: what players pay for gear nobody was seen to sell yet, of what it is worth. 240 agents of level 15-32 (2026-12-26)
#: would give 72 % of the reference price for a D-grade piece (the median), and an unseen thing counts 85 %
GEAR_SELLS = 0.85
#: it hopes for at most this much over the prices the players were seen to pay
SEEN_PRICE = 1.15
#: ... and this much for shots no merchant sells (any more)
SEEN_SCARCE = 1.25
#: a shelf this full is something to sell
BUSY_WARES = 0.1
#: runs of one recipe kept on the shelf when everybody buys it (soulshots: 156 a run), fewer when few do
STOCK_RUNS = 20
#: ... twice as many each time a short stay left the shelf bare, up to so many shelves
SHELVES_MOST = 3
#: ... of no less than so many runs of shots
SOLD_RUNS = 2
#: ... and pieces of one kind of gear
GEAR_STOCK = 2
#: ... and of a material or a part made for sale, which only crafters buy; the chance that one sells (estimates)
PART_STOCK, PART_SELLS = 5, 0.3
#: with less than this share of its own supply that comes before work for sale
OWN_SHORT = 0.5
#: the chance that a thing it knows nothing about sells (as in :mod:`l2_agent.market.disposition`)
SELLS = 0.7
#: gear with more crystals in it than this is not asked for: its owner sells it whole for more
SCRAP_LARGEST = 100
#: goods the players have may cost it more than their worth when the piece pays for them: it gives this share of what is
#: over, up to so much. 2026-12-30: 33 dwarves offered 87 % of the reference price, the stores asked 104-110 %, 58 buy
#: stores got nothing, while the players bought 1040 pieces the dwarves have the recipes for of the merchants
GIVES_OVER, GOODS_MOST = 0.6, 1.5
#: a piece whose goods it has or saw for sale within so long comes first: each kind it saw none of takes this much off
SEEN_S, UNSEEN = 24 * 3600.0, 0.6
#: materials of this many shelves are held back from a sale
KEEP_SHELVES = 2
#: what a crafter pays for a recipe it lacks, in reference prices: no merchant has them
RECIPE_WORTH = 2.0
#: at most this share of the adena goes into the materials of one order
SPENDS = 0.4
#: ... and this much for what was gone within the hour the last time, and for the first shots when it saw somebody look for them.
#: Never for a recipe that may fail. 2026-12-30 a Ring of Devotion to break took a purse of 47 000: 5 of 11 dwarves with the recipe made no shot in four hours, 43
#: agents bought 44 000 of one player meanwhile
SPENDS_SURE = 0.75
#: minutes a batch takes beside the bench (buying, buyers, the store) and the MP that comes back a minute while it sits, measured
#: on 2026-12-30 over 31 batches
AROUND_MIN, MP_A_MIN = 4.0, 105.0
#: runs of the batch it saves for when it has no adena to work with
START_RUNS = 5
#: ... which are to sell with this chance at least: stays that sold nothing take it away
SEEMS_SURE = 0.5
#: a recipe it can use within so many levels is kept until then ...
KEEPS_AHEAD = 5
#: ... and looked for from so many levels before
LOOKS_AHEAD = 2

#: crystal -> grade
GRADES = {crystal: grade for grade, (_, crystal) in CRYSTALS.items()}


@dataclass
class Order:
    """One round of work at the bench."""

    recipe: Recipe
    runs: int
    #: what one piece costs, and what it is sold for
    cost: float
    price: float
    #: goods to get from the merchants first (item id -> count), pieces of gear for the crystals among them
    buy: dict[int, int] = field(default_factory=dict)
    #: for the character itself, not for sale
    own: bool = False

    @property
    def gain(self) -> float:
        return (self.price - self.cost) * self.recipe.product_count * self.runs

    @property
    def minutes(self) -> float:
        """What the work and its sale take, about: a big batch wins over a small one."""
        return AROUND_MIN + self.recipe.mp * self.runs / MP_A_MIN


@dataclass(frozen=True)
class Start:
    """The smallest batch worth beginning with."""

    order: Order
    #: the adena to have in the purse for it, with the goods at hand
    purse: int
    #: ... and with none of them, as the next batches will need it
    fresh: int


class CraftPlanner:
    """The judgement of one crafter. ``own``: what it uses itself and how much of it it wants (item id -> count)."""

    def __init__(self, book: RecipeBook, sources: ItemSources, demand: DemandMemory,
                 own: Callable[[], dict[int, int]] = dict, shots: frozenset[int] = frozenset(),
                 stowed: Callable[[int], int] = lambda _item_id: 0,
                 interest: Callable[[int], float] = lambda _item_id: 1.0, circle: CraftCircle | None = None,
                 goal: Callable[[], int] = lambda: 0):
        self.book = book
        self.session = book.session
        self.sources = sources
        self.demand = demand
        self.own = own
        #: what a crafter looks for recipes of
        self.shots = shots
        #: how many of a thing lie in its warehouse
        self.stowed = stowed
        #: how many of the players about could use a thing and pay for it (0 to 1)
        self.interest = interest
        #: the other dwarves it works with
        self.circle = circle or CraftCircle()
        self.recipe_worth = RECIPE_WORTH
        #: crystals to sell (:class:`~.crystals.CrystalTrade`), set by the market desk
        self.crystals: CrystalTrade | None = None
        #: the gear of the bag it is to put on: nothing to break
        self.to_wear: Callable[[], set[int]] = set
        #: which recipes are worth a place in the book
        self.places = RecipeShelf(self)
        #: the same with the skills it will have soon; ``goal``: the class it goes for
        self.prospect = Prospect(book.session, goal)
        self.later, self.soon = RecipeShelf(self, ahead=KEEPS_AHEAD), RecipeShelf(self, ahead=LOOKS_AHEAD)

    # -- the bag ---------------------------------------------------------------------------------------------------------

    def products(self) -> set[int]:
        """What it makes: the part over its own use is for sale."""
        return {r.product_id for r in self.finals()}

    def finals(self) -> list[Recipe]:
        """The recipes of whole things: what goes into another of its recipes is a part, made when it is needed."""
        known = self.book.known()
        parts = {i for r in known for i, _ in r.ingredients}
        return [r for r in known if r.product_id not in parts]

    def knows(self, item_id: int) -> bool:
        """It has the recipe for these goods, whether or not it can work now."""
        return any(r.product_id == item_id for r in self.finals())

    def can_make(self, item_id: int) -> bool:
        """It knows how, has the skill and the MP for it, and the goods are to be had now."""
        s = self.session
        recipes = [r for r in self.finals() if r.product_id == item_id and r.mp <= (s.char.max_mp or 0) and not self.book.refusal(r)]
        return bool(recipes) and (order := self.order()) is not None and order.recipe in recipes

    def supply(self) -> dict[int, int]:
        """What it makes for itself and for the other dwarves of its circle (item id -> how many)."""
        out = dict(self.own())
        for item_id, count in self.circle.needs().items():
            out[item_id] = out.get(item_id, 0) + count
        return out

    def _worked(self) -> list[Recipe]:
        """The recipes it takes orders for: whole things, and the parts another dwarf lacks."""
        finals, needs = self.finals(), self.circle.needs()
        return finals + [r for r in self.book.known() if r.product_id in needs and r not in finals]

    def keeps(self) -> dict[int, int]:
        """What is not for sale (item id -> count): its own supply, the materials of its recipes, a recipe to learn."""
        out: dict[int, int] = {i: n for i, n in self.supply().items()
                               if i in self.products() or i in self.circle.needs()}
        for recipe in self.finals():
            whole = Bill.of(recipe, self.shelf(recipe) * KEEP_SHELVES, self._maker)
            for item_id, count in (*whole.lacks.items(), *whole.parts.items()):
                out[item_id] = max(out.get(item_id, 0), count)
        for crystal in GRADES.keys() & out.keys():  # and the gear that will be broken for them
            need = out[crystal] // KEEP_SHELVES - self.have(crystal)
            for item in self.scraps(crystal, need) if self.breaks(GRADES[crystal]) else ():
                out[item["item_id"]] = out.get(item["item_id"], 0) + 1
        for crystal in GRADES.keys() & out.keys() if self.crystals is not None else ():
            out[crystal] = self.crystals.keeps(crystal, out[crystal])
        for item_id in {r.item_id for r in self.to_learn()} | self.recipes_for_later(self._bag()):
            out[item_id] = 1
        return out

    def small_batch(self, item_id: int) -> int:
        """How many of the thing :data:`START_RUNS` runs of its shots take at most; a Scale Mail alone takes 40 crystals."""
        return max((n * START_RUNS for r in self.finals() if r.product_id in self.shots
                    for i, n in r.ingredients if i == item_id), default=0)

    def to_learn(self) -> list[Recipe]:
        """The recipes in the bag that are worth a place in the book."""
        return self.recipe_choice().learn

    def recipe_choice(self) -> Choice:
        """What to do with the recipes in the bag that it does not know yet and could."""
        return self.places.choose(self._new_recipes(self._bag()))

    def spare_recipes(self) -> set[int]:
        """The recipe items in the bag that are of no use to it, nor to another dwarf of the circle."""
        return self.recipe_choice().spare - self.recipes_for_others().keys() - self.recipes_for_later(self._bag())

    def recipes_for_others(self) -> dict[int, str]:
        """The recipe items in the bag it has no place for and another dwarf has (item id -> the account)."""
        found = ((r, self.circle.learner(r)) for r in self.recipe_choice().crowded)
        return {r.item_id: smith.account for r, smith in found if smith is not None}

    def stowed_recipes(self, item_ids) -> set[int]:
        """Those of ``item_ids`` that are recipes it would learn, now or soon."""
        item_ids = list(item_ids)
        return {recipe.item_id for recipe in self.places.choose(self._new_recipes(item_ids)).learn} \
            | self.recipes_for_later(item_ids)

    def recipes_for_later(self, item_ids: Iterable[int]) -> set[int]:
        """Those of ``item_ids`` that are recipes it would learn with the craft skill it will have within a few levels."""
        if not self.prospect.grows(KEEPS_AHEAD):
            return set()
        return {recipe.item_id for recipe in self.later.choose(self._new_recipes(item_ids, KEEPS_AHEAD)).learn}

    def lacking(self) -> dict[int, int]:
        """The recipes it looks for (recipe item -> the most it pays), shortly before it can use them as well."""
        now = self.places.lacking()
        if not self.prospect.grows(LOOKS_AHEAD):
            return now
        purse = int(self.session.adena * SPENDS)
        return {**{i: min(most, purse) for i, most in self.soon.lacking().items() if purse > 0}, **now}

    def refuses(self, recipe: Recipe, ahead: int = 0) -> bool:
        """It can not learn ``recipe``, nor will within ``ahead`` levels."""
        return bool(self.book.refusal(recipe)) and not (ahead and self.prospect.makes(recipe, ahead))

    def _bag(self) -> list[int]:
        return [item["item_id"] for item in self.session.char.items]

    def _new_recipes(self, item_ids: Iterable[int], ahead: int = 0) -> list[Recipe]:
        found = []
        for item_id in dict.fromkeys(item_ids):
            row = self.session.knowledge.item(item_id)
            if row is not None and row["etcitem_type"] == "RECIPE":
                recipe = self.book.by_item(item_id)
                if recipe is not None and not self.refuses(recipe, ahead) and not self.book.knows(recipe):
                    found.append(recipe)
        return found

    # -- prices ----------------------------------------------------------------------------------------------------------

    def cost(self, recipe: Recipe) -> float:
        """What one piece costs."""
        return self._cost(recipe, frozenset())

    def _cost(self, recipe: Recipe, inside: frozenset[int]) -> float:
        runs = sum(self.unit(i, inside | {recipe.product_id}) * n for i, n in recipe.ingredients)
        return (runs + self.sources.work(recipe)) / (recipe.product_count * recipe.success_rate / 100.0)

    def unit(self, item_id: int, inside: frozenset[int] = frozenset()) -> float:
        """What one of the goods for its work costs: made or got, whichever is less."""
        part = self._recipe_of(item_id) if item_id not in inside else None
        got = self._got(item_id)
        return got if part is None else min(got, self._cost(part, inside))

    def _got(self, item_id: int) -> float:
        """What one costs as it is. Goods no merchant has are worth what they would bring it otherwise."""
        prices = self.sources.prices
        if item_id in GRADES or self.sources.merchant(item_id) is not None:
            return self.sources.cost(item_id)
        least = prices.floor(item_id)
        return least + self.demand.chance(item_id, SELLS) * max(prices.value(item_id) - least, 0.0)

    def _recipe_of(self, item_id: int) -> Recipe | None:
        """Its recipe for a part."""
        return next((r for r in self.book.known() if r.product_id == item_id and not self.book.refusal(r)
                     and r.mp <= (self.session.char.max_mp or 0)), None)

    def _maker(self, item_id: int) -> Recipe | None:
        """The recipe a part is made by; ``None``: it has none, or a merchant here sells it for less."""
        part, sold = self._recipe_of(item_id), self.sources.merchant(item_id)
        return None if part is None or sold is not None and sold <= self.cost(part) else part

    def bill(self, recipe: Recipe, runs: int) -> Bill:
        """What ``runs`` take with what the character has, in the bag or in the warehouse."""
        return Bill.of(recipe, runs, self._maker, self.have)

    def have(self, item_id: int) -> int:
        return self.session.item_count(item_id) + self.stowed(item_id)

    def at_hand(self, item_id: int) -> int:
        """The pieces in the bag without the worn one, which is not for sale."""
        return sum(int(i["count"]) for i in self.session.items_of(item_id) if not i.get("equipped"))

    def to_fetch(self, order: Order) -> set[int]:
        """What ``order`` takes out of the warehouse."""
        taken = self.bill(order.recipe, order.runs).taken
        return {i for i, n in taken.items() if n > self.session.item_count(i)}

    def is_gear(self, item_id: int) -> bool:
        row = self.session.knowledge.item(item_id)
        return row is not None and row["type"] in ("Weapon", "Armor")

    def wares(self) -> float:
        """How full the shelf of its best stocked work is, over its own use: 0 to 1."""
        own = self.supply()
        return max((min(max(self.at_hand(r.product_id) - own.get(r.product_id, 0), 0)
                        / (self.shelf(r) * r.product_count), 1.0) for r in self.finals()), default=0.0)

    def busy(self, in_town: bool) -> bool:
        """There is something of its work to sell, or in a town something to make for sale."""
        if self.wares() >= BUSY_WARES:
            return True
        order = self.order() if in_town else None
        return order is not None and not order.own

    def shelf(self, recipe: Recipe) -> int:
        """The runs of a full shelf."""
        if self.is_gear(recipe.product_id):
            return GEAR_STOCK
        return STOCK_RUNS if recipe.product_id in self.shots else PART_STOCK

    def batch(self, recipe: Recipe) -> int:
        """The most runs of one order: a full shelf, and more of what was gone at once the last times."""
        return self.shelf(recipe) * min(2 ** min(self.demand.sold_out(recipe.product_id), 8), SHELVES_MOST)

    def sold_out(self, item_id: int, had: int) -> bool:
        """Of ``had`` pieces of its work nothing worth a store is left, over its own use. The rest of a batch says nothing."""
        made = min((r.product_count for r in self.finals() if r.product_id == item_id), default=0)
        least = made * SOLD_RUNS if item_id in self.shots else made
        return 0 < least <= had and self.at_hand(item_id) - self.supply().get(item_id, 0) < made

    def spends(self, recipe: Recipe) -> float:
        """The share of its adena that may go into the goods for one order."""
        item_id = recipe.product_id
        sure = self.demand.sold_out(item_id) or item_id in self.shots and self.demand.asked(item_id) \
            and self.demand.chance(item_id, self.sells_unseen(item_id)) >= SEEMS_SURE
        return SPENDS_SURE if sure and recipe.success_rate >= 100 else SPENDS

    def sought(self) -> bool:
        """The players look for shots it can make: they sell out or are asked for."""
        return any(r.product_id in self.shots and r.mp <= (self.session.char.max_mp or 0) and self.spends(r) == SPENDS_SURE
                   and not self.book.refusal(r) for r in self.finals())

    def sells_unseen(self, item_id: int) -> float:
        """The chance that a thing nobody was seen to buy sells: gear by who is about, a part to other crafters only."""
        return SELLS * self.interest(item_id) if item_id in self.shots or self.is_gear(item_id) else PART_SELLS

    def _margin(self, item_id: int) -> float:
        return GEAR_MARGIN if self.is_gear(item_id) else MARGIN

    def price(self, item_id: int) -> int:
        """What it asks for a piece of its work: its own price, but not under the cost and not over the merchant."""
        costs = [self.cost(r) for r in self.book.known() if r.product_id == item_id]
        prices = self.sources.prices
        least = min(costs, default=0.0) * (1.0 if prices.shelf.get(item_id, {}).get("marks") else self._margin(item_id))
        return max(round(min(max(self._ask(item_id), least), self.sources.worth(item_id))), 1)

    def _ask(self, item_id: int) -> float:
        """What it would ask, whatever the thing cost."""
        prices = self.sources.prices
        ask = prices.ask(item_id)
        if self.is_gear(item_id) and prices.market(item_id) is None and prices.cost_of(item_id) is None:
            return min(ask, prices.value(item_id) * GEAR_SELLS)
        return ask

    def _brings(self, item_id: int) -> float:
        """What the players are likely to pay."""
        seen = self.sources.prices.market(item_id)
        most = min(self._ask(item_id), self.sources.worth(item_id))
        return most if seen is None else min(most, seen * self._over_seen(item_id))

    def _over_seen(self, item_id: int) -> float:
        """
        How far over the prices seen it may go. Those of shots are from the days when the merchants had them too:
        2026-12-28 three of six crafters of level 45-64 made none, the price they remembered was 3 % under their cost with
        the margin.
        """
        return SEEN_SCARCE if self.sources.scarce(item_id) else SEEN_PRICE

    def _seen(self, item_id: int, price: float) -> float:
        """``price``, or what the players were seen to pay when that is less."""
        seen = self.sources.prices.market(item_id)
        return price if seen is None else min(price, seen * self._over_seen(item_id))

    def sale(self, item_id: int, cost: float) -> float:
        """What one piece made for ``cost`` is sold for; 0: not worth making."""
        least = cost * self._margin(item_id)
        price = self._seen(item_id, min(max(self._ask(item_id), least), self.sources.worth(item_id)))
        return price if least <= price + 0.5 else 0.0

    def least(self, item_id: int) -> int:
        """The least it takes for one: what it cost."""
        return round(min((self.cost(r) for r in self.book.known() if r.product_id == item_id), default=0.0))

    # -- what to make ----------------------------------------------------------------------------------------------------

    def order(self) -> Order | None:
        """The best thing to make now, with what is in the bag and at the merchants of the town."""
        s, own, finals = self.session, self.supply(), self.finals()
        orders = []
        for recipe in self._worked():
            product = recipe.product_id
            if recipe.mp > (s.char.max_mp or 0) or self.book.refusal(recipe):
                continue
            have, need = self.at_hand(product), own.get(product, 0)
            sells = self.demand.chance(product, self.sells_unseen(product))
            most = self.batch(recipe)
            shelf = round(most * sells)
            # with most of its own there, a batch for sale brings the rest as well: 2026-12-28 two dwarves with 997 and 994
            # of their 1000 shots saw only the work for the last few, which nothing made them do, and made none for sale
            first = have < need * OWN_SHORT
            for mine in (first, not first) if recipe in finals else (True,):
                wanted = need - have if mine else need + shelf * recipe.product_count - have
                runs = min(-(-wanted // recipe.product_count) if mine else wanted // recipe.product_count, most)
                found = self._afford(recipe, runs, mine) if runs > 0 else None
                if found is not None:
                    orders.append(found)
                    break
        return max(orders, key=lambda o: (o.own, o.gain / o.minutes), default=None)

    def start(self) -> Start | None:
        """
        The batch for sale to save for, whatever is in the purse now: of what players look for if it has the recipe, then
        the one that brings most for the adena it takes. 2026-12-30 two of eleven dwarves saved 102 000 for blessed
        spiritshots nobody had asked for, with a recipe of soulshots (34 800) that sold.
        """
        found = []
        for recipe in self._worked():
            if recipe.success_rate < 100 or recipe.mp > (self.session.char.max_mp or 0) or self.book.refusal(recipe):
                continue
            order = self._afford(recipe, min(START_RUNS, self.batch(recipe)), False, math.inf)
            if order is None:
                continue
            fresh = self._supply(Bill.of(recipe, order.runs, self._maker, lambda _item_id: 0), scraps=False)
            gain = order.gain * self.demand.chance(recipe.product_id, self.sells_unseen(recipe.product_id))
            if fresh is not None and fresh[2] > 0 and gain > 0:
                now, share = sum((self.sources.merchant(i) or 0.0) * n for i, n in order.buy.items()), self.spends(recipe)
                found.append((share, gain / fresh[2], recipe.id, Start(order, math.ceil(now / share), math.ceil(fresh[2] / share))))
        return max(found, default=(0.0, 0.0, 0, None))[3]

    def _afford(self, recipe: Recipe, runs: int, own: bool, budget: float | None = None) -> Order | None:
        """``runs`` or as many as the materials and the ``budget`` (a share of its adena) allow, when it pays."""
        budget = self.session.adena * self.spends(recipe) if budget is None else budget

        def supplied(count: int) -> tuple[Bill, tuple[dict[int, int], float, float]] | None:
            bill = self.bill(recipe, count)
            supply = self._supply(bill)
            return (bill, supply) if supply is not None and supply[2] <= budget else None

        found, over = None, runs + 1
        while runs > 0 and (found := supplied(runs)) is None:
            runs, over = runs // 2, runs
        if found is None:
            return None
        while over - runs > 1:  # not half of what it can pay
            middle = (runs + over) // 2
            if (more := supplied(middle)) is not None:
                runs, found = middle, more
            else:
                over = middle
        bill, (buy, paid, _) = found
        pieces = recipe.product_count * recipe.success_rate / 100.0
        work = sum(self.sources.work(step.recipe) * step.runs for step in bill.steps)
        cost = (paid + work + sum(self.unit(i) * n for i, n in bill.taken.items())) / (pieces * runs)
        product = recipe.product_id
        # its own: cheaper than bought; for sale: a margin, and at the price the players were seen to pay
        price = self.sources.worth(product) if own else self._seen(product, self.price(product))
        if cost * (1.0 if own else self._margin(product)) > price + 0.5:
            return None
        return Order(recipe, runs, cost, price, buy, own)

    def _supply(self, bill: Bill, scraps: bool = True) -> tuple[dict[int, int], float, float] | None:
        """
        What to buy at the merchants for ``bill``, what of its price goes into this work and the price itself;
        ``None``: something is not to be had here. ``scraps``: the spare gear of the bag is broken for crystals first.
        """
        buy, paid, over = {}, 0.0, 0.0
        for item_id, lacks in bill.lacks.items():
            grade, price = GRADES.get(item_id), self.sources.merchant(item_id)
            if price is not None:
                buy[item_id] = lacks
                paid += price * lacks
                continue
            if grade is None or not self.breaks(grade):
                return None
            if scraps:
                lacks -= sum(self.sources.crystals_in(i["item_id"]) for i in self.scraps(item_id, lacks))
            if lacks <= 0:
                continue
            piece = self.sources.scrap(grade, lacks)
            if piece is None:
                return None
            buy[piece[0]] = 1
            # the crystals over stay for the next order
            share = piece[1] / self.sources.crystals_in(piece[0]) * lacks
            paid, over = paid + share, over + piece[1] - share
        return buy, paid, paid + over

    def ready(self, order: Order) -> Bill | None:
        """The work the goods in the bag are enough for now: the order, or a smaller one."""
        for runs in range(order.runs, 0, -1):
            bill = Bill.of(order.recipe, runs, self._maker, self.session.item_count)
            if not bill.lacks:
                return bill
        return None

    # -- crystals ---------------------------------------------------------------------------------------------------------

    def breaks(self, grade: str, ahead: int = 0) -> bool:
        """Whether the character can break gear of ``grade``, now or within ``ahead`` levels."""
        return self.prospect.level(CRYSTALLIZE, ahead) >= CRYSTALS.get(grade, (99, 0))[0]

    def scraps(self, crystal: int, lacks: int, bought: frozenset[int] = frozenset()) -> list[dict]:
        """
        The spare gear of the bag to break for ``lacks`` crystals, the smallest first. A big piece stays whole when its
        sale brings more than the crystals: those over the need count only what a merchant gives for them. ``bought``: pieces bought to be broken.
        """
        prices, out, wears = self.sources.prices, [], self.to_wear() - bought
        for item in sorted(self.spare(GRADES[crystal]), key=lambda i: self.sources.crystals_in(i["item_id"])):
            if lacks <= 0:
                break
            if item["item_id"] in wears:
                continue
            inside = self.sources.crystals_in(item["item_id"])
            broken = min(inside, lacks) * self.sources.cost(crystal) + max(inside - lacks, 0) * prices.npc_buys(crystal)
            chance = self.demand.chance(item["item_id"], SELLS)
            whole = prices.npc_buys(item["item_id"])
            whole += chance * max(prices.value(item["item_id"]) - whole, 0.0)
            if broken >= whole or item["item_id"] in bought:
                out.append(item)
                lacks -= inside
        return out

    def spare(self, grade: str) -> list[dict]:
        """The gear of ``grade`` in the bag that is not worn and not its own work. What is better than the worn is put on before."""
        out, made = [], self.products()
        for item in self.session.char.items:
            row = self.session.knowledge.item(item["item_id"])
            if row is not None and item["item_id"] not in made and row["type"] in ("Weapon", "Armor") and row["crystal_type"] == grade \
                    and not item.get("equipped") and not item.get("enchant") and self.sources.crystals_in(item["item_id"]):
                out.append(item)
        return out

    # -- what it buys of players --------------------------------------------------------------------------------------------

    def wants(self) -> dict[int, tuple[int, int]]:
        """
        What it buys of players: item id -> (count, the most it pays). Crystals, the materials and key parts for the
        piece of gear it wants to make next, and the recipes it lacks.
        """
        out: dict[int, tuple[int, int]] = {}
        for recipe in self.finals():
            for item_id, count in recipe.ingredients if not self.is_gear(recipe.product_id) else ():
                lacks = count * STOCK_RUNS - self.have(item_id)
                if item_id in GRADES and lacks > 0:
                    most = self._most(recipe, item_id, count)
                    if most > max(self.sources.prices.npc_buys(item_id), out.get(item_id, (0, 0))[1]):
                        out[item_id] = (lacks, most)
        for item_id, (lacks, most) in self.gear_goods().items():
            had = out.get(item_id, (0, 0))
            out[item_id] = (had[0] + lacks, max(had[1], most))
        for item_id, count in self._for_others().items():
            most = int(self._worth(item_id))
            if most > self.sources.prices.npc_buys(item_id):
                had = out.get(item_id, (0, 0))
                out[item_id] = (had[0] + count, max(had[1], most))
        for item_id, most in self.lacking().items():
            out[item_id] = (1, most)
        return out

    def _for_others(self) -> dict[int, int]:
        """The goods no merchant here has that it lacks for the parts of the other dwarves."""
        out: dict[int, int] = {}
        for item_id, count in self.circle.needs().items():
            part, missing = self._recipe_of(item_id), count - self.have(item_id)
            if part is not None and missing > 0:
                for i, n in self.bill(part, -(-missing // part.product_count)).lacks.items():
                    if self.sources.merchant(i) is None:
                        out[i] = out.get(i, 0) + n
        return out

    def next_gear(self) -> tuple[Recipe, float] | None:
        """
        The piece of gear worth making next, whether or not the goods for it are at hand, and what share of their
        worth it can pay the players for them; ``None``: none pays, or the shelf is full.
        """
        prices, found, needs = self.sources.prices, [], self.circle.needs()
        for recipe in self.finals():
            product = recipe.product_id
            if not self.is_gear(product) or self.book.refusal(recipe) or recipe.mp > (self.session.char.max_mp or 0) \
                    or not self._can_supply(recipe):
                continue
            # as in :meth:`order`: 2026-12-30 a dwarf would have bought the goods for a necklace it then had no order for
            chance = self.demand.chance(product, self.sells_unseen(product))
            # another character of the player waits for it: it goes for sure, and saves what it costs in a shop
            ours = self.at_hand(product) < needs.get(product, 0)
            if ours:
                chance = 1.0
            elif self.at_hand(product) >= round(self.shelf(recipe) * chance):
                continue
            here = other = floor = 0.0
            goods = Bill.of(recipe, 1, self._maker).lacks
            for item_id, count in goods.items():
                sold = self.sources.merchant(item_id)
                here += sold * count if sold is not None else 0.0
                other += self._worth(item_id) * count if sold is None else 0.0
                floor += prices.floor(item_id) * count if sold is None else 0.0
            pays = self.sources.worth(product) if ours else self._brings(product) / GEAR_MARGIN
            brings = pays * recipe.success_rate / 100.0 - here
            if brings > floor and other:  # for less than its cost or what a merchant gives nobody sells it anything
                share = brings / other
                if share > 1.0:
                    share = min(1.0 + (share - 1.0) * GIVES_OVER, GOODS_MOST)
                missing = sum(not self._to_be_had(i, n, share) for i, n in goods.items())
                found.append((chance * (brings - floor) * UNSEEN ** missing, recipe, share))
        best = max(found, key=lambda f: f[0], default=None)
        return best[1:] if best is not None else None

    def _to_be_had(self, item_id: int, count: int, share: float) -> bool:
        """It has the goods, a merchant here sells them, or a player asked no more than it would pay."""
        if self.have(item_id) >= count or self.sources.merchant(item_id) is not None:
            return True
        prices, most, now = self.sources.prices, self._worth(item_id) * share, self.places.clock()
        return any(r.kind == "ask" and r.price <= most and now - r.time < SEEN_S for r in prices.seen.get(item_id, ()))

    def _worth(self, item_id: int) -> float:
        return self.sources.cost(item_id) if item_id in GRADES else self.sources.prices.value(item_id)

    def gear_goods(self) -> dict[int, tuple[int, int]]:
        """What it lacks for the next piece of gear and no merchant here has: item id -> (count, the most it pays)."""
        found = self.next_gear()
        if found is None:
            return {}
        recipe, share = found
        goods = {i: (n, int(self._worth(i) * share)) for i, n in self.bill(recipe, 1).lacks.items()
                 if self.sources.merchant(i) is None and self.circle.maker(i) is None}
        return {i: (n, most) for i, (n, most) in goods.items() if most > self.sources.prices.npc_buys(i)}

    # -- the circle -------------------------------------------------------------------------------------------------------

    def role(self) -> CraftRole:
        return self.circle.role(self.session.char.level)

    def grade(self, item_id: int) -> str:
        row = self.session.knowledge.item(item_id)
        return grade_of(row) if row is not None else ""

    def tell(self) -> None:
        """Write down for the other dwarves what it makes and what it lacks."""
        s, found = self.session, self.next_gear()
        lacks = self.bill(found[0], 1).lacks if found is not None else {}
        needs = {i: n for i, n in lacks.items() if self.sources.merchant(i) is None and self.book.making(i)}
        self.circle.tell(Smith(self.circle.account, s.conn.character_name, s.char.level, self.book.skill(),
                               max(self.places.places(True) - len(s.recipe_books.get(True, ())), 0), s.adena,
                               [int(v) for v in s.position], sorted(r.id for r in self.book.known()), needs,
                               self.circle.clock()))

    def goods_for(self, smith: Smith) -> dict[int, int]:
        """What of the bag another dwarf needs more than this one: item id -> count."""
        found, recipes = self.next_gear(), self.recipes_for_others()
        mine = self.bill(found[0], 1).taken if found is not None else {}
        goods = {i: min(n, self.session.item_count(i) - mine.get(i, 0)) for i, n in smith.needs.items()}
        goods.update((i, 1) for i, account in recipes.items() if account == smith.account)
        return {i: n for i, n in goods.items() if n > 0}

    def _can_supply(self, recipe: Recipe, ahead: int = 0) -> bool:
        return all(self.breaks(GRADES[i], ahead) for i, _ in recipe.ingredients if i in GRADES)

    def _most(self, recipe: Recipe, crystal: int, count: int) -> int:
        """What a crystal may cost for the work to pay."""
        others = sum(self.unit(i) * n for i, n in recipe.ingredients if i != crystal)
        brings = self.sources.worth(recipe.product_id) * recipe.product_count * recipe.success_rate / 100.0 / MARGIN
        cost = self.sources.cost(crystal)
        if self.sources.scrap(GRADES[crystal], 1) is None:  # no merchant's gear to break instead: as any other buyer
            cost = max(cost, self.sources.prices.most(crystal))
        return max(int(min((brings - others) / count, cost)), 0)

    def wanted_scrap(self) -> dict[int, int]:
        """The small pieces it asks the players for by name, to break them: item id -> the most it pays."""
        wants = self.wants()
        pieces = {i for i in self.sources.gear() if 0 < self.sources.crystals_in(i) <= SCRAP_LARGEST}
        worth = {i: self.scrap_worth(i, wants) for i in pieces}
        return {i: w for i, w in worth.items() if w > self.sources.prices.npc_buys(i)}

    def scrap_worth(self, item_id: int, wants: dict[int, tuple[int, int]] | None = None) -> int:
        """What a player's piece of gear is worth to it for the crystals; 0: it does not need them."""
        row = self.session.knowledge.item(item_id)
        grade = row["crystal_type"] if row is not None else None
        if grade not in CRYSTALS or not self.breaks(grade):
            return 0
        crystal, inside = CRYSTALS[grade][1], self.sources.crystals_in(item_id)
        lacks, most = (self.wants() if wants is None else wants).get(crystal, (0, 0))
        own = min(inside, lacks) * most + max(inside - lacks, 0) * self.sources.prices.npc_buys(crystal) if lacks else 0
        return max(own, self.crystals.scrap_worth(item_id) if self.crystals is not None else 0)

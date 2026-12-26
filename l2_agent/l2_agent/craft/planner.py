"""What is worth making: which recipe, how often, what it takes, and what of the bag is only there to be used up."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .recipes import Recipe, RecipeBook
from .workshop import CRYSTALLIZE, CRYSTALS

if TYPE_CHECKING:
    from ..market.demand import DemandMemory
    from ..market.sources import ItemSources

#: a thing is made to be sold when it brings at least this much more than it costs
MARGIN = 1.1
#: it hopes for at most this much over the prices the players were seen to pay
SEEN_PRICE = 1.15
#: runs of one recipe kept on the shelf when everybody buys it (soulshots: 156 a run), fewer when few do
STOCK_RUNS = 20
#: the chance that a thing it knows nothing about sells (as in :mod:`l2_agent.market.disposition`)
SELLS = 0.7
#: gear with more crystals in it than this is not asked for: its owner sells it whole for more
SCRAP_LARGEST = 100
#: materials of this many shelves are held back from a sale
KEEP_SHELVES = 2
#: what a crafter pays for a recipe it lacks, in reference prices: no merchant has them
RECIPE_WORTH = 2.0
#: at most this share of the adena goes into the materials of one order
SPENDS = 0.4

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


class CraftPlanner:
    """The judgement of one crafter. ``own``: what it uses itself and how much of it it wants (item id -> count)."""

    def __init__(self, book: RecipeBook, sources: ItemSources, demand: DemandMemory,
                 own: Callable[[], dict[int, int]] = dict, shots: frozenset[int] = frozenset()):
        self.book = book
        self.session = book.session
        self.sources = sources
        self.demand = demand
        self.own = own
        #: what a crafter looks for recipes of
        self.shots = shots

    # -- the bag ---------------------------------------------------------------------------------------------------------

    def products(self) -> set[int]:
        """What it makes: the part over its own use is for sale."""
        return {r.product_id for r in self.book.known()}

    def keeps(self) -> dict[int, int]:
        """What is not for sale (item id -> count): its own supply, the materials of its recipes, a recipe to learn."""
        out: dict[int, int] = {i: n for i, n in self.own().items() if i in self.products()}
        for recipe in self.book.known():
            for item_id, count in recipe.ingredients:
                out[item_id] = max(out.get(item_id, 0), count * STOCK_RUNS * KEEP_SHELVES)
        for crystal in GRADES.keys() & out.keys():  # and the gear that will be broken for them
            need = out[crystal] // KEEP_SHELVES - self.session.item_count(crystal)
            for item in self.scraps(crystal, need) if self.breaks(GRADES[crystal]) else ():
                out[item["item_id"]] = out.get(item["item_id"], 0) + 1
        for recipe in self.to_learn():
            out[recipe.item_id] = 1
        return out

    def to_learn(self) -> list[Recipe]:
        """The recipes in the bag the character does not know yet and could."""
        found = []
        for item in self.session.char.items:
            row = self.session.knowledge.item(item["item_id"])
            if row is not None and row["etcitem_type"] == "RECIPE":
                recipe = self.book.by_item(item["item_id"])
                if recipe is not None and not self.book.refusal(recipe) and not self.book.knows(recipe):
                    found.append(recipe)
        return found

    # -- prices ----------------------------------------------------------------------------------------------------------

    def cost(self, recipe: Recipe) -> float:
        """What one piece costs."""
        runs = sum(self.sources.cost(i) * n for i, n in recipe.ingredients)
        return runs / (recipe.product_count * recipe.success_rate / 100.0)

    def price(self, item_id: int) -> int:
        """What it asks for a piece of its work: its own price, but not under the cost and not over the merchant."""
        costs = [self.cost(r) for r in self.book.known() if r.product_id == item_id]
        prices = self.sources.prices
        least = min(costs, default=0.0) * (1.0 if prices.shelf.get(item_id, {}).get("marks") else MARGIN)
        return max(round(min(max(prices.ask(item_id), least), self.sources.worth(item_id))), 1)

    def least(self, item_id: int) -> int:
        """The least it takes for one: what it cost."""
        return round(min((self.cost(r) for r in self.book.known() if r.product_id == item_id), default=0.0))

    # -- what to make ----------------------------------------------------------------------------------------------------

    def order(self) -> Order | None:
        """The best thing to make now, with what is in the bag and at the merchants of the town."""
        s, own = self.session, self.own()
        orders = []
        for recipe in self.book.known():
            product = recipe.product_id
            if recipe.mp > (s.char.max_mp or 0) or self.book.refusal(recipe):
                continue
            have, need = s.item_count(product), own.get(product, 0)
            sells = self.demand.chance(product, SELLS)
            shelf = round(STOCK_RUNS * sells)
            for mine in (True, False):
                wanted = need - have if mine else need + shelf * recipe.product_count - have
                runs = min(-(-wanted // recipe.product_count) if mine else wanted // recipe.product_count, STOCK_RUNS)
                found = self._afford(recipe, runs, mine) if runs > 0 else None
                if found is not None:
                    orders.append(found)
                    break
        return max(orders, key=lambda o: (o.own, o.gain), default=None)

    def _afford(self, recipe: Recipe, runs: int, own: bool) -> Order | None:
        """``runs`` or as many as the materials and the adena allow, when it pays."""
        budget = self.session.adena * SPENDS
        while runs > 0:
            supply = self._supply(recipe, runs)
            if supply is not None and supply[2] <= budget:
                break
            runs //= 2
        else:
            return None
        buy, paid, _ = supply
        pieces = recipe.product_count * recipe.success_rate / 100.0
        in_bag = sum(self.sources.cost(i) * min(n * runs, self.session.item_count(i)) for i, n in recipe.ingredients)
        cost = (paid + in_bag) / (pieces * runs)
        worth = self.sources.worth(recipe.product_id)
        # its own: cheaper than bought; for sale: a margin, and at the price the players were seen to pay
        price = worth if own else self.price(recipe.product_id)
        seen = self.sources.prices.market(recipe.product_id)
        if seen is not None and not own:
            price = min(price, seen * SEEN_PRICE)
        if cost * (1.0 if own else MARGIN) > price + 0.5:
            return None
        return Order(recipe, runs, cost, price, buy, own)

    def _supply(self, recipe: Recipe, runs: int) -> tuple[dict[int, int], float, float] | None:
        """
        What to buy at the merchants for ``runs``, what of its price goes into these runs and the price itself;
        ``None``: something is not to be had here.
        """
        buy, paid, over = {}, 0.0, 0.0
        for item_id, count in recipe.ingredients:
            lacks = count * runs - self.session.item_count(item_id)
            if lacks <= 0:
                continue
            grade, price = GRADES.get(item_id), self.sources.merchant(item_id)
            if price is not None:
                buy[item_id] = lacks
                paid += price * lacks
                continue
            if grade is None or not self.breaks(grade):
                return None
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

    # -- crystals ---------------------------------------------------------------------------------------------------------

    def breaks(self, grade: str) -> bool:
        """Whether the character can break gear of ``grade``."""
        have = next((int(k["level"]) for k in self.session.char.skills if k["id"] == CRYSTALLIZE), 0)
        return have >= CRYSTALS.get(grade, (99, 0))[0]

    def scraps(self, crystal: int, lacks: int, bought: frozenset[int] = frozenset()) -> list[dict]:
        """
        The spare gear of the bag to break for ``lacks`` crystals, the smallest first. A big piece stays whole when its
        sale brings more than the crystals: those over the need count only what a merchant gives for them. ``bought``: pieces bought to be broken.
        """
        prices, out = self.sources.prices, []
        for item in sorted(self.spare(GRADES[crystal]), key=lambda i: self.sources.crystals_in(i["item_id"])):
            if lacks <= 0:
                break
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
        """The gear of ``grade`` in the bag that is not worn. What is better than the worn is put on before."""
        out = []
        for item in self.session.char.items:
            row = self.session.knowledge.item(item["item_id"])
            if row is not None and row["type"] in ("Weapon", "Armor") and row["crystal_type"] == grade \
                    and not item.get("equipped") and not item.get("enchant") and self.sources.crystals_in(item["item_id"]):
                out.append(item)
        return out

    # -- what it buys of players --------------------------------------------------------------------------------------------

    def wants(self) -> dict[int, tuple[int, int]]:
        """What it buys of players: item id -> (count, the most it pays). Crystals and the recipes it lacks."""
        out: dict[int, tuple[int, int]] = {}
        for recipe in self.book.known():
            for item_id, count in recipe.ingredients:
                lacks = count * STOCK_RUNS - self.session.item_count(item_id)
                if item_id in GRADES and lacks > 0:
                    most = self._most(recipe, item_id, count)
                    if most > max(self.sources.prices.npc_buys(item_id), out.get(item_id, (0, 0))[1]):
                        out[item_id] = (lacks, most)
        for product in self.shots:
            for recipe in self.book.making(product):
                if not self.book.refusal(recipe) and not self.book.knows(recipe) \
                        and not self.session.item_count(recipe.item_id) and self._can_supply(recipe):
                    out[recipe.item_id] = (1, int(self.sources.prices.reference(recipe.item_id) * RECIPE_WORTH))
        return out

    def _can_supply(self, recipe: Recipe) -> bool:
        return all(self.breaks(GRADES[i]) for i, _ in recipe.ingredients if i in GRADES)

    def _most(self, recipe: Recipe, crystal: int, count: int) -> int:
        """What a crystal may cost for the work to pay."""
        others = sum(self.sources.cost(i) * n for i, n in recipe.ingredients if i != crystal)
        brings = self.sources.worth(recipe.product_id) * recipe.product_count * recipe.success_rate / 100.0 / MARGIN
        return max(int(min((brings - others) / count, self.sources.cost(crystal))), 0)

    def wanted_scrap(self) -> dict[int, int]:
        """The small pieces it asks the players for by name, to break them: item id -> the most it pays."""
        if not any(i in GRADES for i in self.wants()):
            return {}
        pieces = {i for i in self.sources.gear() if 0 < self.sources.crystals_in(i) <= SCRAP_LARGEST}
        worth = {i: self.scrap_worth(i) for i in pieces}
        return {i: w for i, w in worth.items() if w > self.sources.prices.npc_buys(i)}

    def scrap_worth(self, item_id: int) -> int:
        """What a player's piece of gear is worth to it for the crystals; 0: it does not need them."""
        row = self.session.knowledge.item(item_id)
        grade = row["crystal_type"] if row is not None else None
        if grade not in CRYSTALS or not self.breaks(grade):
            return 0
        crystal, inside = CRYSTALS[grade][1], self.sources.crystals_in(item_id)
        lacks, most = self.wants().get(crystal, (0, 0))
        return min(inside, lacks) * most + max(inside - lacks, 0) * self.sources.prices.npc_buys(crystal) if lacks else 0

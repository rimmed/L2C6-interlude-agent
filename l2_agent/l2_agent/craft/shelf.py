"""
Which recipes are worth a place in the book: it holds 50 of the 737 there are (up to 98 with Expand Dwarven Craft).

No recipe is listed by hand. A thing is worth what it earns in a day at the prices and the demand the crafter has seen;
a part, by itself, what it saves in the things of the same book. So every recipe is worth what the book as a whole
loses without it, and a piece is compared together with the parts that only it needs, by the place they take.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .recipes import Recipe

if TYPE_CHECKING:
    from .planner import CraftPlanner

#: a thing nobody has an opinion of sells this many shelves a day, when everybody buys it (estimate)
SHELVES_A_DAY = 2.0
#: a crafter spends this many full bars of MP a day on one thing (estimate)
BARS_A_DAY = 6.0
#: a part no monster and no merchant gives, only another crafter: it is found this often (estimate)
PART_FOUND = 0.5
#: a recipe that is used up by each run, when no monster gives it and nobody was seen to trade it (estimate)
PAPER_RARE = 0.1
#: stores that sold it are rivals this long
RIVALS_S = 24 * 3600.0
#: a recipe of the book gives way only to one worth this much more ...
REPLACE = 1.3
#: ... and to earn its own price again it had this many days: a forgotten recipe is gone for good
RECIPE_DAYS = 10.0
#: places of the book left free for a better recipe
SPARE = 2
#: places when the server has not said how many there are
BOOK = 50
#: a decision holds this long, the same recipes given
DECIDED_S = 600.0
#: of the things players asked for, so many are looked at for a recipe to buy or to hunt for
LOOKED_FOR = 12
#: a recipe may cost what it earns in so many days
PAYS_IN_DAYS = 3.0


class RecipeValue:
    """What recipes earn one crafter, in adena a day."""

    def __init__(self, planner: CraftPlanner, clock: Callable[[], float] = time.time, ahead: int = 0):
        self.planner = planner
        self.clock = clock
        #: with the skills it will have so many levels on
        self.ahead = ahead
        #: recipe item -> whether a monster gives it
        self._given: dict[int, bool] = {}

    def usable(self, recipe: Recipe) -> bool:
        p = self.planner
        return not p.refuses(recipe, self.ahead) and recipe.mp <= (p.session.char.max_mp or 0) \
            and p._can_supply(recipe, self.ahead)

    def of(self, recipes: Iterable[Recipe]) -> "Books":
        recipes = [r for r in recipes if self.usable(r)]
        self._look_up({r.item_id for r in recipes if any(i == r.item_id for i, _ in r.ingredients)})
        return Books(self, recipes)

    def _look_up(self, papers: set[int]) -> None:
        """Which of the ``papers`` monsters give."""
        if papers := papers - self._given.keys():
            given = {row["item_id"] for row in self.planner.session.knowledge.givers(sorted(papers))}
            if given:  # none at all: the reference may be unavailable, asked again next time
                self._given.update({i: i in given for i in papers})

    def paper_found(self, item_id: int) -> float:
        """The chance to get one more copy of a recipe: most pieces of the grades B, A and S use one up."""
        rare = not self._given.get(item_id, True) and self.planner.sources.prices.market(item_id) is None
        return PAPER_RARE if rare else PART_FOUND

    def rivals(self, item_id: int) -> int:
        """How many others were seen to sell it."""
        now = self.clock()
        return len({r.who for r in self.planner.sources.prices.seen.get(item_id, ())
                    if r.kind == "ask" and now - r.time < RIVALS_S})


class Books:
    """The value of one set of recipes and of those without one of them. The prices are looked up once."""

    def __init__(self, value: RecipeValue, recipes: list[Recipe]):
        self.value = value
        self.recipes = {r.id: r for r in recipes}
        self._eats = {r.id: {i for i, _ in r.ingredients} for r in recipes}
        self._makes: dict[int, list[int]] = {}
        for r in recipes:
            self._makes.setdefault(r.product_id, []).append(r.id)
        self._trees: dict[int, set[int]] = {}
        self._earnings: dict[tuple[int, frozenset[int]], tuple[float, float]] = {}
        self._got: dict[int, tuple[float, float, float]] = {}
        #: the same for what goes into the parts another dwarf of the circle makes
        self._lent: dict[int, tuple[float, float, float]] = {}
        #: product -> the chance that it sells, how many it uses itself
        self._sale: dict[int, tuple[float, int]] = {}

    def total(self, ids: set[int] | frozenset[int]) -> float:
        """Adena a day of the book with ``ids``: each of its whole things, the parts made where that is cheaper."""
        known = self.recipes.keys() & ids
        parts = set().union(*(self._eats[i] for i in known))
        things: dict[int, list[tuple[float, float]]] = {}
        for i in known:
            if self.recipes[i].product_id not in parts:
                things.setdefault(self.recipes[i].product_id, []).append(self._earned(i, known))
        # two recipes of one thing (with 60 % and 100 % success) share its buyers, and each uses copies of its own up:
        # the second one works when there are none for the first
        whole = 0.0
        for ways in things.values():
            without = 1.0
            for earns, found in sorted(ways, reverse=True):
                whole += earns * without
                without *= 1.0 - found
        return whole

    def _earned(self, recipe_id: int, known: set[int]) -> tuple[float, float]:
        """
        What the thing earns when it is made with the recipes ``known`` (only those of its own parts matter), and the
        chance to get what it takes, which is in the first number already.
        """
        with_these = frozenset(self._tree(recipe_id) & known)
        if (recipe_id, with_these) not in self._earnings:
            makers = {self.recipes[i].product_id: self.recipes[i] for i in sorted(with_these)}
            self._earnings[recipe_id, with_these] = self._earns(self.recipes[recipe_id], makers, {})
        return self._earnings[recipe_id, with_these]

    def _tree(self, recipe_id: int) -> set[int]:
        """The recipes of its parts, of their parts and so on."""
        if recipe_id not in self._trees:
            tree, look = set(), [recipe_id]
            while look:
                more = {i for item_id in self._eats[look.pop()] for i in self._makes.get(item_id, ())} - tree
                tree |= more
                look += more
            self._trees[recipe_id] = tree
        return self._trees[recipe_id]

    def users(self, ids: set[int]) -> dict[int, set[int]]:
        """Recipe -> the recipes of ``ids`` its product goes into."""
        eats: dict[int, set[int]] = {}
        for i in ids:
            for item_id in self._eats.get(i, ()):
                eats.setdefault(item_id, set()).add(i)
        return {i: eats.get(self.recipes[i].product_id, set()) for i in ids if i in self.recipes}

    @staticmethod
    def alone_for(recipe_id: int, users: dict[int, set[int]]) -> set[int]:
        """``recipe_id`` and the recipes that serve nothing without it."""
        out = {recipe_id}
        while more := {i for i, by in users.items() if i not in out and by and by <= out}:
            out |= more
        return out

    def _earns(self, recipe: Recipe, makers: dict[int, Recipe], costs: dict) -> tuple[float, float]:
        planner, product = self.value.planner, recipe.product_id
        pieces = recipe.product_count * recipe.success_rate / 100.0
        cost, mp, found = self._made(recipe, makers, costs, frozenset({product}))
        if product not in self._sale:
            chance = planner.demand.chance(product, planner.sells_unseen(product))
            chance *= planner.role().weight(planner.grade(product)) / (1 + self.value.rivals(product))
            if planner.circle.maker(product) is not None:  # they share the buyers
                chance /= 2.0
            self._sale[product] = (chance, planner.supply().get(product, 0))
        chance, own = self._sale[product]
        runs = min(planner.shelf(recipe) * SHELVES_A_DAY * chance,
                   BARS_A_DAY * (planner.session.char.max_mp or 0) / max(mp * pieces, 1.0))
        saved = max(planner.sources.worth(product) - cost, 0.0) * own if own else 0.0
        return (max(planner.sale(product, cost) - cost, 0.0) * runs * pieces + saved) * found, found

    def _made(self, recipe: Recipe, makers: dict[int, Recipe], costs: dict,
              inside: frozenset) -> tuple[float, float, float]:
        """What one piece costs, the MP it takes, parts and all, and the chance to get the parts it cannot make."""
        cost, mp, found = 0.0, float(recipe.mp), 1.0
        for item_id, count in recipe.ingredients:
            one = self._one(item_id, makers, costs, inside)
            cost, mp, found = cost + one[0] * count, mp + one[1] * count, found * one[2]
        pieces = recipe.product_count * recipe.success_rate / 100.0
        return cost / pieces, mp / pieces, found

    def _one(self, item_id: int, makers: dict[int, Recipe], costs: dict, inside: frozenset) -> tuple[float, float, float]:
        if item_id in inside:
            return self._get(item_id)
        if item_id not in costs:
            best, part = self._get(item_id), makers.get(item_id)
            if part is not None:
                made = self._made(part, makers, costs, inside | {item_id})
                best = max(best, made, key=lambda way: (way[2], -way[0]))  # one it can count on first
            lent = self.value.planner.circle.maker(item_id)
            if lent is not None:  # another dwarf of the circle makes it, with its own MP
                cost, _, found = self._made(lent, {}, self._lent, inside | {item_id})  # out of its own parts
                best = max(best, (cost, 0.0, found), key=lambda way: (way[2], -way[0]))
            costs[item_id] = best
        return costs[item_id]

    def _get(self, item_id: int) -> tuple[float, float, float]:
        """The same for one that is bought or gathered."""
        if item_id not in self._got:
            planner = self.value.planner
            row = planner.session.knowledge.item(item_id)
            if planner.sources.merchant(item_id) is not None:
                self._got[item_id] = (planner._got(item_id), 0.0, 1.0)
            elif row is not None and row["etcitem_type"] == "RECIPE":
                self._got[item_id] = (planner._got(item_id), 0.0, self.value.paper_found(item_id))
            elif planner.book.making(item_id):
                self._got[item_id] = (planner.sources.prices.value(item_id), 0.0, PART_FOUND)
            else:
                self._got[item_id] = (planner._got(item_id), 0.0, 1.0)
        return self._got[item_id]


@dataclass
class Choice:
    """What to do with the recipes."""

    learn: list[Recipe] = field(default_factory=list)
    #: known ones that give their place to those, the weakest first
    forget: list[Recipe] = field(default_factory=list)
    #: recipe items of no use: for sale
    spare: set[int] = field(default_factory=set)
    #: ... and those of them that are only spare for want of a place, with the adena a day they would have earned
    crowded: list[Recipe] = field(default_factory=list)
    passed: float = 0.0


class RecipeShelf:
    """The places of the books of one crafter: what to learn, what to forget, what to sell, what to look for."""

    def __init__(self, planner: CraftPlanner, clock: Callable[[], float] = time.time, ahead: int = 0):
        self.planner = planner
        self.value = RecipeValue(planner, clock, ahead)
        self.clock = clock
        self._choice: tuple[tuple, float, Choice] = ((), -math.inf, Choice())
        self._lacking: tuple[tuple, float, dict[int, int]] = ((), -math.inf, {})

    def places(self, dwarven: bool) -> int:
        """The recipes a book is filled with."""
        said = getattr(self.planner.session, "storage", {}).get("dwarf_recipes" if dwarven else "recipes", 0)
        return max((said or BOOK) - SPARE, 1)

    def choose(self, offered: list[Recipe]) -> Choice:
        """Of the ``offered`` recipes (in the bag or the warehouse, not known, not above the character's skill)."""
        known = self.planner.book.known()
        key = (frozenset(r.id for r in known), frozenset(r.id for r in offered), self.places(True), self.places(False))
        if self._choice[0] != key or self.clock() - self._choice[1] >= DECIDED_S:
            self._choice = (key, self.clock(), self._choose(known, offered) if offered else Choice())
        return self._choice[2]

    def _choose(self, known: list[Recipe], offered: list[Recipe]) -> Choice:
        pool = {r.id: r for r in (*known, *offered)}
        mine = {r.id for r in known}
        books = self.value.of(pool.values())
        ids = set(pool)
        # of no use to anything here: not learned at all. A known one stays as long as there is room
        whole = books.total(ids)
        for i in sorted(ids - mine, key=lambda i: whole - books.total(ids - {i})):
            if books.total(ids) - books.total(ids - {i}) <= 0.0:
                ids.discard(i)
        fits, useful, forget = set(ids), books.total(ids), []
        for dwarven in (True, False):
            room = self.places(dwarven)
            while len(held := {i for i in ids if pool[i].dwarven == dwarven}) > room and ids - mine:
                users = books.users(ids)
                out = min((self._piece(books, ids, i, pool, mine, users) for i in sorted(held)), key=lambda p: p[0])[1]
                forget += [pool[i] for i in sorted(out & mine)]
                ids -= out
        if forget and books.total(ids) <= books.total(mine):  # one by one it went astray: the book is better as it is
            ids, forget = set(mine), []
        learn = [pool[i] for i in ids - mine]
        return Choice(sorted(learn, key=lambda r: r.id), forget if learn else [],
                      {r.item_id for r in offered if r.id not in ids},
                      [r for r in offered if r.id in fits - ids], max(useful - books.total(ids), 0.0))

    def _piece(self, books: Books, ids: set[int], recipe_id: int, pool: dict[int, Recipe],
               mine: set[int], users: dict[int, set[int]]) -> tuple[float, set[int]]:
        """What the book loses a place without the recipe and what only it needs, and which these are."""
        piece = books.alone_for(recipe_id, users)
        loses = books.total(ids) - books.total(ids - piece)
        known = piece & mine
        if known:  # it earned its place, and is not to be had again for nothing
            loses = loses * REPLACE + sum(self._price(pool[i]) for i in known) / RECIPE_DAYS
        return loses / len(piece), piece

    def _price(self, recipe: Recipe) -> float:
        return self.planner.sources.prices.reference(recipe.item_id)

    def lacking(self) -> dict[int, int]:
        """
        Recipes it would like to have (recipe item -> the most it pays): for the things players asked for and the player's
        other characters lack, the parts of what it makes, the shots.
        """
        planner = self.planner
        known = planner.book.known()
        key = (frozenset(r.id for r in known),)
        if self._lacking[0] != key or self.clock() - self._lacking[1] >= DECIDED_S:
            self._lacking = (key, self.clock(), self._find_lacking(known))
        return {i: most for i, most in self._lacking[2].items() if not planner.session.item_count(i)}

    def _find_lacking(self, known: list[Recipe]) -> dict[int, int]:
        planner = self.planner
        makes = {r.product_id for r in known}
        parts = sorted({i for r in known for i, _ in r.ingredients} - makes)
        mine, out = {r.id for r in known}, {}
        wholes = [r for r in known if r.product_id not in {i for k in known for i, _ in k.ingredients}]
        # the missing parts of each thing it makes, then the things others look for with their parts
        groups = [self._with_parts(r, makes) - {r} for r in wholes if any(i in parts for i, _ in r.ingredients)]
        for product in dict.fromkeys((*planner.shots, *planner.circle.needs(), *planner.demand.wished(LOOKED_FOR))):
            if product not in makes:
                groups += [self._with_parts(r, makes) for r in planner.book.making(product) if self.value.usable(r)]
        for group in filter(None, groups):
            books = self.value.of((*known, *group))
            earns = (books.total(mine | {r.id for r in group}) - books.total(mine)) / len(group)
            if earns <= 0.0 or not self._fits(known, group):
                continue
            for recipe in group:
                most = min(earns * PAYS_IN_DAYS, self._price(recipe) * planner.recipe_worth)
                out[recipe.item_id] = max(int(most), out.get(recipe.item_id, 1))
        return out

    def _with_parts(self, recipe: Recipe, makes: set[int]) -> set[Recipe]:
        """``recipe`` and those of its parts, down to the materials, that are not known."""
        out, look = {recipe}, [recipe]
        while look:
            for item_id, _ in look.pop().ingredients:
                if item_id in makes or any(r.product_id == item_id for r in out):
                    continue
                part = next((r for r in self.planner.book.making(item_id) if self.value.usable(r)), None)
                if part is not None:
                    out.add(part)
                    look.append(part)
        return out

    def _fits(self, known: list[Recipe], group: set[Recipe]) -> bool:
        """Whether there is room for the group, or it is so good that others give way to it."""
        if all(sum(r.dwarven == d for r in (*known, *group)) <= self.places(d) for d in (True, False)):
            return True
        return len(self._choose(known, sorted(group, key=lambda r: r.id)).learn) == len(group)

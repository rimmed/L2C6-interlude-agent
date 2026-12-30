"""
What a player would have a crafter make out of its own goods. It picks one piece first, better than the worn, holds back the
goods for it, buys or hunts the rest, and orders once all are there. 2026-12-30: 263 of 267 players could wear something better
from the recipes the dwarves knew, 24 had the goods for anything at all and none for what it needed: goods sold as they come
never make a piece.

    cost  = (goods + fees) / the chance that it works
    worth it when cost <= (1 - SAVES) x what the finished piece costs
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..craft.bill import Bill
from ..craft.recipes import Recipe
from ..knowledge import GRADED_SHOTS
from .crafters import Crafter, KnownCrafters
from .journal import MarketLog

#: the finished piece must cost at least this much more: the bother of the gathering
SAVES = 0.1
#: a recipe that fails: the goods and the fee are gone then. Who takes every risk goes for one that fails so often
FAILS_MOST = 0.7
#: what an hour of play brings per level (adena, an estimate as ``desk.ADENA_PER_LEVEL_MIN``), and the hours a piece may take
HOUR_PER_LEVEL, HOURS = 2400.0, 6.0
#: a piece with nothing gathered for it yet is liked this much of one whose goods are all there
BEGUN = 0.25
#: another piece must be this much better than the chosen one: who changes its mind gathers for nothing
SWITCH = 1.5
#: no goods more for it in this long: it is left alone as long again
STUCK_S = 12 * 3600.0
#: shots ordered at once (runs), and how such an order stands beside a piece of gear (a log ratio of damage)
SHOT_RUNS, SHOTS_LIKED = 10, 0.15
#: a thing to be sold must bring this much more than the goods and the fees
SALE_MARGIN = 1.2
#: the chance that a thing it knows nothing about sells
SELLS = 0.5
#: goods it lacks may cost it more than their worth when the piece bears it: this share of what is over, up to so much
GIVES_OVER, GOODS_MOST = 0.6, 1.5
#: at most this share of the adena goes into one order, the fees and the goods still bought for it
SPENDS = 0.6
#: the fee of a crafter that named none: this share of what the work saves
GUESSED = 0.4
#: how long one look at it all holds (seconds)
LOOKED_S = 20.0


@dataclass
class CraftPlan:
    """One thing to be made by one crafter."""

    crafter: Crafter
    bill: Bill
    #: ``wear``, ``shots`` or ``sale``
    use: str
    #: what the goods and the fees come to, and what the finished thing costs otherwise
    cost: float
    worth: float
    score: float
    #: how much of the goods is there, 0 to 1 (by their worth)
    there: float

    @property
    def recipe(self) -> Recipe:
        return self.bill.recipe

    @property
    def fees(self) -> int:
        return sum(self.crafter.fees[s.recipe.id] * s.runs for s in self.bill.steps)

    @property
    def goods(self) -> dict[int, int]:
        """All it takes, what is there and what is missing."""
        return {i: self.bill.taken.get(i, 0) + self.bill.lacks.get(i, 0) for i in (*self.bill.taken, *self.bill.lacks)}


class CraftWish:
    """The orders one player has in mind for the crafters it knows (``known``)."""

    def __init__(self, session, known: KnownCrafters, better: Callable[[int], float], sources, demand,
                 have: Callable[[int], int], risk: float = 0.5, shots: Callable[[], dict[int, int]] = dict,
                 makes: Callable[[int], bool] = lambda _item_id: False, saved: Callable[[], int] = lambda: 0,
                 path: Path | None = None, log: MarketLog | None = None, clock: Callable[[], float] = time.time):
        self.session = session
        self.known = known
        #: how much better than the worn a piece is, 0: it does not want it (``GearWish.better``)
        self.better = better
        self.sources = sources
        self.demand = demand
        #: how many of a thing it has, in the bag or in the warehouse
        self.have = have
        self.risk = risk
        #: the shots it uses and how many it wants
        self.shots = shots
        #: what it can make itself: no business for another
        self.makes = makes
        #: adena that is not to be spent
        self.saved = saved
        self.path = path
        self.log = log
        self.clock = clock
        #: the chosen recipe, how much of its goods was there at most and when that was; recipe -> left alone until then
        self.chosen, self.best, self.best_at = 0, 0.0, 0.0
        self.left: dict[int, float] = {}
        self._recipes: tuple[frozenset[int], dict[int, Recipe]] = (frozenset(), {})
        self._looked: tuple[float, CraftPlan | None] = (-LOOKED_S, None)
        if path is not None and path.exists():
            self._load()

    # -- the chosen one --------------------------------------------------------------------------------------------------

    def plan(self) -> CraftPlan | None:
        """What it gathers for; looked at anew now and then (:meth:`look_again`)."""
        if self.clock() - self._looked[0] >= LOOKED_S:
            self._looked = self.clock(), self._choose()
        return self._looked[1]

    def look_again(self) -> None:
        """The bag or the crafters changed."""
        self._looked = (-LOOKED_S, None)

    def _choose(self) -> CraftPlan | None:
        now = self.clock()
        self.left = {i: until for i, until in self.left.items() if until > now}
        plans = [p for p in self._plans(self._for_itself) if p.recipe.id not in self.left]
        best = max(plans, key=lambda p: p.score, default=None)
        mine = max((p for p in plans if p.recipe.id == self.chosen), key=lambda p: p.score, default=None)
        if mine is not None and best.score < mine.score * SWITCH:
            best = mine
        before = self.chosen, self.best, self.best_at, len(self.left)
        if best is None:
            self.chosen, self.best, self.best_at = 0, 0.0, 0.0
        elif best.recipe.id != self.chosen or best.there > self.best:
            if self.log and best.recipe.id != self.chosen:
                self.log.write("craft_wish", recipe=best.recipe.id, item_id=best.recipe.product_id, use=best.use, there=round(best.there, 2),
                               cost=round(best.cost), worth=round(best.worth), crafter=best.crafter.name, lacks=best.bill.lacks)
            self.chosen, self.best, self.best_at = best.recipe.id, best.there, now
        elif now - self.best_at >= STUCK_S and best.bill.lacks:
            self.left[self.chosen] = now + STUCK_S
            self.chosen = 0
            return self._choose()
        if before != (self.chosen, self.best, self.best_at, len(self.left)):
            self._save()
        return best

    def ready(self) -> CraftPlan | None:
        """What it can order now, with what a merchant here still has for it: the chosen piece, else a thing to be sold."""
        plan = self.plan()
        if plan is not None and self._complete(plan) and self.known.sits(plan.crafter):
            return plan
        mine = plan.goods if plan is not None else {}
        sales = [p for p in self._plans(self._for_sale) if not p.bill.lacks and not p.goods.keys() & mine.keys()
                 and self.known.sits(p.crafter) and self._complete(p)]
        return max(sales, key=lambda p: p.worth - p.cost, default=None)

    def most(self, plan: CraftPlan) -> int:
        """The most it pays for the last run of ``plan``: over that the finished piece is as good."""
        chance = plan.recipe.success_rate / 100.0
        over = (plan.worth * (1.0 - SAVES) - plan.cost) * chance
        return max(int(plan.crafter.fees[plan.recipe.id] + over), 0)

    def guess_fee(self, recipe: Recipe) -> int:
        """What a crafter that named no fee is likely to take."""
        return max(int(GUESSED * self._saving(recipe)), 0)

    def _saving(self, recipe: Recipe) -> float:
        goods = sum(self._price(i) * n for i, n in recipe.ingredients)
        return self.sources.worth(recipe.product_id) * recipe.product_count * recipe.success_rate / 100.0 - goods

    def wanted(self, recipe: Recipe) -> int:
        """The most it would pay a crafter for a piece nobody it knows makes, 0: no use for it."""
        if 1.0 - recipe.success_rate / 100.0 > FAILS_MOST * self.risk or self.makes(recipe.product_id):
            return 0
        return max(int(self._saving(recipe) - SAVES * self.sources.worth(recipe.product_id)), 0)

    def to_buy(self, plan: CraftPlan) -> dict[int, int]:
        """The goods for it from the merchants here."""
        return {i: n for i, n in plan.bill.lacks.items() if self.sources.merchant(i) is not None}

    def _complete(self, plan: CraftPlan) -> bool:
        buy = self.to_buy(plan)
        price = sum(self.sources.merchant(i) * n for i, n in buy.items())
        return buy.keys() == plan.bill.lacks.keys() and plan.fees + price <= self._purse()

    def _purse(self) -> float:
        return max(self.session.adena - self.saved(), 0) * SPENDS

    def keeps(self) -> dict[int, int]:
        """What it does not part with (item id -> count): the goods for the chosen piece."""
        plan = self.plan()
        return plan.goods if plan is not None else {}

    def lacking(self) -> dict[int, tuple[int, int]]:
        """What it buys of players or hunts for: item id -> (count, the most one is worth to it)."""
        plan = self.plan()
        if plan is None:
            return {}
        lacks = {i: n for i, n in plan.bill.lacks.items() if self.sources.merchant(i) is None}
        missing = sum(self._price(i) * n for i, n in lacks.items())
        if missing <= 0:
            return {}
        over = max(plan.worth * (1.0 - SAVES) - plan.cost, 0.0) * plan.recipe.success_rate / 100.0
        share = min(1.0 + GIVES_OVER * over / missing, GOODS_MOST)
        return {i: (n, most) for i, n in lacks.items()
                if (most := int(self._price(i) * share)) > self.sources.prices.npc_buys(i)}

    # -- all of them -----------------------------------------------------------------------------------------------------

    def _plans(self, weigh: Callable[[Recipe, Crafter], CraftPlan | None]) -> list[CraftPlan]:
        recipes = self._known_recipes()
        found = (weigh(recipes[i], crafter) for crafter in self.known.all() for i in crafter.fees if i in recipes)
        return [plan for plan in found if plan is not None]

    def _known_recipes(self) -> dict[int, Recipe]:
        ids = self.known.recipes()
        if ids != self._recipes[0]:
            rows = self.session.knowledge.recipes(ids=sorted(ids)) if ids else []
            if ids and not rows:
                return {}  # the reference is unavailable: asked again next time
            self._recipes = ids, {r.id: r for r in map(Recipe.of, rows)}
        return self._recipes[1]

    def _for_itself(self, recipe: Recipe, crafter: Crafter) -> CraftPlan | None:
        """A piece to wear or the shots it uses, worth the gathering."""
        item_id = recipe.product_id
        if 1.0 - recipe.success_rate / 100.0 > FAILS_MOST * self.risk or self.makes(item_id):
            return None
        if item_id in GRADED_SHOTS:
            lacks = self.shots().get(item_id, 0) - self.have(item_id)
            runs, liked, use = min(lacks // recipe.product_count, SHOT_RUNS), SHOTS_LIKED, "shots"
        else:
            runs, liked, use = 1, self.better(item_id), "wear"
            if self.have(item_id):
                return None
        if runs <= 0 or liked <= 0.0:
            return None
        plan = self._weigh(recipe, crafter, runs, use)
        if plan is None or plan.cost > plan.worth * (1.0 - SAVES):
            return None
        missing = sum(self._price(i) * n for i, n in plan.bill.lacks.items()) + plan.fees
        hours = max(missing - self._purse(), 0.0) / (HOUR_PER_LEVEL * max(int(self.session.char.level or 1), 1))
        if hours > HOURS:
            return None
        plan.score = liked * (BEGUN + (1.0 - BEGUN) * plan.there) * (1.0 - 0.5 * hours / HOURS)
        return plan

    def _for_sale(self, recipe: Recipe, crafter: Crafter) -> CraftPlan | None:
        """A thing it has the goods for and that would sell for more than they and the work cost."""
        if recipe.success_rate < 100 or self.makes(recipe.product_id):
            return None
        if any(self.have(i) < n for i, n in recipe.ingredients):
            return None
        plan, prices = self._weigh(recipe, crafter, 1, "sale"), self.sources.prices
        if plan is None:
            return None
        least, chance = prices.npc_buys(recipe.product_id), self.demand.chance(recipe.product_id, SELLS)
        brings = (least + chance * max(prices.value(recipe.product_id) - least, 0.0)) * recipe.product_count
        plan.worth = brings
        return plan if brings >= plan.cost * SALE_MARGIN else None

    def _weigh(self, recipe: Recipe, crafter: Crafter, runs: int, use: str) -> CraftPlan | None:
        known = self._known_recipes()
        parts = {known[i].product_id: known[i] for i in crafter.fees if i in known}

        def maker(item_id: int) -> Recipe | None:
            """The recipe the same crafter makes a part by, when that is no dearer than the part."""
            part = parts.get(item_id)
            if part is None or part.success_rate < 100 and self.risk <= 0.5:
                return None
            made = crafter.fees[part.id] + sum(self._price(i) * n for i, n in part.ingredients)
            return part if made / (part.product_count * part.success_rate / 100.0) <= self._price(item_id) else None

        bill = Bill.of(recipe, runs, maker, self.have)
        if crafter.max_mp and any(step.recipe.mp > crafter.max_mp for step in bill.steps):
            return None
        plan = CraftPlan(crafter, bill, use, 0.0, self.sources.worth(recipe.product_id) * recipe.product_count * runs, 0.0, 0.0)
        got = sum(self._price(i) * n for i, n in bill.taken.items())
        goods = got + sum(self._price(i) * n for i, n in bill.lacks.items())
        plan.cost = (goods + plan.fees) / (recipe.success_rate / 100.0)
        plan.there = got / goods if goods > 0 else 1.0
        return plan if math.isfinite(plan.cost) and plan.worth > 0 else None

    def _price(self, item_id: int) -> float:
        return self.sources.cost(item_id)

    # -- kept between runs -----------------------------------------------------------------------------------------------

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.path.with_suffix(".tmp")
        new.write_text(json.dumps({"chosen": self.chosen, "best": self.best, "best_at": self.best_at, "left": self.left}),
                       encoding="utf-8")
        new.replace(self.path)

    def _load(self) -> None:
        try:
            kept = json.loads(self.path.read_text(encoding="utf-8"))
            self.chosen, self.best, self.best_at = int(kept["chosen"]), float(kept["best"]), float(kept["best_at"])
            self.left = {int(i): float(at) for i, at in kept["left"].items()}
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            self.chosen, self.best, self.best_at, self.left = 0, 0.0, 0.0, {}

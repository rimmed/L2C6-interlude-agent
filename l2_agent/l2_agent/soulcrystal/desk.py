"""
Soul crystals as one character lives with them: the steps it offers to the character's choice, like the desk of enchanting, each
``("soul", what)`` with a score 0-1.

* ``crystal``: to the NPC of quest 350 for a crystal (or for the quest alone, when it got the crystal of a player)
* ``insert``: gemstones, a smith, the ability into the weapon
* ``trader``: Alexandria's crystal for crystals of gear
* ``fetch``: the crystals for sale out of the warehouse, when it is on a market
"""

from __future__ import annotations

import logging
import random
from collections.abc import Callable

from ..persona import clamp
from .bag import CrystalBag
from .choice import SaChoice, SaPlan
from .growth import CrystalGrowth
from .price import CrystalPrice
from .rules import SoulRules
from .smith import SaSmith
from .wish import CrystalWish

log = logging.getLogger(__name__)

#: everybody puts a crystal it has into its weapon as soon as it can pay for it
INSERT_LIKED, TRADER_LIKED, FETCH_LIKED = 0.75, 0.6, 0.5
TRADER_LINK = r"multisell 300984002$"
#: a vain player tells the others
BOASTS = ("тепер у мене {name} з {sa}!", "{name} {sa}, нарешті", "вставив {sa} в {name} ))")


class SoulDesk:
    """What one character does about soul crystals."""

    def __init__(self, session, persona, rules: Callable[[], SoulRules | None], bag: CrystalBag, choice: SaChoice, growth: CrystalGrowth,
                 price: CrystalPrice, smith: SaSmith, say: Callable[[str], None] | None = None, rng: random.Random | None = None):
        self.session = session
        self.persona = persona
        self.rules = rules
        self.bag = bag
        self.choice = choice
        self.growth = growth
        self.price = price
        self.smith = smith
        self.wish = CrystalWish(bag, choice, growth, price)
        self.say = say
        self.rng = rng or random.Random()

    def reckons(self, before: Callable[[int], float]) -> Callable[[int], float]:
        """For the price book: crystals, which no merchant has, and weapons with an ability; ``before`` knows the other things."""
        def reckon(item_id: int) -> float:
            if worth := self.price.worth(item_id):
                return worth
            row = self.session.knowledge.item(item_id)
            if row is not None and row["type"] == "Weapon" and row.get("crystal_type") in ("C", "B", "A", "S") \
                    and (has := self.choice.given(item_id)) is not None and not has.idle:
                return max(self.price.weapon(has), before(item_id))
            return before(item_id)
        return reckon

    # -- the steps --------------------------------------------------------------------------------------------------------

    def _pays_trader(self, plan: SaPlan | None) -> bool:
        """It has the crystals of gear Alexandria asks for the one it wants, and nothing cheaper."""
        if plan is None or self.wish._has_own():
            return False
        needs = self.rules().offers.get(plan.ability.crystal)
        return bool(needs) and all(self.session.item_count(i) >= n for i, n in needs.items()) \
            and self.price.exchange(plan.ability.crystal) <= plan.worth - plan.fee

    def options(self, in_town: bool, on_market: bool = False) -> list[tuple[tuple, float]]:
        if not in_town or self.rules() is None:
            return []
        plan, out = self.choice.plan(), []
        if plan is not None and plan.now and self.smith.can_pay(plan) and plan.ability.crystal in {**self.bag.carried(), **self.bag.stored()}:
            out.append((("soul", "insert"), clamp(INSERT_LIKED + 0.2 * max(self.persona.progress, self.persona.pvp))))
        if self._pays_trader(plan):
            out.append((("soul", "trader"), TRADER_LIKED))
        if due := self.growth.due():
            out.append((("soul", "crystal"), clamp(due)))
        if on_market and self.bag.to_fetch():
            out.append((("soul", "fetch"), FETCH_LIKED + 0.2 * self.persona.economy))
        return out

    def run(self, what: str) -> bool:
        if what == "insert":
            return self.insert()
        if what == "trader":
            return self.trade()
        if what == "fetch":
            return self.bag.fetch()
        return self.growth.take() if what == "crystal" else False

    def insert(self) -> bool:
        plan = self.choice.plan()
        if plan is None:
            return False
        if not self.session.item_count(plan.ability.crystal) and not self.bag.fetch({plan.ability.crystal}):
            return False
        done = self.smith.insert(plan)
        self.choice.forget()
        if done and self.say is not None and self.rng.random() < self.persona.status * (0.4 + 0.6 * self.persona.extraversion):
            self.say(self.rng.choice(BOASTS).format(name=plan.row["name"], sa=plan.ability.name))
        return done

    def trade(self) -> bool:
        plan, rules = self.choice.plan(), self.rules()
        return plan is not None and self.smith.equipment.trader.exchange(rules.trader, plan.ability.crystal, TRADER_LINK)

    def before_hunt(self) -> None:
        """In town before it leaves: one crystal in the bag at the most, the others into the warehouse."""
        carried = self.bag.carried()
        if sum(carried.values()) > 1:
            self.bag.stow(self.bag.rest_beside(self.growth.best_of(carried)))

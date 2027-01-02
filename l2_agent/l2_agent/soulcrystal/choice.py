"""
Which ability a player wants for its weapon, and with that which colour and stage of crystal: every weapon takes three of the
colours or so, each for another ability, so players with other weapons, and others with the same one, look for other crystals.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from ..gear import GRADE_LEVEL, GearRater, grade_of, is_shadow
from .price import CrystalPrice
from .rules import Ability, SoulRules, ability
from .worth import SaWorth

#: the grades a smith puts an ability in
GRADES_TAKEN = ("C", "B", "A", "S")
#: a merchant's tax on the gemstones, the castle's on the smith
TAX = 1.2
#: an ability whose crystal is under way is given up for another one only when that is this much better
KEEPS_TO = 1.25
#: a crystal for a weapon so many levels away is thought of already
AHEAD = 4
#: what weapon it would buy is asked again after so long: the plan is asked for many times a second
WISHED_S = 30.0


@dataclass(frozen=True)
class SaPlan:
    """The ability a player is after. ``fee``: the gemstones and the smith, ``crystal_price`` beside them."""

    ability: Ability
    row: dict
    worth: float
    fee: int
    crystal_price: float
    #: the weapon is in its hand, not a later one
    now: bool = True

    @property
    def net(self) -> float:
        return self.worth - self.fee - self.crystal_price


class SaChoice:
    """``wished``: item ids of weapons it would like to buy, the best first."""

    def __init__(self, session, rater: GearRater, worth: SaWorth, price: CrystalPrice, rules: Callable[[], SoulRules | None],
                 wished: Callable[[], list[int]] = list, clock: Callable[[], float] = time.monotonic):
        self.session = session
        self.rater = rater
        self.worth = worth
        self.price = price
        self.rules = rules
        self.wished = wished
        self.clock = clock
        self._wishes: tuple[float, tuple[int, ...]] = (float("-inf"), ())
        self._found: tuple[tuple, SaPlan | None] | None = None
        #: the product it decided on
        self.aim = 0

    def abilities(self, weapon_id: int) -> tuple[Ability, ...]:
        """Those a smith can give the weapon; none when it has one."""
        return tuple(a for a in self.session.knowledge.soul_variants(int(weapon_id), ability) if a.weapon == int(weapon_id))

    def given(self, item_id: int) -> Ability | None:
        """The ability a weapon has already."""
        return next((a for a in self.session.knowledge.soul_variants(int(item_id), ability) if a.product == int(item_id)), None)

    def weapon(self) -> dict | None:
        """The entry of the weapon in its hand, when that is one of its own for long."""
        k = self.session.knowledge
        return next((i for i in self.session.char.items if i.get("equipped") and not is_shadow(i) and (row := k.item(i["item_id"])) is not None
                     and row["type"] == "Weapon" and grade_of(row) in GRADES_TAKEN and self.rater.suits(row)), None)

    def fee(self, a: Ability) -> int:
        """The gemstones and the smith in adena."""
        return int(a.gems * self.session.knowledge.item_price(a.gem) * TAX + a.adena * TAX)

    def strengthens(self, row) -> float:
        """The factor of an ability on the strength of the weapon that has it (:attr:`~l2_agent.gear.GearRater.ability`)."""
        if grade_of(row) not in GRADES_TAKEN:
            return 1.0
        has = self.given(int(row["item_id"]))
        return max(1.0 + self.worth.gain(has, row), 0.5) if has is not None and not has.idle else 1.0

    def plan(self) -> SaPlan | None:
        """The ability it is after: for the weapon in its hand, or for the one it will have; ``None``: none pays."""
        s, rules = self.session, self.rules()
        if rules is None or s.char.level < GRADE_LEVEL["C"] - AHEAD:
            return None
        if self.clock() - self._wishes[0] >= WISHED_S:
            self._wishes = self.clock(), tuple(self.wished()[:1])
        held, wished = self.weapon(), self._wishes[1]
        crystals = tuple(sorted(rules.carried(s.char.items)))
        key = held and held["item_id"], wished, crystals, s.char.level, self.worth.war()
        if self._found is None or self._found[0] != key:
            found = self._best(held["item_id"], True) if held is not None else None
            if found is None and (held is None or not self._has_one(held["item_id"])):
                found = next((p for w in wished if (p := self._best(w, False)) is not None), None)
            self._found = key, found
            self.aim = found.ability.product if found is not None else 0
        return self._found[1]

    def forget(self) -> None:
        """Prices or the bag have changed: look again."""
        self._found = None

    def _has_one(self, item_id: int) -> bool:
        return self.given(item_id) is not None

    def _best(self, weapon_id: int, now: bool) -> SaPlan | None:
        row, rules = self.session.knowledge.item(weapon_id), self.rules()
        found: list[tuple[float, SaPlan]] = []
        for a in self.abilities(weapon_id):
            worth = self.worth.worth(a, row) if not a.idle and not a.mammon else 0.0
            if worth <= 0.0:
                continue
            plan = SaPlan(a, row, worth, self.fee(a), self._crystal(a, rules), now)
            if plan.net > 0:
                found.append((plan.net * (KEEPS_TO if a.product == self.aim else 1.0), plan))
        return max(found, key=lambda f: f[0])[1] if found else None

    def _crystal(self, a: Ability, rules: SoulRules) -> float:
        """What the crystal still costs it: one it has is paid for, one under way partly."""
        stage, color = rules.crystals[a.crystal].stage, rules.crystals[a.crystal].color
        has = max((rules.crystals[i].stage for i in rules.carried(self.session.char.items) if rules.crystals[i].color == color
                   and rules.crystals[i].stage <= stage), default=0)
        return max(self.price.known(a.crystal) - self.price.worth(rules.id_of(color, has)), 0.0)

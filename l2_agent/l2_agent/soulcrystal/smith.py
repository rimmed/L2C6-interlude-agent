"""
Putting the crystal into the weapon: the gemstones of a merchant, then a smith of a town. The enchantment stays. His list shows no
weapon that is worn, so it comes off in front of him.
"""

from __future__ import annotations

import logging

from ..gear import plus_of
from .choice import SaPlan
from .rules import SoulRules

log = logging.getLogger(__name__)

#: the smith's page about it, and the list
LINK = r"weapon_sa_01|exc_multisell 0*1005$"
#: what it keeps for potions and the way
LEFT_OVER = 20_000


class SaSmith:
    """``equipment``: the character's (:class:`~l2_agent.equipment.Equipment`)."""

    def __init__(self, equipment, traveller, rules):
        self.equipment = equipment
        self.traveller = traveller
        self.rules = rules

    def _lacks(self, plan: SaPlan) -> int:
        """The gemstones it has to buy yet."""
        return max(plan.ability.gems - self.equipment.session.item_count(plan.ability.gem), 0)

    def can_pay(self, plan: SaPlan) -> bool:
        s, a = self.equipment.session, plan.ability
        gems = self._lacks(plan) * s.knowledge.item_price(a.gem) * 1.2
        return s.adena >= gems + a.adena * 1.2 + LEFT_OVER

    def ready(self, plan: SaPlan | None) -> bool:
        """The crystal is in the bag, the weapon in the hand, the adena in the purse."""
        s = self.equipment.session
        return plan is not None and plan.now and not plan.ability.mammon and bool(s.item_count(plan.ability.crystal)) and self.can_pay(plan)

    def smith(self) -> int | None:
        rules: SoulRules | None = self.rules()
        return self.traveller.nearest_anywhere(sorted(rules.smiths)) if rules is not None else None

    def insert(self, plan: SaPlan) -> bool:
        """Whether the weapon has the ability now."""
        e, a = self.equipment, plan.ability
        s = e.session
        if not self.ready(plan):
            return False
        if (lacks := self._lacks(plan)) and (e.stock({a.gem: lacks}) is None or self._lacks(plan)):
            log.info("No ability for the weapon: %d of %s missing", self._lacks(plan), s.knowledge.item_name(a.gem))
            return False
        # one of two equal weapons: the smith takes the first he finds, the plain one would get it
        mine = [i for i in s.char.items if i["item_id"] == a.weapon]
        plus = max((plus_of(i) for i in mine if i.get("equipped")), default=0)
        if any(plus_of(i) != plus for i in mine):
            log.info("No ability for the weapon: two of them in the bag with another plus")
            return False
        npc = self.smith()
        if npc is None or self.traveller.visit(npc) is None:  # there first: it does not walk through the town unarmed
            return False
        try:
            for item in [i for i in mine if i.get("equipped")]:
                if not e._take_off(item):
                    return False
            done = e.trader.exchange(npc, a.product, LINK)
            if done:
                log.info("%s has %s now (+%d kept)", s.knowledge.item_name(a.weapon), a.name, plus)
            return done
        finally:  # whatever happened, it does not go on without its weapon
            e.wear_best()

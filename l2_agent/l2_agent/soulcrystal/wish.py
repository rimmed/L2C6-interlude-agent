"""What a character makes of soul crystals on the market: which it keeps, sells, would buy, and which it would swap for another."""

from __future__ import annotations

from .bag import CrystalBag
from .choice import SaChoice
from .growth import CrystalGrowth
from .price import CrystalPrice

#: a buyer wants something of the bargain for himself, and pays so far over the value he knows
BARGAIN, OVER_VALUE = 0.85, 1.25
#: at most this share of the adena goes to a crystal, and this must be left for the smith
SPENDS = 0.7
#: in a swap the two crystals may differ by so many stages, the rest is paid in adena
SWAP_STAGES = 2


class CrystalWish:
    """The market's part (``keeps``, ``wants``, ``hopes`` as :class:`~l2_agent.enchant.wish.ScrollWish`), and the swaps."""

    def __init__(self, bag: CrystalBag, choice: SaChoice, growth: CrystalGrowth, price: CrystalPrice):
        self.bag = bag
        self.choice = choice
        self.growth = growth
        self.price = price

    def own(self) -> int:
        """The crystal the ability it is after takes, 0: none."""
        plan = self.choice.plan()
        return plan.ability.crystal if plan is not None else 0

    def keeps(self) -> dict[int, int]:
        """Every crystal of the bag -> how many of it are not for sale."""
        if not self.bag.carried():
            return {}
        own = self.own()
        return {i: 1 if i == own else 0 if self.growth.for_sale(i) else n for i, n in self.bag.carried().items()}

    def heard(self, item_id: int) -> bool:
        """Somebody buys ``item_id``; whether it is a soul crystal."""
        rules = self.choice.rules()
        if rules is None or item_id not in rules.crystals:
            return False
        self.growth.asked_for(int(item_id))
        return True

    def _has_own(self) -> bool:
        return self.own() in {**self.bag.carried(), **self.bag.stored()}

    def wants(self) -> dict[int, tuple[int, int]]:
        """The crystal for its weapon -> (1, the most it pays): bought sooner than grown, if it has the adena."""
        plan, s = self.choice.plan(), self.choice.session
        if plan is None or not plan.now or self._has_own():
            return {}
        value = self.price.known(plan.ability.crystal)
        most = int(min((plan.worth - plan.fee) * BARGAIN, value * OVER_VALUE, max(s.adena - plan.fee, 0) * SPENDS))
        return {plan.ability.crystal: (1, most)} if most > 0.5 * value else {}

    def hopes(self) -> dict[int, int]:
        """No monster drops one."""
        return {}

    def swaps(self) -> list[dict]:
        """
        What it would swap: a finished crystal of another colour for the one its weapon takes. ``adena``: what the other has to
        add, under 0 what it adds itself.
        """
        plan = self.choice.plan()
        if plan is None or self._has_own():
            return []
        rules, own, out = self.choice.rules(), plan.ability.crystal, []
        wanted = rules.crystals[own]
        for i in self.bag.carried():
            c = rules.crystals[i]
            if i == self.growth.growing() or c.color == wanted.color or abs(c.stage - wanted.stage) > SWAP_STAGES:
                continue
            adena = int(round(self.price.known(i) - self.price.known(own), -3))
            if -adena <= max(self.choice.session.adena - plan.fee, 0) * SPENDS:
                out.append({"give": i, "take": own, "adena": adena, "value": round(self.price.known(own))})
        return out

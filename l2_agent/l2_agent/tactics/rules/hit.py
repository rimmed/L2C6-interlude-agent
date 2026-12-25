"""One after the other, or all together."""

from ..tactic import Hit, Step
from . import Ban, Offer, Weigh, rule


@rule(Step.HIT, "по черзі")
def one_by_one(s, draft):
    return Offer(Hit("one"))


@rule(Step.HIT, "усіх разом")
def together(s, draft):
    if draft.amount.count >= 2 and s.party.hits_at_once >= 2:
        return Offer(Hit("all"))


@rule(Step.HIT, "по площі не там, де решта")
def not_beside_the_rest(s, draft):
    if draft.amount.count < s.pack.count and draft.place.seen >= 0.5:
        return Ban(lambda h: h.how == "all")


@rule(Step.HIT, "удар дістає всю групу")
def reaches_them_all(s, draft):
    # that is what such a party gathers them for
    if 3 <= draft.amount.count <= s.party.hits_at_once:
        return Weigh(lambda h: h.how == "all", 0.1)

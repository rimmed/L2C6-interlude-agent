"""How many monsters at once."""

from ..tactic import Amount, Step
from . import Ban, Offer, rule

#: so many together are a group: worth to be gathered
GROUP = 3


@rule(Step.AMOUNT, "по одному")
def one(s, draft):
    return Offer(Amount(1))


@rule(Step.AMOUNT, "скількох витримаємо")
def as_many_as_we_bear(s, draft):
    return [Offer(Amount(n)) for n in range(2, s.pack.count + 1) if s.party.survives(s.pack.take(n))]


@rule(Step.AMOUNT, "спершу агресивних")
def wild_first(s, draft):
    if 1 < s.pack.wild < s.pack.count and s.party.survives(s.pack.take(s.pack.wild)):
        return Offer(Amount(s.pack.wild), 0.05)


@rule(Step.AMOUNT, "взяти всіх")
def whole_pack(s, draft):
    if s.pack.count >= GROUP and s.party.hits_at_once >= s.pack.count and s.party.survives(s.pack.take(s.pack.count)):
        return Offer(Amount(s.pack.count), 0.05)


@rule(Step.AMOUNT, "групу без удару по площі не беремо")
def no_crowd(s, draft):
    if s.party.hits_at_once < GROUP:
        return Ban(lambda a: a.count > GROUP)

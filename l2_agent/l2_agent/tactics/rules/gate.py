"""Whether to begin at all. The one answer here is ``True``; a ban is a refusal."""

from ..tactic import Step
from . import Ban, Offer, rule

#: with shots for less than this nothing new is begun
SUPPLIES_S = 120.0
#: the server curses who is this many levels above a boss
BOSS_BELOW = 8

always = lambda _: True


@rule(Step.GATE, "починаємо")
def begin(s, draft):
    return Offer(True)


@rule(Step.GATE, "місце чуже")
def taken(s, draft):
    if s.taken:
        return Ban(always)


@rule(Step.GATE, "немає запасів")
def supplies(s, draft):
    if s.supplies_s < SUPPLIES_S:
        return Ban(always)


@rule(Step.GATE, "бос надто низький")
def low_boss(s, draft):
    if s.pack.boss and any(f.member.level > s.pack.level + BOSS_BELOW for f in s.party.fighters):
        return Ban(always)


@rule(Step.GATE, "нікому бити")
def nobody_hits(s, draft):
    if s.party.single(s.pack.take(1)[0]) < 1.0:
        return Ban(always)

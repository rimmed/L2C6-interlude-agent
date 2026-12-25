"""What becomes of those we do not hit yet."""

from ..tactic import Control, Step
from . import Ban, Offer, Weigh, rule


@rule(Step.CONTROL, "нічого")
def nothing(s, draft):
    return Offer(Control("none"))


@rule(Step.CONTROL, "решту тримає передній")
def hold(s, draft):
    front = s.party.front
    if draft.amount.count >= 2 and (a := front.has("taunt")) is not None:
        return Offer(Control("hold", front.object_id, a.skill), 0.05)


@rule(Step.CONTROL, "зайвих приспати")
def sleep(s, draft):
    if draft.amount.count >= 2 and (found := s.party.who("sleep")) is not None:
        return Offer(Control("sleep", found[0].object_id, found[1].skill))


@rule(Step.CONTROL, "зайвих прикувати")
def root(s, draft):
    if draft.amount.count >= 2 and (found := s.party.who("root")) is not None and found[1].reach >= 400:
        return Offer(Control("root", found[0].object_id, found[1].skill))


@rule(Step.CONTROL, "оглушити групу")
def stun(s, draft):
    if draft.amount.count >= 3 and (found := s.party.who("stun", True)) is not None:
        return Offer(Control("stun", found[0].object_id, found[1].skill))


@rule(Step.CONTROL, "відходити й стріляти")
def kite(s, draft):
    # only where there is room to run, and when nobody stands between
    if draft.amount.count == 1 and not s.party.front.sturdy and not s.party.front.is_pet and s.party.shooters \
            and draft.place.kind == "apart":
        return Offer(Control("kite", s.party.shooters[0].object_id), 0.05)


@rule(Step.CONTROL, "приспаних не будимо")
def do_not_wake(s, draft):
    if draft.hit.how == "all":
        return Ban(lambda c: c.how in ("sleep", "root"))


@rule(Step.CONTROL, "хілер спершу лікує")
def healers_heal(s, draft):
    healers = {f.object_id for f in s.party.fighters if f.healer}
    if len(healers) == 1:
        return Weigh(lambda c: c.by in healers, -0.05)

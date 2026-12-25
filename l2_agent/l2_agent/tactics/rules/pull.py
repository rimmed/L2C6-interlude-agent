"""Who brings the monsters, and how."""

from ..tactic import Pull, Step
from . import Ban, Offer, Weigh, rule


@rule(Step.PULL, "підійти й ударити")
def strike(s, draft):
    return Offer(Pull("strike", s.party.front.object_id))


@rule(Step.PULL, "показатися й відійти")
def show(s, draft):
    front = s.party.front
    if front.sturdy and not front.is_pet and draft.place.way and s.pack.wild:
        return Offer(Pull("show", front.object_id), 0.05)


@rule(Step.PULL, "зібрати вмінням на групу")
def gather(s, draft):
    if draft.amount.count < 3:
        return None
    return [Offer(Pull("gather", f.object_id, a.skill), 0.1) for f in s.party.fighters
            if f is s.party.front and (a := f.has("taunt", True)) is not None]


@rule(Step.PULL, "оббігти й зібрати")
def run_round(s, draft):
    front = s.party.front
    if draft.amount.count >= 3 and front.sturdy and not front.is_pet:
        return Offer(Pull("gather", front.object_id))


@rule(Step.PULL, "приводить пет")
def servitor(s, draft):
    if s.party.front.is_pet:
        return Offer(Pull("servitor", s.party.front.object_id), 0.1)


@rule(Step.PULL, "здалеку")
def from_afar(s, draft):
    if draft.amount.count == 1:
        return [Offer(Pull("shoot", f.object_id)) for f in s.party.shooters]


@rule(Step.PULL, "є кому стати попереду")
def let_the_front_do_it(s, draft):
    if s.party.front.sturdy:
        return Weigh(lambda p: p.by != s.party.front.object_id, -0.05)


@rule(Step.PULL, "слабкий не ходить по мобів")
def the_weak_stay(s, draft):
    if not s.party.front.sturdy:
        return Ban(lambda p: p.how in ("strike", "show", "gather") and s.party.shooters)

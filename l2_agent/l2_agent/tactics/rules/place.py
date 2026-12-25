"""Where to fight."""

from ..tactic import Step
from . import Ban, Offer, Weigh, rule


@rule(Step.PLACE, "де вони стоять")
def where_they_are(s, draft):
    return [Offer(p) for p in s.place.places() if p.kind == "inside"]


@rule(Step.PLACE, "подалі від решти")
def away_from_the_rest(s, draft):
    if draft.amount.count < s.pack.count or not s.place.walls:
        return [Offer(p, 0.05) for p in s.place.places() if p.kind in ("corridor", "apart")]


@rule(Step.PLACE, "спиною до стіни")
def back_to_the_wall(s, draft):
    if draft.amount.count >= 3:
        return [Offer(p, 0.1) for p in s.place.places() if p.wall]


@rule(Step.PLACE, "не на очах в агресивних")
def out_of_sight(s, draft):
    wild, _ = s.pack.left(draft.amount.count, draft.amount.wild)
    hidden = any(p.seen < 0.5 for p in s.place.places())
    if s.entered and s.party.survives(s.pack.take(max(s.pack.wild, draft.amount.count))):
        return None
    if wild and hidden:
        return Ban(lambda p: p.seen >= 0.5)


@rule(Step.PLACE, "до тих, хто не нападає, заходимо")
def go_in(s, draft):
    if not s.pack.wild:
        return Weigh(lambda p: p.kind == "inside", 0.1)


@rule(Step.PLACE, "ми вже всередині")
def we_are_in(s, draft):
    if s.entered:
        return Weigh(lambda p: p.kind == "inside", 0.3)

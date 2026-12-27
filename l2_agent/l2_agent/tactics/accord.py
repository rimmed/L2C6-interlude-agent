"""
How the party agrees: the one who leads says the plan in a short line of the party chat, only when it is another one, and
the others keep to what they hear and see. There is no other channel: a player who leads is understood the same way, and
without a word everybody plays as before.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..knowledge import Point
from .tactic import Tactic

#: a plan somebody told holds so long without a new word
HOLDS_S = 1200.0

OUTSIDE = re.compile(r"\b(у|в|біля|на) (коридорі|проході|вході|входу|виході)\b")
INSIDE = re.compile(r"\b(заходимо|зайдемо|всередині|б'ємо в кімнаті)\b")
#: lines about something else that name the corridor, too
OTHER = re.compile(r"\?|\bне\b|відпоч|реген|сід(аємо|аю|ай)|чека")
SAYS = {1: "по одному", 2: "по двоє", 3: "по троє", 4: "по четверо"}


@dataclass(frozen=True)
class Plan:
    """What was agreed: where, and how many at once (0: not said)."""

    outside: bool
    count: int = 0
    spot: Point | None = None
    at: float = 0.0


def told(tactic: Tactic) -> str:
    """The plan as the one who leads says it."""
    if tactic.place.kind != "corridor":
        return "агресивних уже нема, заходимо"
    n = tactic.amount.count
    return f"агресивних приводжу {SAYS.get(n, f'по {n}')}, б'ємо в коридорі"


#: the same plans once more: everybody knows what they mean
AGAIN = {True: "знову б'ємо в коридорі", False: "заходимо"}


def heard(text: str) -> tuple[bool, int] | None:
    """(outside, how many) of a line, ``None``: it is about something else."""
    text = text.lower().replace("’", "'")
    if OTHER.search(text):
        return None
    if OUTSIDE.search(text):
        return True, next((n for n, words in SAYS.items() if words in text), 0)
    return (False, 0) if INSIDE.search(text) else None


class PartyAccord:
    """What this character knows of the plan."""

    def __init__(self, session):
        self.session = session
        self.plan: Plan | None = None
        self._heard_at = 0.0

    def listen(self, now: float, where, outside=lambda spot: spot) -> None:
        """
        The lines of the party since the last time. ``where``: object id -> the place of a member; ``outside``: a place ->
        where one waits outside when a plan was told there.
        """
        for line in list(getattr(self.session, "chat", ())):
            if line["time"] <= self._heard_at:
                continue
            self._heard_at = line["time"]
            if line["own"] or line["channel"] != "party" or now - line["time"] > 60.0:
                continue
            said = heard(str(line["text"]))
            if said is None:
                continue
            # where it stood when it said so: by the time we read it, it may be on its way into the room
            now_at, said_at = where(line.get("object_id")), line.get("at")
            at = (*said_at, now_at[2] if now_at is not None else self.session.position[2]) if said_at else now_at
            spot = Point(*map(int, at)) if at is not None else None
            if said[0] and spot is not None:
                spot = outside(spot)
            # outside without a place to be at is no plan
            self.plan = Plan(said[0], said[1], spot, now) if spot is not None or not said[0] else None
        if self.plan is not None and now - self.plan.at > HOLDS_S:
            self.plan = None

    def agree(self, tactic: Tactic, now: float) -> str:
        """The leader's side: the plan is this; what to say, ``""`` when the party knows it."""
        old = self.plan
        outside = tactic.place.kind == "corridor"
        self.plan = Plan(outside, tactic.amount.count if outside else 0, tactic.place.point if outside else None, now)
        if old is None and not outside:
            return ""  # as ever
        # how many come is seen by everybody: no word for that alone
        same = old is not None and old.outside == self.plan.outside and (
            not outside or old.spot is not None and old.spot.distance(self.plan.spot.x, self.plan.spot.y) < 300)
        return "" if same else told(tactic)

    def outside(self) -> bool:
        """Whether the party was told to wait outside."""
        return self.plan is not None and self.plan.outside

    def forget(self) -> None:
        self.plan = None

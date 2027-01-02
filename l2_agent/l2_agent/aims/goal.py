"""A goal: what an aim means for the next days, with a number that says when it is reached."""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass

from . import aim as a
from .view import PlayerView, usual_adena


@dataclass(frozen=True)
class GoalKind:
    """A kind of goal: the event it counts, how much of it, and the hours of play a patient player gives it."""

    name: str
    aim: str
    title: str
    event: str
    #: from the player as it is -> how much; ``None``: not for this player now
    much: Callable[[PlayerView], float | None]
    hours: float


def _levels(v: PlayerView) -> float:
    return 3.0 if v.level < 40 else 2.0 if v.level < 60 else 1.0


GOALS: tuple[GoalKind, ...] = (
    GoalKind("evening", a.FUN, "пограти вечір без поспіху", "calm_hour", lambda v: 4.0, 10.0),
    GoalKind("variety", a.FUN, "щоразу робити щось інше", "change", lambda v: 10.0, 10.0),
    GoalKind("steady_party", a.TOGETHER, "знайти постійну паті", "met_again", lambda v: 6.0, 14.0),
    GoalKind("party_hours", a.TOGETHER, "більше грати в паті", "party_hour", lambda v: 8.0, 14.0),
    GoalKind("friends", a.PEOPLE, "завести друзів", "friend", lambda v: 3.0, 14.0),
    GoalKind("clan", a.PEOPLE, "вступити в клан", "clan_joined", lambda v: None if v.clan or v.level < 10 else 1.0, 14.0),
    GoalKind("speak_first", a.TALKING, "самому починати розмови", "spoke_first", lambda v: 12.0, 12.0),
    GoalKind("ask_party", a.TALKING, "самому запросити до паті", "party_asked", lambda v: 5.0, 12.0),
    GoalKind("earn", a.TRADE, "заробити на торгівлі", "trade_adena", lambda v: 0.7 * usual_adena(v.level), 16.0),
    GoalKind("bargains", a.TRADE, "купувати дешевше й перепродавати", "resold",
             lambda v: 5.0 if v.wealth > 0.5 else None, 16.0),
    GoalKind("orders", a.CRAFT, "продати свою роботу", "work_sold", lambda v: 8.0 if v.crafter else None, 14.0),
    GoalKind("become_crafter", a.CRAFT, "стати крафтером", "became_crafter", lambda v: None if v.crafter else 1.0, 40.0),
    GoalKind("levels", a.GROWTH, "підняти рівень", "level_up", _levels, 16.0),
    GoalKind("gear", a.GROWTH, "краще спорядження", "gear", lambda v: 2.0, 16.0),
    GoalKind("pet", a.FUN, "завести улюбленця", "pet_got", lambda v: 1.0 if v.pets else None, 14.0),
    GoalKind("quests", a.WORLD, "пройти нові квести", "quest_done", lambda v: 5.0, 12.0),
    GoalKind("places", a.WORLD, "побувати в нових місцях", "new_place", lambda v: 5.0, 12.0),
    GoalKind("lead", a.RENOWN, "водити паті", "led_hour", lambda v: 6.0, 14.0),
    GoalKind("raid", a.RENOWN, "вбити рейд-боса", "raid_killed", lambda v: 2.0 if v.raids else None, 20.0),
    GoalKind("own_clan", a.RENOWN, "заснувати клан", "clan_founded",
             lambda v: None if v.clan or v.level < 20 else 1.0, 25.0),
    GoalKind("grow_clan", a.RENOWN, "зібрати людей у клан", "clan_grew", lambda v: 5.0 if v.leader else None, 25.0),
)
KINDS = {g.name: g for g in GOALS}


@dataclass
class Goal:
    """One goal of a player; the hours are its hours of play."""

    kind: str
    much: float
    since: float
    until: float
    done: float = 0.0

    @property
    def aim(self) -> str:
        return KINDS[self.kind].aim

    @property
    def reached(self) -> bool:
        return self.done >= self.much

    @property
    def share(self) -> float:
        return min(self.done / self.much, 1.0) if self.much > 0 else 1.0

    def note(self, event: str, amount: float) -> None:
        if event == KINDS[self.kind].event:
            self.done += max(amount, 0.0)

    @classmethod
    def new(cls, aim: str, view: PlayerView, hours: float, patience: float, rng: random.Random,
            last: str = "") -> "Goal | None":
        """A goal for ``aim`` that this player could reach, rather not the ``last`` one again."""
        able = [(kind, much) for kind in GOALS if kind.aim == aim and (much := kind.much(view)) is not None]
        fresh = [k for k in able if k[0].name != last] or able
        if not fresh:
            return None
        kind, much = rng.choice(fresh)
        return cls(kind.name, much * rng.uniform(0.7, 1.4), hours, hours + kind.hours * (0.5 + patience))

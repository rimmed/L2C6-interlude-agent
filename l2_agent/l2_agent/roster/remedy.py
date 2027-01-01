"""
What a player can do about a need, and which of it pays. Each remedy costs hours at once and hours of every ten from then on,
and gives back a part of what the need takes, with a chance the player knows from its own tries. One more character is a
remedy like the others: dear at first, good for long. So a patient player with an empty market raises a crafter, and an
impatient one goes on looking in the stores. All hours are estimates.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from ..gear import GRADE_LEVEL
from ..persona import clamp
from ..profession import PROFESSIONS
from ..second_career import SECOND_PROFESSIONS
from .book import NeedBook
from .need import BUFFS, GEAR, HEALING, MANA, MATERIALS, NOVELTY, RECIPES, ROLE, SHOTS

#: hours ahead an impatient player looks, and a patient one that is careful with money: some days, and a good month of evenings.
#: With 60 for the patient nobody of 410 agents would have raised a character (2027-01-01): what they lacked cost them 1-3 hours
#: of ten, half of what was guessed before
HORIZON_H = (20.0, 180.0)
#: hours of play to level 20 and how they grow with the level (2026-12-29: the first hundred had 20.8 after 8 hours)
TO_20_H, STEEPER = 8.0, 2.5
#: raising a character is play as well: so much of it is time lost to the main one
TOIL = 0.6
#: with each character it has already the next one costs so much more: it takes its time from all the others
CROWD = 0.5
#: a need felt in fewer sessions than this is bad luck, no reason for a character
LASTING = 3
#: gear and shots are made for the level the main one has when the crafter is raised, this much over its own now
AHEAD = 4
#: nobody makes a character the evening it would pay: so likely in each session. Else a whole server raised crafters in the
#: same week, and the market was full before the first of them could sell
ACTS = 0.25
#: before it raises one it has tried what it can do about the need with the character it has (tries, which fade)
TRIED = 0.5
#: a new character must be worth so many hours more than it costs
WORTH_IT_H = 1.0
#: how likely an unsteady and a steady player raise a character to the end
RAISES = (0.5, 0.9)


@dataclass(frozen=True)
class Situation:
    """What the player has at hand now."""

    level: int = 1
    class_id: int = 0
    #: it knows a crafter that works for others
    knows_crafter: bool = False
    #: characters beside the main one
    others: int = 0
    #: ... and the kinds of those it still plays (:data:`MEMBERS`)
    kinds: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Remedy:
    """Something the player does with the character it has."""

    name: str
    #: need -> (the part of the loss it gives back, the chance as long as the player has not tried)
    helps: dict[str, tuple[float, float]]
    #: hours at once, and of every ten
    cost: float = 0.0
    care: float = 0.0
    #: step or wish -> how much likelier it makes it
    lifts: dict[str, float] = field(default_factory=dict)


REMEDIES = {r.name: r for r in (
    Remedy("buy", {GEAR: (0.8, 0.6), SHOTS: (0.9, 0.6), MATERIALS: (0.8, 0.5)}, 2.0, 0.2,
           {"shop_buy": 0.1, "browse_shops": 0.1, "market_trip": 0.06, "market_buy": 0.06}),
    Remedy("order", {GEAR: (0.8, 0.5), SHOTS: (0.8, 0.5), RECIPES: (0.4, 0.4)}, 2.0, 0.2,
           {"craft_order": 0.12, "browse_shops": 0.06}),
    Remedy("swap", {GEAR: (0.5, 0.3), MATERIALS: (0.4, 0.3)}, 0.5, 0.3, {"market_sell": 0.06, "browse_shops": 0.06}),
    Remedy("gather", {GEAR: (0.4, 0.3), MATERIALS: (0.6, 0.5)}, 1.0, 0.5, {"hunt": 0.06}),
    Remedy("careful", {HEALING: (0.4, 0.6)}, 0.0, 0.4),
    Remedy("party", {HEALING: (0.8, 0.6), BUFFS: (0.8, 0.5), ROLE: (0.3, 0.4)}, 0.0, 0.2, {"party": 0.15}),
    Remedy("ask", {BUFFS: (0.6, 0.4)}, 0.0, 0.2),
    Remedy("small_batches", {MANA: (0.3, 0.5)}, 0.0, 0.2, {"craft": -0.06, "hunt": 0.04}),
    Remedy("forget_recipe", {RECIPES: (0.3, 0.5)}),
    Remedy("something_else", {NOVELTY: (0.6, 0.5)}, 0.0, 0.3, {"travel": 0.08, "quest": 0.08, "party": 0.05, "hunt": -0.05}),
)}
#: hours of ten that company costs who cares for nobody
SHY = 3.0


@dataclass(frozen=True)
class MemberKind:
    """A character raised for a need."""

    name: str
    #: first classes; empty: whichever the player likes
    professions: tuple[int, ...]
    #: need -> the part of the loss it gives back once it is raised
    helps: dict[str, float]
    #: the level it is of use from, and the hours of every ten it then takes over what it earns by itself
    level: int = 20
    care: float = 1.0
    #: need -> the level it is of use for that one
    levels: dict[str, int] = field(default_factory=dict)
    #: it stands in a second window beside the main character
    window: bool = False
    #: what it is for hangs on the grade the main character wears (:data:`SMITH_LEVEL`)
    makes: frozenset[str] = frozenset()


HEALER_CLASSES, SMITH = (15, 29, 42), 56
#: the level Recharge is learned at; the helper in the window is raised to so many levels under the main character, and not over
#: the last level before its second class
RECHARGE_LEVEL, BEHIND, LAST_LEVEL = 30, 4, 39
#: the level a crafter learns the Create Item at that makes gear and shots of the grade (a few pieces of it at first)
SMITH_LEVEL = {"": 20, "D": 20, "C": 36, "B": 49, "A": 55, "S": 70}

MEMBERS = {m.name: m for m in (
    MemberKind("crafter", (SMITH,), {GEAR: 0.6, SHOTS: 0.9, RECIPES: 0.8}, care=0.5, makes=frozenset((GEAR, SHOTS))),
    MemberKind("gatherer", (54,), {MATERIALS: 0.7, GEAR: 0.2}, care=0.5),
    MemberKind("healer", HEALER_CLASSES, {HEALING: 0.75, BUFFS: 0.8, MANA: 0.8, ROLE: 0.6}, care=0.3,
               levels={MANA: RECHARGE_LEVEL}, window=True),
    MemberKind("tank", (4, 19, 32), {ROLE: 0.5}, care=1.0),
    MemberKind("fresh", (), {NOVELTY: 0.9}, care=0.0),
)}


def hours_to(level: int) -> float:
    """Hours of play to raise a character to ``level``."""
    return TO_20_H * (level / 20.0) ** STEEPER


@dataclass(frozen=True)
class Wanted:
    """The character that pays: ``needs`` are what it is for, ``gain`` the hours it is worth more than it costs."""

    kind: MemberKind
    needs: tuple[str, ...]
    level: int
    gain: float


class RemedyChoice:
    """How one persona weighs the remedies."""

    def __init__(self, persona, book: NeedBook):
        self.persona = persona
        self.book = book

    @property
    def horizon(self) -> float:
        """How many hours of play ahead it thinks."""
        careful = 0.6 * float(self.persona.conscientiousness) + 0.4 * float(self.persona.economy)
        return HORIZON_H[0] + (HORIZON_H[1] - HORIZON_H[0]) * clamp((careful - 0.2) / 0.6)

    # -- with the character it has ---------------------------------------------------------------------------------------

    def open_to(self, remedy: Remedy, now: Situation) -> bool:
        if remedy.name == "order":
            return now.knows_crafter
        return remedy.name != "party" or now.level >= 15

    def worth(self, remedy: Remedy, kind: str, loss: float) -> float:
        """Hours the remedy brings over the horizon."""
        share, prior = remedy.helps[kind]
        care = remedy.care
        if remedy.name == "party":
            care += SHY * max(1.0 - float(self.persona.teamplay) - float(self.persona.social), 0.0)
        return self.horizon / 10.0 * (loss * share * self.book.chance(kind, remedy.name, prior) - care) - remedy.cost

    def best(self, kind: str, loss: float, now: Situation) -> tuple[Remedy | None, float]:
        """The remedy that pays the most, and what it brings; ``None``: living with it is cheaper."""
        found = [(self.worth(r, kind, loss), r) for r in REMEDIES.values() if kind in r.helps and self.open_to(r, now)]
        worth, remedy = max(found, key=lambda f: f[0], default=(0.0, None))
        return (remedy, worth) if worth > 0.0 else (None, 0.0)

    def decide(self, now: Situation) -> dict[str, str]:
        """Take up what pays for each need; need -> remedy."""
        felt = {n.kind: n for n in self.book.needs()}
        for kind in list(self.book.troubles):
            remedy = self.best(kind, felt[kind].loss, now)[0] if kind in felt else None
            self.book.take(kind, remedy.name if remedy is not None else "")
        return self.book.remedies()

    # -- one more character ----------------------------------------------------------------------------------------------

    def makes(self, now: Situation, rng: random.Random, leaning: str = "") -> Wanted | None:
        """The character it makes this evening; ``None``: none, or it puts it off."""
        wanted = self.character(now, leaning)
        return wanted if wanted is not None and rng.random() < ACTS else None

    def character(self, now: Situation, leaning: str = "") -> Wanted | None:
        """
        The new character that pays better than all else, ``None``: none does. ``leaning``: the kind the player's aims want
        (:meth:`PlayerPlan.wants_twink <l2_agent.aims.PlayerPlan.wants_twink>`), whose needs weigh half as much again.
        """
        needs = [n for n in self.book.needs() if n.sessions >= LASTING]
        found = [w for m in MEMBERS.values() if m.name not in now.kinds and not _is_one(now.class_id, m)
                 and (w := self._weigh(m, needs, now, 1.5 if m.name == leaning else 1.0)) is not None]
        best = max(found, key=lambda w: w.gain, default=None)
        return best if best is not None and best.gain >= WORTH_IT_H else None

    def _weigh(self, member: MemberKind, needs, now: Situation, more: float) -> Wanted | None:
        steady = RAISES[0] + (RAISES[1] - RAISES[0]) * float(self.persona.conscientiousness)
        gains = []
        for need in needs:
            if need.kind not in member.helps:
                continue
            remedy, worth = self.best(need.kind, need.loss, now)
            if remedy is not None and self.book.tried(need.kind, remedy.name) < TRIED:
                continue
            brings = self.horizon / 10.0 * need.loss * more * member.helps[need.kind] * steady
            if brings > worth:
                gains.append((brings - worth, need.kind, self._level(member, need.kind, now)))
        # raised as far as it pays: further on it does for more of the needs, and costs more
        raised = [self._raised(member, [g for g in gains if g[2] <= level], level, now) for level in {g[2] for g in gains}]
        return max(raised, key=lambda w: w.gain, default=None)

    def _level(self, member: MemberKind, kind: str, now: Situation) -> int:
        """The level ``member`` is of use from for this need."""
        level = max(member.level, member.levels.get(kind, 0))
        if kind in member.makes:
            grade = max((g for g, at in GRADE_LEVEL.items() if at <= now.level + AHEAD), key=GRADE_LEVEL.get)
            level = max(level, SMITH_LEVEL[grade])
        if member.window:  # what it casts must do for the main character as that one is
            level = max(level, min(now.level - BEHIND, LAST_LEVEL))
        return level

    def _raised(self, member: MemberKind, gains: list[tuple[float, str, int]], level: int, now: Situation) -> Wanted:
        crowd = 1.0 + CROWD * now.others
        cost = crowd * (TOIL * hours_to(level) + member.care * self.horizon / 10.0)
        if member.name == "fresh":
            cost *= 0.5  # half of the raising is the fun of it
        return Wanted(member, tuple(k for _, k, _ in sorted(gains, reverse=True)), level, math.fsum(g for g, _, _ in gains) - cost)


def professions_of(kind: MemberKind, persona, but: int = 0) -> dict[int, float]:
    """The first classes that would do, each with the player's liking for it; ``but``: the class of the main character."""
    from ..newcomer.taste import CharacterTaste  # noqa: PLC0415 (the newcomer's package reads the server's packets)

    odds = CharacterTaste(persona).odds()
    fit = {c: odds[c] for c in kind.professions or odds if kind.professions or not _line_of(but, c)}
    whole = sum(fit.values())
    return {c: v / whole for c, v in fit.items()}


def _is_one(class_id: int, kind: MemberKind) -> bool:
    """The main character is of this trade itself, or can still take it up: another one could do no more."""
    second = SECOND_PROFESSIONS.get(class_id)
    return any(_line_of(second.base if second is not None else class_id, c) for c in kind.professions)


def _line_of(class_id: int, first_class: int) -> bool:
    return class_id == first_class or class_id == PROFESSIONS[first_class].base

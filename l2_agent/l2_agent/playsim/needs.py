"""
The needs of the simulated players (:mod:`l2_agent.roster`): the decisions are the agent's own classes, what a session
loses was measured, whether a remedy helps is guessed here. ``Market``: does anybody sell, does anybody craft.
"""

from __future__ import annotations

import math
import random
from collections import Counter
from dataclasses import dataclass, field, replace

from ..persona import Persona
from ..roster.book import NeedBook
from ..roster.need import BUFFS, GEAR, HEALING, NOVELTY, SHOTS
from ..roster.remedy import MEMBERS, REMEDIES, RemedyChoice, Situation, hours_to


@dataclass(frozen=True)
class Market:
    """How likely a session's search ends well: a purchase, an order, a swap, a party, buffs from strangers."""

    buy: float
    order: float
    swap: float
    party: float = 0.6
    ask: float = 0.4

    def of(self, remedy: str) -> float:
        return getattr(self, remedy, 0.7)


LIVE, EMPTY = Market(0.75, 0.6, 0.4), Market(0.05, 0.03, 0.1)
MARKETS = {"live": LIVE, "empty": EMPTY, "no parties": replace(LIVE, party=0.05, ask=0.05), "grows": EMPTY}
#: need -> hours of ten it cost the median player, and how far the others are from that (400 agents of level 30-37 in the night
#: to 2027-01-01; the spread is read off how many lost more than 0.3, and the highest)
MEASURED = {GEAR: (1.3, 0.35), SHOTS: (0.32, 0.65), HEALING: (0.14, 0.8), BUFFS: (0.45, 0.35), NOVELTY: (0.2, 0.6)}
#: in a market that grows it is as good as :data:`LIVE` once so many of the players craft
ENOUGH = 0.12


def between(low: Market, high: Market, share: float) -> Market:
    mix = lambda name: getattr(low, name) + (getattr(high, name) - getattr(low, name)) * min(share, 1.0)  # noqa: E731
    return Market(mix("buy"), mix("order"), mix("swap"), mix("party"), mix("ask"))


@dataclass
class NeedPlayer:
    """One player, session after session; its characters are only their hours."""

    persona: Persona
    rng: random.Random
    level: int
    #: need -> what it costs this player when nothing is done about it, hours of ten (:data:`MEASURED`)
    usual: dict[str, float]
    book: NeedBook = field(default_factory=NeedBook)
    #: kind of character -> hours still to raise it, and the session it was made in
    raising: dict[str, float] = field(default_factory=dict)
    grown: set[str] = field(default_factory=set)
    made: dict[str, int] = field(default_factory=dict)
    reasons: dict[str, tuple[str, ...]] = field(default_factory=dict)
    hours: float = 0.0
    others: float = 0.0

    def losses(self) -> dict[str, float]:
        """Hours of ten when nothing is done about them."""
        grown = 1.0 if self.level >= 20 else 0.0
        bored = (0.4 + 1.2 * self.persona.openness) * min(self.hours / 60.0, 1.0)
        return {**self.usual, GEAR: self.usual[GEAR] * grown, NOVELTY: self.usual[NOVELTY] * bored}

    def session(self, number: int, market: Market) -> None:
        choice, now = RemedyChoice(self.persona, self.book), Situation(self.level, 1, market.order > 0.1, len(self.made))
        does = choice.decide(now)
        wanted = choice.makes(now, self.rng) if not self.raising and len(self.made) < 4 else None
        if wanted is not None and wanted.kind.name not in self.made:
            name = wanted.kind.name
            self.raising[name], self.made[name], self.reasons[name] = hours_to(wanted.level), number, wanted.needs
        hours = min(self.persona.stamina_h * self.rng.lognormvariate(0.0, 0.2) * 0.7, 10.0)
        for name in list(self.raising):
            if self.rng.random() < 0.5:
                self.others += hours
                self.raising[name] -= hours
                if self.raising[name] <= 0.0:
                    del self.raising[name]
                    self.grown.add(name)
                return
        self.hours += hours
        lost = {}
        for kind, loss in self.losses().items():
            remedy = does.get(kind)
            if remedy and self.rng.random() < market.of(remedy):
                loss *= 1.0 - REMEDIES[remedy].helps[kind][0]
            for name in self.grown:
                loss *= 1.0 - MEMBERS[name].helps.get(kind, 0.0)
            lost[kind] = loss * hours / 10.0 * self.rng.uniform(0.7, 1.3)
        self.book.played(hours, lost)
        self.book.end_session()


class NeedWorld:
    """``count`` players of any persona through ``sessions``; the market is the same for all."""

    def __init__(self, count: int = 400, sessions: int = 40, market: Market = LIVE, seed: int = 1,
                 traits: dict[str, float] | None = None, level: int = 24, grows: bool = False):
        """``grows``: the crafters the players raise bring the market to life."""
        self.players = []
        for i in range(count):
            persona = Persona.draw(f"{seed}/{i}")
            for group in (persona.traits, persona.motives):
                group.update({k: v for k, v in (traits or {}).items() if k in group})
            rng = random.Random(f"needs/{seed}/{i}")
            self.players.append(NeedPlayer(persona, rng, level, {
                k: rng.lognormvariate(math.log(middle), spread) for k, (middle, spread) in MEASURED.items()}))
        self.sessions, self.market, self.grows = sessions, market, grows

    def run(self) -> "NeedWorld":
        for n in range(self.sessions):
            crafts = sum("crafter" in p.grown for p in self.players) / len(self.players)
            market = between(self.market, LIVE, crafts / ENOUGH) if self.grows else self.market
            for p in self.players:
                p.session(n, market)
        return self

    def share(self, kind: str) -> float:
        """The part of the players that have made a character of this kind."""
        return sum(kind in p.made for p in self.players) / len(self.players)

    def text(self) -> str:
        made = Counter(k for p in self.players for k in p.made)
        n, hours = len(self.players), sum(p.hours + p.others for p in self.players)
        first = sorted(min(p.made.values()) for p in self.players if p.made)
        rows = [f"{sum(bool(p.made) for p in self.players) / n:.0%} have another character, "
                f"{sum(len(p.made) > 1 for p in self.players) / n:.0%} more than one; "
                f"{sum(p.others for p in self.players) / hours:.0%} of the time goes to raising them"]
        rows += [f"  {kind:9} {count / n:5.0%}" for kind, count in made.most_common()]
        if first:
            rows.append(f"  the first in session {first[0]} at the earliest, {first[len(first) // 2]} in the middle")
        return "\n".join(rows)

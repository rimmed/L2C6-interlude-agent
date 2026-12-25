"""
Chooses the tactic: builds them, has them rated, takes the best of the safe ones. For now it only counts; saying the plan
to the party and carrying it out come with the next stage.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .builder import TacticBuilder
from .facts.situation import Situation
from .forecast import Rating, TacticForecast
from .tactic import Step, Tactic

#: a fight at the edge is worth this much of a comfortable one with the same income
AT_THE_EDGE = 0.6


@dataclass
class Choice:
    """What was chosen and why."""

    tactic: Tactic | None = None
    rating: Rating | None = None
    #: why nothing was chosen
    refused: str = ""
    #: all the others, the best first
    others: list[tuple[float, Tactic, Rating]] = field(default_factory=list)
    banned: list[tuple[Step, object, str]] = field(default_factory=list)

    def journal(self) -> list[str]:
        """The rules behind it, a line for each step."""
        if self.tactic is None:
            return [f"не беремось: {self.refused}"]
        out = []
        for step in Step:
            names = [name for at, name in self.tactic.why if at == step]
            banned = sorted({name for at, _, name in self.banned if at == step})
            if names or banned:
                out.append(f"{step.name.lower()}: {', '.join(names)}" + (f"; заборонили: {', '.join(banned)}" if banned else ""))
        return [*out, self.rating.line()]


class TacticDirector:
    """One for a character."""

    def __init__(self, builder: TacticBuilder | None = None, forecast: TacticForecast | None = None):
        self.builder = builder or TacticBuilder()
        self.forecast = forecast or TacticForecast()

    def choose(self, s: Situation) -> Choice:
        """The best safe tactic, or why there is none."""
        built = self.builder.build(s)
        if not built.tactics:
            return Choice(refused=built.refused or "немає мобів", banned=built.banned)
        rated = []
        for t in built.tactics:
            r = self.forecast.rate(s, t)
            comfort = self.forecast.comfort(r.low)
            rated.append((r.kills_min * (AT_THE_EDGE + (1 - AT_THE_EDGE) * comfort) * (1 + t.weight), t, r))
        rated.sort(key=lambda x: (not x[2].safe, -x[0]))
        _, tactic, rating = rated[0]
        if not rating.safe:
            return Choice(refused="небезпечний навіть один моб", others=rated, banned=built.banned)
        return Choice(tactic, rating, "", rated[1:], built.banned)

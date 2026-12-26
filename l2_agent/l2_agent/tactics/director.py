"""
Chooses the tactic: builds them, has them rated, takes the best of the safe ones, and thinks again when the situation is
another one or the fights go worse than it said. Carrying it out is the matter of :class:`..runner.TacticRunner`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from .builder import TacticBuilder
from .facts.situation import Situation
from .forecast import Rating, TacticForecast
from .tactic import Step, Tactic

#: a fight at the edge is worth this much of a comfortable one with the same income
AT_THE_EDGE = 0.6
#: a fight that ends this much lower than said went worse; after so many in a row the monsters hurt us so much more than
#: thought, up to this much
WORSE, IN_A_ROW, MORE, MOST = 0.15, 2, 1.2, 2.0
#: a fight that cost less than the formula says for as many monsters: a quarter of the way there, at most this far down.
#: In the game of 2026-12-25 one monster cost the tank 11 % of its HP and two 29 %, half of what was said
LESS, LEAST = 0.25, 0.4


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
    #: nothing is safe, but this costs the least HP: for those who are among the monsters already
    careful: tuple[Tactic, Rating] | None = None

    @property
    def played(self) -> tuple[Tactic | None, Rating | None]:
        """What is carried out: the choice, else the most careful tactic."""
        return (self.tactic, self.rating) if self.tactic is not None or self.careful is None else self.careful

    def journal(self) -> list[str]:
        """The rules behind it, a line for each step."""
        if self.tactic is None:
            if self.careful is None:
                return [f"не беремось: {self.refused}"]
            t, rating = self.careful
            return [f"не беремось: {self.refused}, найобережніше: {rating.line()}",
                    "найобережніше: " + ", ".join([str(t.amount.count), *(x for x in (t.place and t.place.kind, t.pull and t.pull.how) if x)])]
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
        self._known: tuple[object, Choice] | None = None
        self._worse = 0

    def review(self, s: Situation, can: Callable[[Tactic], bool] | None = None) -> Choice:
        """The tactic we have as long as nothing changed, else a new one."""
        key = (s, self.forecast.hurt)
        if self._known is None or self._known[0] != key:
            self._known = key, self.choose(s, can)
        return self._known[1]

    def learn(self, low: float, lost: bool, together: int = 0) -> None:
        """
        A fight by our tactic is over: its least share of HP (as if begun whole), how many monsters were on us at once
        (0: not known). It makes us bolder as well as more careful.
        """
        tactic, said = self._known[1].played if self._known is not None else (None, None)
        if said is None:
            return
        if together and not lost:
            cost = 1.0 - self.forecast.course(self._known[0][0], tactic, together).low
            share = (1.0 - low) / max(cost, 0.01)
            if share < 1.0:
                hurt = self.forecast.hurt * max(share, 0.1) ** LESS
                self.forecast.hurt = round(min(max(hurt, LEAST), self.forecast.hurt), 2)
        self._worse = self._worse + 1 if lost or low < said.low - WORSE else 0
        if self._worse >= IN_A_ROW:
            self._worse = 0
            self.forecast.hurt = min(self.forecast.hurt * MORE, MOST)

    def choose(self, s: Situation, can: Callable[[Tactic], bool] | None = None) -> Choice:
        """The best safe tactic, or why there is none. ``can``: whether we know how to carry one out."""
        built = self.builder.build(s)
        if can is not None:
            built.tactics = [t for t in built.tactics if can(t)]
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
            _, tactic, rating = max(rated, key=lambda x: (x[2].low + x[2].low_unlucky, x[0]))
            return Choice(refused="небезпечний навіть один моб", others=rated, banned=built.banned, careful=(tactic, rating))
        return Choice(tactic, rating, "", rated[1:], built.banned)

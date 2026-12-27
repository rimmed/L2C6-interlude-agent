"""The players of a world through their evenings: each does one thing after another until its session ends."""

from __future__ import annotations

import heapq
import itertools
import random
from dataclasses import replace

from .. import likes
from ..aims import PlayerPlan
from ..aims.exp import STARTS
from ..persona import Persona, clamp
from .activity import come_back, options, party_time
from .player import KINDS, SimPlayer
from .rates import Rates
from .world import SimWorld

DAY = 86400.0
#: a party plays on in pieces of this many minutes: then its members think again
PIECE_MIN = 15.0


class Simulation:
    """
    ``count`` players over ``days``. ``aims``: with the plans of :mod:`l2_agent.aims`, or as before them.
    ``session``: all are in the game for so many hours without a day between, as in a run of real agents.
    """

    def __init__(self, count: int = 200, days: int = 7, seed: int = 1, aims: bool = True, npc_shots: bool = True,
                 traits: dict[str, float] | None = None, kind: str = "", level: tuple[int, int] = (15, 36),
                 rates: Rates | None = None, session: float = 0.0):
        self.rates = rates or Rates.load()
        self.days, self.session = days, session
        self.world = SimWorld(self.rates, random.Random(f"world/{seed}"), npc_shots)
        self._ids = itertools.count()
        self._due: list[tuple[float, int, SimPlayer]] = []
        for i in range(count):
            self.world.players.append(self._player(f"{seed}/{i}", aims, traits or {}, kind, level))

    def _player(self, name: str, aims: bool, traits: dict[str, float], kind: str, levels: tuple[int, int]) -> SimPlayer:
        rng = random.Random(f"player/{name}")  # the same body and luck with aims and without
        persona = Persona.draw(name)
        persona = replace(persona, traits={k: traits.get(k, v) for k, v in persona.traits.items()},
                          motives={k: traits.get(k, v) for k, v in persona.motives.items()})
        kind = kind or rng.choices(list(KINDS), weights=[w for w, _ in KINDS.values()])[0]
        level = rng.randint(*levels)
        plan = PlayerPlan.new(persona, name, rng=random.Random(f"plan/{name}")) if aims else None
        return SimPlayer(name, persona, kind, float(STARTS[level - 1]), level, 60e3 * rng.uniform(0.3, 3.0), rng,
                         lambda: self.world.now, plan, crafter=kind == "dwarf" and level >= 20 and rng.random() < 0.6)

    def run(self) -> "Simulation":
        for p in self.world.players:
            if self.session:
                self._wake(p.rng.uniform(0.0, 600.0), p)
                continue
            hour = p.rng.gauss(19.0, 3.0)  # when it usually comes home
            for day in range(self.days):
                if p.rng.random() < 0.5 + 0.4 * p.persona.conscientiousness:
                    self._wake(max(day * DAY + (hour + p.rng.gauss(0.0, 1.0)) * 3600.0, 0.0), p)
        while self._due:
            self.world.now, _, p = heapq.heappop(self._due)
            if p.online:
                self._go_on(p)
            else:
                self._log_in(p)
        return self

    def _wake(self, at: float, p: SimPlayer) -> None:
        heapq.heappush(self._due, (at, next(self._ids), p))

    def _log_in(self, p: SimPlayer) -> None:
        w = self.world
        p.online = True
        p.ends = w.now + 3600.0 * min(p.persona.stamina_h * p.rng.lognormvariate(0.0, 0.2) * 0.7, 10.0)
        if self.session:
            p.ends = min(p.ends, 3600.0 * self.session)
        p.new_mood()
        p.step, p.recent, p.vain = "", [], 0.0
        come_back(p, w)
        if p.plan:
            p.plan.begin(p.view())
        self._begin(p)

    def _log_out(self, p: SimPlayer) -> None:
        if p.party is not None:
            self.world.leave(p, early=True)
        goods = p.loot + p.work + p.wares
        if goods > 3000.0 and p.rng.random() < likes.offline_shop(p.persona) + p.lift("offline_shop"):
            p.offline = self.world.now
        if p.invited is not None:
            p.invited.coming -= 1
        p.online, p.seeks, p.invited = False, 0.0, None
        if self.session and self.world.now < 3600.0 * self.session:
            self._wake(self.world.now + 300.0, p)  # a run of real agents puts a fresh one in its place

    def _go_on(self, p: SimPlayer) -> None:
        """A step is over."""
        if self.world.now >= p.ends:
            self._log_out(p)
        else:
            self._begin(p)

    def _begin(self, p: SimPlayer) -> None:
        """Choose the next step, live through it, and wake when it is over."""
        w = self.world
        if p.party is not None and (w.now >= p.party.until and p.party.leader is p or p.party not in w.parties):
            w.leave(p)
        if p.party is None:
            w.look_for_party(p)
        if p.party is not None:
            step, hours = "party", PIECE_MIN / 60.0
            party_time(p, w, hours)
            if p.party.leader is p and len(p.party.members) + p.party.coming < p.party.size:
                w.invite(p.party)
        else:
            chosen = likes.pick(options(p, w), p.mood.noise, p.rng).activity
            step, hours = chosen.step, max(chosen.minutes(p, w), 0.3) / 60.0
            chosen.done(p, w, hours)
        w.look_for_clan(p, hours)
        if step not in p.recent:
            p.note("change")
        p.recent = [*p.recent[-2:], step]
        p.step = step
        p.mood.update(step, w.now + hours * 3600.0)
        p.vain *= 0.5 ** hours
        p.spent(step, hours)
        self._wake(w.now + hours * 3600.0, p)

    def shares(self) -> dict[str, float]:
        """The part of all time each step took."""
        total = sum(p.played for p in self.world.players) or 1.0
        steps = {s for p in self.world.players for s in p.hours}
        return {s: clamp(sum(p.hours[s] for p in self.world.players) / total) for s in sorted(steps)}

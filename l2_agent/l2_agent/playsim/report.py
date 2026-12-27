"""What the simulated weeks show, for a person: does the aim change what a player does, and is it the better for it."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from statistics import mean

from ..aims.aim import AIMS
from .player import SimPlayer
from .simulation import Simulation

#: what an onlooker could count of a player, an hour: not the skills, not the plan
SEEN = ("talked", "spoke_first", "party_asked", "met_again", "friend", "quest_done", "new_place", "sold", "resold", "crafted",
        "work_sold", "helped", "served", "level_up", "led_hour", "clan_hour", "died")


def looks(p: SimPlayer, steps: list[str]) -> list[float]:
    hours = p.played or 1.0
    return [math.sqrt(p.hours[s] / hours) for s in steps] + [math.sqrt(max(p.events[e], 0.0) / hours) for e in SEEN]


class SimReport:
    """What one simulation shows."""

    def __init__(self, sim: Simulation):
        self.sim = sim
        #: who played long enough to be judged
        self.players = [p for p in sim.world.players if p.played >= 3.0]
        self.steps = list(sim.shares())
        self.groups: dict[str, list[SimPlayer]] = defaultdict(list)
        for p in self.players:
            self.groups[p.first_aim].append(p)

    def shares(self, players: list[SimPlayer]) -> dict[str, float]:
        total = sum(p.played for p in players) or 1.0
        return {s: sum(p.hours[s] for p in players) / total for s in self.steps}

    def contentment(self, players: list[SimPlayer] | None = None) -> float:
        return mean(p.contentment for p in (self.players if players is None else players))

    def an_hour(self, event: str, players: list[SimPlayer] | None = None) -> float:
        players = self.players if players is None else players
        return sum(p.events[event] for p in players) / (sum(p.played for p in players) or 1.0)

    def recognized(self) -> tuple[float, float]:
        """
        How often the first aim can be told from the behaviour alone, the mean over the aims, and what a blind guess
        gives. Each player is compared with the usual behaviour of each aim, reckoned without that player.
        """
        groups = {a: g for a, g in self.groups.items() if len(g) >= 3}
        if len(groups) < 2:
            return 0.0, 1.0
        seen = {p.name: looks(p, self.steps) for g in groups.values() for p in g}
        columns = list(zip(*seen.values()))
        middle = [mean(c) for c in columns]
        spread = [math.sqrt(mean((x - m) ** 2 for x in c)) or 1.0 for c, m in zip(columns, middle)]
        seen = {n: [(x - m) / s for x, m, s in zip(v, middle, spread)] for n, v in seen.items()}
        sums = {a: [sum(c) for c in zip(*(seen[p.name] for p in g))] for a, g in groups.items()}
        right = []
        for aim, group in groups.items():
            hits = 0
            for p in group:
                mine = seen[p.name]

                def far(other: str) -> float:
                    out = 1 if other == aim else 0
                    n = len(groups[other]) - out
                    return sum((x - (t - out * x) / n) ** 2 for x, t in zip(mine, sums[other]))
                hits += min(groups, key=far) == aim
            right.append(hits / len(group))
        return mean(right), 1.0 / len(groups)

    def ways_an_evening(self) -> float:
        """Hours of play between two changes of the way."""
        changes = sum(p.plan.tally.ways for p in self.players if p.plan)
        return sum(p.played for p in self.players) / changes if changes else math.inf

    # -- text --------------------------------------------------------------------------------------------------------------

    def text(self) -> str:
        guessed, blind = self.recognized()
        lines = [f"{len(self.players)} players, {sum(p.played for p in self.players):.0f} hours of play",
                 f"contentment {self.contentment():.2f}; the first aim told from the behaviour {guessed:.0%} (blind {blind:.0%})",
                 "", "share of the time by first aim, %:",
                 f"{'':10}{'players':>8}{'content':>8}" + "".join(f"{s[:9]:>10}" for s in self.steps)]
        rows = [*sorted(self.groups.items(), key=lambda g: -len(g[1])), ("all", self.players)]
        for aim, group in rows:
            shares = self.shares(group)
            lines.append(f"{aim:10}{len(group):8}{self.contentment(group):8.2f}"
                         + "".join(f"{100 * shares[s]:10.1f}" for s in self.steps))
        lines += ["", "an hour: " + ", ".join(f"{e} {self.an_hour(e):.2f}" for e in SEEN)]
        plans = [p.plan for p in self.players if p.plan]
        if plans:
            reached, missed = sum(p.tally.reached for p in plans), sum(p.tally.missed for p in plans)
            lines += [f"goals reached {reached}, missed {missed}; a way lasts {self.ways_an_evening():.1f} h of play; "
                      f"players with other aims than at the start {sum(p.tally.aims > 0 for p in plans) / len(plans):.0%}",
                      "ways at the end: " + ", ".join(f"{w} {n}" for w, n in
                                                      Counter(w for p in plans for w in p.ways[:1]).most_common())]
        return "\n".join(lines)


def compare(before: SimReport, after: SimReport) -> str:
    """The same players without aims and with them."""
    lines = [f"{'contentment by first aim':28}{'without':>9}{'with':>7}"]
    for aim in AIMS:
        if before.groups.get(aim) and after.groups.get(aim):
            lines.append(f"{aim:28}{before.contentment(before.groups[aim]):9.2f}{after.contentment(after.groups[aim]):7.2f}")
    lines.append(f"{'all':28}{before.contentment():9.2f}{after.contentment():7.2f}")
    lines.append(f"{'the aim is told':28}{before.recognized()[0]:9.0%}{after.recognized()[0]:7.0%}")
    return "\n".join(lines)

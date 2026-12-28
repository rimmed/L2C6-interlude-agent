"""
Whom to hit now. For each monster of the fight the rest of the fight is played through in numbers - we on this one, the
others on theirs - and the one that costs the party the least HP is taken; a death outweighs everything.

That we help the one in front, take a monster off a healer or save our own skin first is not written down anywhere: it
comes out of the sum. Rules are only what the sum cannot know: who of several rescues (one, and everybody comes to the
same one), that the target is not changed for a trifle, that a fight is begun by the one in front. That the monsters which
heal the others fall first comes out of the sum too: what they heal (:meth:`view.View.mends`) is hit twice.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .plan import FightPlan
from .view import REACH, RUN, Ally, View

#: what a death costs, in whole bars of HP, and how sure it is by the least share of HP the sum comes to: half at EDGE, a
#: third of that each BLUR above. A sharp edge would turn the choice round for a point of HP; the sum is not that good
DEATH, EDGE, BLUR, LOW = 4.0, 0.05, 0.1, 0.3
#: a fighter drinks below this share of HP
DRINKS_AT = 0.7
#: a fight is played through this far; more monsters than this at once make no difference to whom we hit
HORIZON_S, COUNTED = 90.0, 8
#: a monster turns to who hurts it after about this long; one Aggression follows another after this long
TURNS_S, TAUNT_EVERY_S, TAUNT_TAKES_S, TAUNT_REACH = 4.0, 4.0, 1.0, 400.0
#: the healer heals below this share of HP
HEALED_AT = 0.8
#: another target only when it saves this much of a bar and this share of the whole; at most this often; the common
#: target is worth so much of a bar at full assist; one that falls within this many seconds is finished
WORTH, WORTH_SHARE, KEEP_S, ASSIST, FINISH_S = 0.05, 0.12, 2.0, 0.16, 2.5
#: the others are waited for with the first blow this long
FIRST_BLOW_S = 4.0


@dataclass(frozen=True)
class Option:
    """One monster we could hit and what that would cost."""

    target: int
    #: bars of HP the party loses, a death counted as DEATH of them
    cost: float
    #: who dies in it
    dies: frozenset[int] = frozenset()


@dataclass(frozen=True)
class Target:
    """What was chosen: ``hit``, ``sleep`` or ``wait`` (nothing to hit yet)."""

    object_id: int = 0
    intent: str = "wait"
    why: str = ""
    cost: float = 0.0


def rescuer(view: View, foe_id: int) -> int:
    """
    Who takes a monster off the one it hits: a tank that can turn it, else the nearest fighter who is not in danger
    itself; nobody (0) when it is on a tank. Everybody works it out from the same numbers.
    """
    foe = view.foes[foe_id]
    if foe.on in view.allies and view.allies[foe.on].member.role == "tank":
        return 0  # where it should be
    free = [a for a in view.allies.values() if a.object_id != foe.on and a.member.role != "healer" and a.hp > 0]
    tanks = [a for a in free if a.taunts is not None]
    if tanks:
        return min(tanks, key=lambda a: (foe.far.get(a.object_id, math.inf), a.object_id)).object_id
    # by steps of 100: the others see the places a little differently
    fit = [a for a in free if a.share > LOW] or free
    # a tank with no MP for hate turns a monster by its blows alone, and those are the weakest of ours
    fit = [a for a in fit if a.member.role != "tank"] or fit
    return min(fit, key=lambda a: (foe.far.get(a.object_id, math.inf) // 100, a.object_id)).object_id if fit else 0


def _next(foes: dict[int, float], view: View, plan: FightPlan, common: int, asleep: set[int],
          menders: dict[int, dict[int, float]]) -> int:
    """Where everybody goes when its target falls: the healers of the monsters first."""
    left = [m for m in foes if m not in asleep] or list(foes)
    left = [m for m in left if any(o in foes for o in menders.get(m, ()))] or left
    if common in left:
        return common
    if not left:
        return 0
    sign = -1 if plan.order == "strongest" else 1
    if plan.order == "quickest":
        return min(left, key=lambda m: (foes[m], m))
    return min(left, key=lambda m: (sign * view.foes[m].kind.patk, m))


def danger(low: float) -> float:
    """How likely one of us dies whose HP the sum takes down to this share (below 0: so much more than it has)."""
    return 1.0 / (1.0 + math.exp(min(max((low - EDGE) / BLUR, -30.0), 30.0)))


def play_through(view: View, plan: FightPlan, targets: dict[int, int]) -> tuple[float, frozenset[int]]:
    """
    (bars of HP lost, who dies) when everybody begins on its target of ``targets`` and the monsters fall one after the
    other. Between two events - a monster falls, turns to somebody else, one of us arrives or begins to drink - nothing
    changes. Who falls stays in the sum with less than no HP: how much less is how sure the death is.
    """
    allies = view.allies
    most = {a: max(v.member.max_hp, 1.0) for a, v in allies.items()}
    ranked = sorted(view.foes.values(), key=lambda f: (not f.fought, min(f.far.values(), default=0.0)))[:COUNTED]
    foes = {f.object_id: f.hp for f in ranked}
    on = {f.object_id: f.on if f.on in allies else 0 for f in ranked}
    asleep = {f.object_id for f in ranked if f.asleep}
    hp = {a: v.hp for a, v in allies.items()}
    goal = {a: t if t in foes else 0 for a, t in targets.items()}
    common = goal.get(view.front, 0)
    # who is on its way strikes when it is there
    starts = {a: max(view.foes[t].far.get(a, 0.0) - REACH, 0.0) / RUN if t else 0.0 for a, t in goal.items()}
    power = {(a, m): view.power(a, view.foes[m]) for a in allies for m in foes}
    blow = {(a, m): view.blow(view.foes[m], a) for a in allies for m in foes}
    # who of them heals whom, HP a second
    menders = {h: gives for h in foes if (gives := {m: r for m in foes if (r := view.mends(view.foes[h], view.foes[m])) > 0})}
    # the monsters turn: the tank's Aggression one after the other, else to who hurts them long enough
    tank = next((a for a in allies.values() if a.taunts is not None), None)
    turns: dict[int, tuple[float, int]] = {}
    if tank is not None:
        loose = [m for m in foes if on[m] and on[m] != tank.object_id and m not in asleep]
        loose.sort(key=lambda m: (-blow[on[m], m] / max(hp[on[m]], 1.0) * plan.guard.get(on[m], 1.0), m))
        for i, m in enumerate(loose):
            way = max(view.foes[m].far.get(tank.object_id, 0.0) - TAUNT_REACH, 0.0) / RUN
            turns[m] = (tank.taunts + TAUNT_TAKES_S + TAUNT_EVERY_S * i + way, tank.object_id)
    for a, m in goal.items():
        if m and on[m] != a and m not in turns and allies[a].member.role != "healer" \
                and (not on[m] or allies[on[m]].member.role == "healer" or a == view.me and rescuer(view, m) == a):
            turns[m] = (starts[a] + TURNS_S, a)
    healer = next((a for a in allies.values() if a.member.role == "healer"), None)
    heal = healer.member.heals if healer is not None and healer.mp > 0.05 else 0.0
    now, cost, low = 0.0, 0.0, {a: hp[a] / most[a] for a in hp}
    while foes and now < HORIZON_S:
        for a, m in goal.items():
            if m not in foes:
                goal[a] = _next(foes, view, plan, common, asleep, menders)
        rate = dict.fromkeys(foes, 0.0)
        for a, m in goal.items():
            if m in rate and starts.get(a, 0.0) <= now + 1e-6:
                rate[m] += power[a, m]
        asleep -= {m for m, r in rate.items() if r > 0}
        for h, gives in menders.items():
            for m, r in gives.items():
                if h in foes and rate.get(m, 0.0) > 0:
                    rate[m] = max(rate[m] - r, 0.0)
        taken = dict.fromkeys(hp, 0.0)
        for m in foes:
            if on[m] in taken and m not in asleep:
                taken[on[m]] += blow[on[m], m]
        gains = {a: allies[a].drinks if hp[a] < DRINKS_AT * most[a] else 0.0 for a in hp}
        if heal:
            hurt = min(hp, key=lambda a: hp[a] / most[a])
            if hp[hurt] < HEALED_AT * most[hurt]:
                gains[hurt] += heal
        step = HORIZON_S - now
        for m, r in rate.items():
            if r > 0:
                step = min(step, foes[m] / r)
        for a, r in taken.items():
            if r > 0 and hp[a] > DRINKS_AT * most[a]:
                step = min(step, (hp[a] - DRINKS_AT * most[a]) / r)
        for at in [t for t, _ in turns.values()] + list(starts.values()):
            if at > now:
                step = min(step, at - now)
        step = max(step, 0.05)
        now += step
        for a, r in taken.items():
            cost += r * step / most[a] * plan.guard.get(a, 1.0)
            hp[a] = min(hp[a] - (r - gains[a]) * step, most[a])
            low[a] = min(low[a], hp[a] / most[a])
        for m, r in rate.items():
            foes[m] -= r * step
            if foes[m] <= 0.5:
                del foes[m]
        for m, (at, who) in list(turns.items()):
            if at <= now + 1e-6:
                del turns[m]
                if m in foes:
                    on[m] = who
    cost += sum(DEATH * plan.caution * plan.guard.get(a, 1.0) * danger(share) for a, share in low.items())
    # what still stands at the horizon goes on hitting
    return cost + 0.1 * len(foes), frozenset(a for a, share in low.items() if share <= EDGE)


class TargetChoice:
    """The target of one character, moment after moment."""

    def __init__(self):
        self.last = Target()
        #: what the last choice weighed, the cheapest first (:mod:`..sight`)
        self.weighed: list[Option] = []
        self._since = 0.0
        #: a monster nobody has hit yet that we wait for: (id, since when)
        self._awaited = (0, 0.0)
        #: when the monster was changed for another that still lived (for the comparison of two ways to choose)
        self.changes = 0

    @staticmethod
    def common(view: View, plan: FightPlan) -> int:
        """The target we share: that of the one in front, or of who the plan follows."""
        ally = view.allies.get(plan.follow) if plan.follow != view.me else None
        if ally is not None and ally.target in view.foes:
            return ally.target
        return view.shared

    def candidates(self, view: View, plan: FightPlan) -> list[int]:
        """The monsters we may hit: of the fight, with a way to them, awake unless nothing else is left."""
        me = view.allies[view.me]
        leads = view.front == view.me
        out = [f for f in view.foes.values() if not f.barred and (f.fought or leads or f.object_id == plan.focus[0])]
        awake = [f for f in out if not f.asleep] or out
        # somebody else rescues: there is no use in two of us running after one monster
        return [f.object_id for f in awake if f.on in (0, view.me, view.front) or f.on not in view.allies
                or len(awake) == 1 or f.object_id == me.target or f.object_id == self.common(view, plan)
                or rescuer(view, f.object_id) == view.me]

    def options(self, view: View, plan: FightPlan) -> list[Option]:
        """Each monster we could hit with what it costs the party, the cheapest first."""
        common = self.common(view, plan)
        others = {a: v.target if v.target in view.foes and view.foes[v.target].fought else common
                  for a, v in view.allies.items() if a != view.me and v.member.role != "healer"}
        out = []
        for m in self.candidates(view, plan):
            targets = dict(others)
            if view.front == view.me:
                # who leads is followed: the others come along, but for one with a monster on itself
                targets = {a: t if t in view.foes and view.foes[t].on == a else m for a, t in others.items()}
            if view.allies[view.me].member.role != "healer":
                targets[view.me] = m
            cost, dies = play_through(view, plan, targets)
            if m == common:
                cost -= ASSIST * plan.assist
            out.append(Option(m, cost, dies))
        return sorted(out, key=lambda o: (round(o.cost, 3), view.foes[o.target].hp, o.target))

    def choose(self, view: View, plan: FightPlan) -> Target:
        """The target now and why."""
        now, me = view.now, view.allies[view.me]
        self.weighed = []
        if plan.focus[1] > now and plan.focus[0] in view.foes and not view.foes[plan.focus[0]].barred:
            return self._take(Target(plan.focus[0], "hit", "told to"), view)
        options = self.weighed = self.options(view, plan)
        if not options:
            return self._take(self._wait(view), view)
        best = options[0]
        held = next((o for o in options if o.target == self.last.object_id), None)
        if held is not None and held.target != best.target and self._holds(held, best, view, me):
            best = held
        return self._take(Target(best.target, "hit", self._why(best, options, view, plan), round(best.cost, 2)), view)

    def _holds(self, held: Option, best: Option, view: View, me: Ally) -> bool:
        """Whether the old target stays: the new one saves too little, or the old one is as good as dead."""
        if view.me in held.dies and view.me not in best.dies and held.cost - best.cost > WORTH:
            return False
        if view.time_to_kill(view.foes[held.target], [a for a, v in view.allies.items()
                                                     if a == view.me or v.target == held.target]) < FINISH_S:
            return True
        if view.now - self._since < KEEP_S:
            return True
        return held.cost - best.cost < max(WORTH, WORTH_SHARE * abs(held.cost))

    def _wait(self, view: View) -> Target:
        """Nothing to hit: the one in front goes for a monster nobody has touched, it is given the first blow."""
        front = view.allies.get(view.front)
        ahead = front.target if front is not None and front.object_id != view.me else 0
        if ahead not in view.foes or view.foes[ahead].barred:
            self._awaited = (0, 0.0)
            return Target()
        if self._awaited[0] != ahead:
            self._awaited = (ahead, view.now)
        if view.now - self._awaited[1] > FIRST_BLOW_S and view.foes[ahead].far.get(view.front, 1e9) < 2 * REACH:
            return Target(ahead, "hit", "the one in front is slow")
        return Target(0, "wait", "for the first blow")

    def _why(self, best: Option, options: list[Option], view: View, plan: FightPlan) -> str:
        foe = view.foes[best.target]
        if foe.on == view.me and view.front != view.me and best.target != self.common(view, plan):
            return "own life" if any(view.me in o.dies for o in options) else "it hits me"
        if foe.on and foe.on not in (view.me, view.front) and rescuer(view, best.target) == view.me:
            return "rescue"
        if best.target == self.common(view, plan) and view.front != view.me:
            return "with the one in front"
        if best.target == self.last.object_id:
            return self.last.why
        return "leads" if view.front == view.me else "least loss"

    def _take(self, target: Target, view: View) -> Target:
        if target.object_id != self.last.object_id:
            if self.last.object_id in view.foes and target.object_id:
                self.changes += 1
            self._since = view.now
        self.last = target
        return target

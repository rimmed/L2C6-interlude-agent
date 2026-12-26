"""
How a fight by a tactic will go: the least HP of the one in front, how long it takes, how many monsters a minute.

The blows are the server's formulas as in :mod:`..rooms.comfort`; what differs between tactics is counted here: how many
come, who of them hits, whether all are hit together, what a sleep or a stun takes away, the way and the rests. The numbers
marked as estimates are to be put right by the fights themselves.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..rooms.comfort import BETWEEN_S, COMFORTABLE, HARD, HEALED_FROM, JOINS_AGGRESSIVE, JOINS_KIND, REST_S, RISK
from .facts.party import Fighter
from .facts.situation import Situation
from .tactic import Tactic

#: out of sight of the others still so many of each of them come along: the first step is taken beside them (estimate)
COMES_ALONG = 0.05
#: running, units a second: we, a monster behind us
RUN, CHASE = 120.0, 150.0
#: those nobody holds go for the weaker ones too (estimate): their blows count so much more
LOOSE = 1.15
#: gathering takes so long for each, half of them hit meanwhile (estimates)
GATHER_S, GATHER_HITS = 1.5, 0.5
#: a kiting shooter is hit this much of the time and shoots this much of it (estimates)
KITE_HIT, KITE_SHOOTS = 0.4, 0.7
#: sitting, MP is back in about so long; standing HP and MP come this much slower (estimate)
MP_BACK_S, STANDING = 180.0, 4.0
#: one keeps an eye on so many sleeping or rooted ones, no more, whatever the skill could do (estimate)
KEEPS = 2
#: a caster busy with a sleep or a stun does this much of its other work
BUSY = 0.7
#: the damage done was so much of the formula in the party logs 20002 and 20003: a target is changed, a step is made
DEALT = 0.9
#: ... and the one in front took so much of what the formula gives all the monsters on us: some are still on the way, some hit others
HURT = 0.8
#: a heal comes so long after it is needed: with three on the tank its HP went to 27-29 % in the logs, with one to 75 %
HEAL_LATE_S = 5.0
#: no fight is counted longer
LONGEST_S = 900.0


@dataclass(frozen=True)
class Rating:
    """What to expect of a tactic."""

    #: the least share of HP of the one in front; the same when one monster more comes than expected
    low: float
    low_unlucky: float
    #: monsters at once with those that come along, seconds of the fight, of the way and the rests
    together: float
    fight_s: float
    pause_s: float
    kills_min: float
    safe: bool

    def line(self) -> str:
        return f"HP {max(self.low, 0):.0%} ({max(self.low_unlucky, 0):.0%}), {self.together:.1f} at once, {self.fight_s:.0f} s, " \
               f"{self.kills_min:.1f} a minute" + ("" if self.safe else ", not safe")


@dataclass(frozen=True)
class Course:
    """How one fight goes."""

    low: float
    left: float
    seconds: float
    healed: float
    #: member -> MP it spent
    spent: dict[int, float]


class TacticForecast:
    """Rates the tactics of a situation."""

    def __init__(self, dealt: float = DEALT, hurt: float = HURT):
        #: how the fights so far differed from the formulas: damage done, damage taken (``Comfort`` learns the same)
        self.dealt, self.hurt = dealt, hurt

    def rate(self, s: Situation, t: Tactic) -> Rating:
        """What the tactic will bring."""
        n = t.amount.count
        extra = self._come_along(s, t)
        course = self.course(s, t, n + extra)
        unlucky = self.course(s, t, n + extra + 1.0, woken=1)
        pause = self._pause(s, t, course)
        a_minute = 60.0 * n / (course.seconds + pause)
        # no more than are born again
        a_minute = min(a_minute, 60.0 * s.pack.count / max(s.pack.respawn_s, 1.0))
        shift = (s.risk - 0.5) * 2 * RISK
        # a servitor that falls is called again: only what is expected counts for it
        bears = unlucky.low > 0.0 or s.party.front.is_pet
        safe = course.low >= HARD - shift and bears and course.seconds < LONGEST_S
        return Rating(course.low, unlucky.low, n + extra, course.seconds, pause, a_minute, safe)

    # ------------------------------------------------------------------

    @staticmethod
    def _come_along(s: Situation, t: Tactic) -> float:
        """How many of those left behind join."""
        wild, calm = s.pack.left(t.amount.count, t.amount.wild)
        there = JOINS_AGGRESSIVE * wild + JOINS_KIND * calm
        usual = t.place.seen * there + (1 - t.place.seen) * COMES_ALONG * (wild + calm)
        if s.comes is not None and t.pull.how in ("show", "strike"):
            # those beside it come for sure, one less for each we meant to take anyway
            sure = min(max(s.comes + 1 - t.amount.count, 0), wild + calm) + COMES_ALONG * (wild + calm)
            # in the room the aggressive ones may see us; the calm ones come only for a blow beside them, and that is counted
            return sure if t.place.seen < 0.5 else max(sure, t.place.seen * JOINS_AGGRESSIVE * wild)
        return usual

    def course(self, s: Situation, t: Tactic, n: float, woken: int = 0) -> Course:
        """
        The fight against ``n`` monsters (a part of one hits and stands so much less); ``woken``: so many of those put to
        sleep or rooted are free again at once.
        """
        whole = int(n)
        kinds = s.pack.take(whole + 1)
        kinds += [kinds[-1]] * (whole + 1 - len(kinds))
        part = [1.0] * whole + ([n - whole] if n - whole > 0.02 else [])
        mobs = list(zip(kinds, part))
        party, front, m = s.party, s.party.front, kinds[0]
        blow = [front.member.takes(k) * p * self.hurt for k, p in mobs]
        if t.control.how == "none" and len(mobs) > 1:
            blow[1:] = [b * LOOSE for b in blow[1:]]
        hp = [k.hp * p for k, p in mobs]
        heal, _ = party.heals
        first, asleep, power = 0.0, 0, 1.0
        by = next((f for f in party.fighters if f.object_id == t.control.by), None)
        skill = next((a for a in by.abilities if a.skill == t.control.skill), None) if by else None
        if t.control.how in ("sleep", "root") and skill is not None:
            # each has to be cast again before it is over
            asleep = max(min(len(mobs) - 1, self._kept(by, skill)) - woken, 0)
            first += sum(blow[len(mobs) - asleep:]) * by.cast_s(skill) * (asleep + 1) / 2 / (skill.targets if skill.area else 1)
        elif t.control.how == "stun" and skill is not None:
            share = min(skill.lasts_s * skill.chance / by.reuse_s(skill), 0.8) * min(1.0, skill.targets / n)
            blow = [b * (1 - share) for b in blow]
        if by is not None and by.healer:
            heal *= BUSY
        if t.control.how == "kite":
            blow, power = [b * KITE_HIT for b in blow], KITE_SHOOTS
        if t.pull.how == "shoot":
            who = next((f for f in party.fighters if f.object_id == t.pull.by), front)
            free = max(700.0, 900.0 if who.shoots else 0.0) / CHASE
            hp[0] = max(hp[0] - sum(f.single(m)[0] for f in party.shooters) * free * self.dealt, hp[0] * 0.05)
        elif t.pull.how == "gather":
            first += sum(blow) * GATHER_S * len(mobs) * GATHER_HITS
        return self._fight(s, t, m, hp, blow, asleep, heal, first, power)

    @staticmethod
    def _kept(by: Fighter, skill) -> int:
        """How many a member keeps asleep or rooted for good."""
        if skill.area:
            return round(skill.targets * skill.chance)
        return min(KEEPS, int(skill.lasts_s * skill.chance / (by.cast_s(skill) + 1.0)))

    def _fight(self, s: Situation, t: Tactic, m, hp: list[float], blow: list[float], asleep: int, heal: float, first: float,
               power: float) -> Course:
        """From one death to the next: HP of the one in front, the MP everybody spends."""
        party, whole = s.party, s.party.front.member.max_hp
        own = whole - first
        low, seconds, healed = own, 0.0, 0.0
        spent: dict[int, float] = {}
        pool = party.healing_mp * party.heals[1]
        hp, blow = list(hp), list(blow)
        while hp and seconds < LONGEST_S:
            n = len(hp)
            # who is out of MP does no more
            able = [f for f in party.everyone if not f.casts or spent.get(f.object_id, 0.0) < f.max_mp - 1.0]
            if t.hit.how == "all":
                found = [(f, *f.many(m, n)) for f in able]
            else:
                found = [(f, one, 0.0, mp) for f in able for one, mp in [f.single(m)]]
            one = sum(x[1] for x in found) * power * self.dealt
            each = sum(x[2] for x in found) * power * self.dealt / n
            rates = [one + each] + [each] * (n - 1)
            rate = sum(blow[:max(n - asleep, 1)])
            # the heals begin below a line, as fast as the blows come if they can, and end with the MP
            healing = min(heal, rate) if pool > 1.0 and own <= HEALED_FROM * whole + 1.0 else 0.0
            lasts = min([h / r for h, r in zip(hp, rates) if r > 1e-6] + [LONGEST_S - seconds])
            lasts = min([lasts, *((f.max_mp - spent.get(f.object_id, 0.0)) / mp for f, _, _, mp in found if f.casts and mp)])
            if healing:
                lasts = min(lasts, pool / healing)
            elif heal and pool > 1.0 and rate:
                lasts = min(lasts, (own - HEALED_FROM * whole) / rate)
            lasts = max(lasts, 0.01)
            for f, _, _, mp in found:
                spent[f.object_id] = spent.get(f.object_id, 0.0) + mp * lasts
            own -= (rate - healing) * lasts
            healed, pool, seconds = healed + healing * lasts, pool - healing * lasts, seconds + lasts
            low = min(low, own - healing * HEAL_LATE_S)
            hp = [h - r * lasts for h, r in zip(hp, rates)]
            stay = [i for i, h in enumerate(hp) if h > 1.0]
            hp, blow = [hp[i] for i in stay], [blow[i] for i in stay]
            if own < -whole:  # lost beyond doubt
                break
        return Course(low / whole, max(own, 0.0) / whole, max(seconds, 1.0), healed, spent)

    def _pause(self, s: Situation, t: Tactic, c: Course) -> float:
        """The way, the loot and the rests after one fight."""
        party = s.party
        way = t.place.way / RUN + (GATHER_S * t.amount.count if t.pull.how == "gather" else 0.0)
        heal, worth = party.heals
        missing = 1.0 - c.left
        shares = [c.spent.get(f.object_id, 0.0) / max(f.max_mp, 1.0) for f in party.fighters]
        if heal:
            by_healer = (c.healed + missing * party.front.member.max_hp) / worth
            shares.append(by_healer / max(party.healing_mp, 1.0))
            missing = 0.0
        # what comes back standing is not rested for
        while_up = (c.seconds + BETWEEN_S + way) / STANDING
        return BETWEEN_S + way + max(max(shares) * MP_BACK_S - while_up, missing * REST_S - while_up, 0.0)

    @staticmethod
    def comfort(low: float) -> float:
        """0 at the edge of what is bearable, 1 when the fight is a comfortable one."""
        return min(max((low - HARD) / (COMFORTABLE - HARD), 0.0), 1.0)

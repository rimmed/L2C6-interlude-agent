"""
Can we hold this room: how a fight there will go, from the levels and the numbers of both sides at first, after two or
three fights from what they showed.

A monster's blow is the server's formula, 76 * P. Atk. / P. Def. every 500 / speed seconds: in the three party logs the
blows came to 0.94-1.10 of it. The team's damage is the same formula with soulshots (0.9-1.1 of it in the logs of the
fighters). What the formula leaves out - skills, crits, heals, how many come at once - the facts put right
(:meth:`Comfort.learn`).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from enum import IntEnum

from .map import Room
from .table import Mob, mob

#: the lowest share of HP in a fight: from this up the room is comfortable, from this up it is hard (one monster at a
#: time, whole again before each), below it dangerous; a persona that likes risk moves both down by RISK at most
COMFORTABLE, HARD, RISK = 0.50, 0.25, 0.10
#: an ordinary aggressive monster near joins, one of the kind helps: each other monster of a room comes along with this
#: chance (2-3 at once in the party logs)
JOINS_AGGRESSIVE, JOINS_KIND = 0.35, 0.15
#: now and then so many more come than one is ready for
BAD_LUCK = 2
#: ... and in a hard room, where neither a healer nor a potion mends it, it must not be death when so many more come
WORSE_LUCK = 1
#: a blow of the formula and the misses, crits and sides that go with it; soulshots double it
SWING, SHOTS, NO_SHOTS = 76.0, 2.0, 1.0
#: a healer gives so much HP a second for each of its levels, as long as it has MP (an estimate)
HEAL_PER_LEVEL = 0.6
#: ... and begins below this share of HP, a heal coming this late after a blow
HEALED_FROM, HEAL_LATE_S = 0.6, 3.0
#: without the numbers of a member: P. Atk. and P. Def. by its level (party logs), a healer hits nobody
ATTACK_PER_LEVEL, SPEED, TANK_DEFENCE, DEFENCE = 9.5, 440.0, 14.2, 12.6
#: between two monsters: the way to it, the loot (seconds); HP and MP come back sitting in about so long
BETWEEN_S, REST_S = 8.0, 60.0
#: the facts weigh n / (n + this) after n fights
DOUBT = 1.0
#: one fight tells no more than this much less or more than the formula
LEAST, MOST = 0.3, 2.0
#: only the last so many fights count: the gear, the buffs and the company change
KEPT = 8
#: a fight's last seconds tell how fast the HP goes
LATELY_S = 8.0


class Verdict(IntEnum):
    """What a room is for a team."""

    COMFORTABLE = 0
    HARD = 1
    DANGEROUS = 2


@dataclass(frozen=True)
class Member:
    """One of the team, with what is known of it (the others tell only their level and HP)."""

    object_id: int
    level: int
    role: str = "dps"
    hp: float = 1000.0
    max_hp: float = 1000.0
    patk: float = 0.0
    speed: float = 0.0
    pdef: float = 0.0
    #: its blows carry soulshots; it takes part in the fights at all (a buffer stands by)
    shots: bool = True
    strikes: bool = True

    def hurts(self, m: Mob) -> float:
        """Its damage a second to a monster."""
        if self.role == "healer" or not self.strikes:
            return 0.0
        patk = self.patk or self.level * ATTACK_PER_LEVEL * (0.8 if self.role == "tank" else 1.0)
        return SWING * patk * (SHOTS if self.shots else NO_SHOTS) / max(m.pdef, 1) * (self.speed or SPEED) / 500.0

    def takes(self, m: Mob) -> float:
        """What a monster does to it a second."""
        pdef = self.pdef or self.level * (TANK_DEFENCE if self.role == "tank" else DEFENCE)
        return SWING * m.patk / max(pdef, 1.0) * m.speed / 500.0

    @property
    def heals(self) -> float:
        return HEAL_PER_LEVEL * self.level if self.role == "healer" else 0.0


@dataclass(frozen=True)
class Forecast:
    """How a fight in a room will go."""

    #: the least share of HP the one in front is left with, beginning whole (below 0: it dies)
    low: float
    verdict: Verdict
    #: monsters at once, seconds for one, for the room with the rests; whether that is done before the first is back
    together: float
    kill_s: float
    clear_s: float
    clears: bool
    #: fights the facts of which are in it
    fights: int = 0

    def line(self) -> str:
        return f"{self.verdict.name.lower()}, HP down to {max(self.low, 0):.0%}, {self.together:.1f} at once, " \
               f"{self.kill_s:.0f} s each, clear in {self.clear_s:.0f} s" + ("" if self.clears else " (they are back before)")


@dataclass
class Fight:
    """What happened from the first blow to the last."""

    room: int
    began: float
    max_hp: float = 0.0
    hp: float = 0.0
    low: float = 1.0
    taken: float = 0.0
    healed: float = 0.0
    ended: float = 0.0
    #: the share of HP it began with
    start: float = 1.0
    #: monster -> (template id, share of its HP left); those that died
    mobs: dict[int, tuple[int, float]] = field(default_factory=dict)
    dead: set[int] = field(default_factory=set)
    #: seconds times monsters on the team, the most of them at once
    mob_s: float = 0.0
    together: int = 0
    #: the character fled, or died
    lost: bool = False
    _last: float = 0.0
    _samples: deque = field(default_factory=lambda: deque(maxlen=64))

    def note(self, now: float, hp: float, max_hp: float, mobs: dict[int, tuple[int, float]], dead: set[int] = frozenset()) -> None:
        """
        The state of the fight now: HP of the one in front, the living monsters in it (id -> template id, share of HP)
        and those that died.
        """
        if self._last:
            dt = min(now - self._last, 2.0)
            self.mob_s += dt * len(mobs)
            change = hp - self.hp
            if change < 0:
                self.taken -= change
            else:
                self.healed += change
        else:
            self.start = hp / max(max_hp, 1.0)
        self._last, self.hp, self.max_hp, self.ended = now, hp, max(max_hp, 1.0), now
        self.low = min(self.low, hp / self.max_hp)
        self.mobs.update(mobs)
        self.dead |= dead & self.mobs.keys()
        self.together = max(self.together, len(mobs))
        self._samples.append((now, self.taken, self.healed))

    @property
    def seconds(self) -> float:
        return max(self.ended - self.began, 0.1)

    @property
    def alive(self) -> dict[int, tuple[int, float]]:
        return {m: v for m, v in self.mobs.items() if m not in self.dead}

    def damage(self) -> float:
        """The HP the team took off the monsters."""
        return sum(kind.hp * (1.0 if m in self.dead else 1.0 - left) for m, (npc, left) in self.mobs.items()
                   if (kind := mob(npc)) is not None)

    def lately(self) -> tuple[float, float]:
        """HP lost and healed a second in the last seconds."""
        now, taken, healed = self._samples[-1] if self._samples else (0.0, 0.0, 0.0)
        first = next((s for s in self._samples if now - s[0] <= LATELY_S), (now, taken, healed))
        dt = max(now - first[0], 1.0)
        return (taken - first[1]) / dt, (healed - first[2]) / dt


def _upper(values) -> float:
    """The mean of the upper half: what to be ready for."""
    kept = sorted(values)
    return sum(kept[len(kept) // 2:]) / len(kept[len(kept) // 2:])


def _lowest(hp: float, max_hp: float, blows: list[float], times: list[float], heal: float) -> tuple[float, float]:
    """
    (least share of HP, seconds) when the monsters - what each takes a second, how long each stands - die one after the
    other, the heals coming below ``HEALED_FROM`` only.
    """
    low, over = hp, 0.0
    late = 0.0
    for i in range(len(times)):
        rate = sum(blows[i:])
        until = min(times[i], max(hp - HEALED_FROM * max_hp, 0.0) / max(rate, 0.1)) if heal else times[i]
        hp -= rate * until
        if until < times[i]:
            late = max(late, min(heal, rate) * HEAL_LATE_S)
            hp = min(hp - (rate - heal) * (times[i] - until), max(hp, HEALED_FROM * max_hp))
        low = min(low, hp - late)
        over += times[i]
    return low / max(max_hp, 1.0), over


class Comfort:
    """What one character has learnt of its fights, and the forecasts from it."""

    def __init__(self, risk: float = 0.5):
        self.risk = risk
        shift = (risk - 0.5) * 2 * RISK
        self.comfortable, self.hard = COMFORTABLE - shift, HARD - shift
        #: the team it was -> how its fights differed from the formula: (damage dealt, taken, healed a second)
        self._facts: dict[tuple, deque] = {}
        #: room -> how many monsters came at once
        self._came: dict[int, deque] = {}
        #: (team, room) -> (how low the HP went, the share of HP the potions gave) in each fight there, begun whole
        self._lows: dict[tuple, deque] = {}
        #: the one in front has no healing potion left: what the potions gave in the earlier fights will be missing
        self.dry = False
        #: room -> fights lost there (a death, a flight)
        self.lost: dict[int, int] = {}

    # -- before a fight --------------------------------------------------------------------------------------------

    @staticmethod
    def key(team: list[Member]) -> tuple:
        return tuple(sorted((m.object_id, m.role) for m in team))

    def _known(self, team: list[Member]) -> tuple[float, float, float, int]:
        """(damage, hurt, heal a second, fights): what the facts make of the formula."""
        facts = self._facts.get(self.key(team), ())
        n = len(facts)
        prior = sum(m.heals for m in team)
        if not n:
            return 1.0, 1.0, prior, 0
        w = n / (n + DOUBT)
        dealt, hurt = (sum(f[i] for f in facts) / n for i in range(2))
        heal = max(prior, _upper([f[2] for f in facts])) if prior else 0.0  # what a potion gave is no healer
        return 1 + w * (dealt - 1), 1 + w * (hurt - 1), prior + w * (heal - prior), n

    def together(self, room: Room) -> float:
        """How many monsters come at once: one, and some of the others."""
        mobs = room.mobs
        n = max(room.count, 1)
        wild = sum(c for m, c in mobs if m.aggro)
        prior = 1 + JOINS_AGGRESSIVE * max(wild - wild / n, 0) + JOINS_KIND * max(n - wild - 1, 0)
        came = self._came.get(room.id, ())
        w = len(came) / (len(came) + DOUBT)
        return prior + w * (_upper(came) - prior) if came else prior

    def forecast(self, room: Room, team: list[Member]) -> Forecast:
        """How the team will do in a room: ``team[0]`` is the one the monsters are on."""
        front, mobs, n = team[0], room.mobs, max(room.count, 1)
        dealt, hurt, heal, fights = self._known(team)
        kill_s = sum(c * m.hp / max(sum(t.hurts(m) for t in team) * dealt, 0.1) for m, c in mobs) / n
        blow = sum(c * front.takes(m) for m, c in mobs) / n * hurt
        together = min(self.together(room), n)
        whole = int(together)
        # two and a half monsters are two and one that hits half as hard
        blows = [blow] * whole + ([blow * (together - whole)] if together - whole > 0.05 else [])
        low, _ = _lowest(front.max_hp, front.max_hp, blows[::-1], [kill_s * b / max(blow, 0.1) for b in blows[::-1]], heal)
        lows = self._lows.get((self.key(team), room.id))
        if lows:  # what it was like in this very room says more than the formula: the worse half of it
            worst = sorted(low - drunk * self.dry for low, drunk in lows)[:(len(lows) + 1) // 2]
            low += len(lows) / (len(lows) + DOUBT / 2) * (sum(worst) / len(worst) - low)
        if self.lost.get(room.id):
            verdict = Verdict.DANGEROUS
        else:
            verdict = Verdict.COMFORTABLE if low >= self.comfortable else Verdict.HARD if low >= self.hard else Verdict.DANGEROUS
            if verdict == Verdict.COMFORTABLE and together + BAD_LUCK < n:
                # comfortable is a room where also a bad moment is no danger
                unlucky = blows + [blow] * BAD_LUCK
                worst, _ = _lowest(front.max_hp, front.max_hp, unlucky[::-1],
                                   [kill_s * b / max(blow, 0.1) for b in unlucky[::-1]], heal)
                if worst < 0:
                    verdict = Verdict.HARD
            if verdict == Verdict.HARD and self.dry and not heal and together + WORSE_LUCK <= n:
                unlucky = blows + [blow] * WORSE_LUCK
                if _lowest(front.max_hp, front.max_hp, unlucky[::-1], [kill_s * b / max(blow, 0.1) for b in unlucky[::-1]], 0.0)[0] < 0:
                    verdict = Verdict.DANGEROUS
        # it rests when a fight has taken it below the line, not after each
        rests = n / together * max(1.0 - low, 0.0) * REST_S
        clear_s = n * (kill_s + BETWEEN_S) + rests
        return Forecast(low, verdict, together, kill_s, clear_s, clear_s <= room.respawn_s[0], fights)

    # -- in it -----------------------------------------------------------------------------------------------------

    def outlook(self, fight: Fight, team: list[Member], more: float = 0.0, lost: float = 0.0,
                extra: float = 0.0) -> tuple[float, float]:
        """
        How low the HP will get if the fight goes on, and in how many seconds it is over. ``more``: monsters that will
        join; ``lost``: HP that is gone before (a run with them behind); ``extra``: HP a second a potion gives. What the
        last seconds took counts when the formula says too little.
        """
        dealt, hurt, heal, _ = self._known(team)
        heal += extra
        alive = [(m, left) for npc, left in fight.alive.values() if (m := mob(npc)) is not None]
        if not alive:
            return fight.hp / max(fight.max_hp, 1.0), 0.0
        times = [m.hp * left / max(sum(t.hurts(m) for t in team) * dealt, 0.1) for m, left in alive]
        blows = [team[0].takes(m) * hurt for m, _ in alive]
        times += [sum(times) / len(times)] * round(more)
        blows += [sum(blows) / len(blows)] * round(more)
        taken, _ = fight.lately()
        worse = max(taken / max(sum(blows[:len(alive)]), 0.1), 1.0)  # what this fight shows, when it is worse
        order = sorted(range(len(times)), key=times.__getitem__)
        return _lowest(fight.hp - lost, fight.max_hp, [blows[i] * worse for i in order], [times[i] for i in order], heal)

    # -- after it --------------------------------------------------------------------------------------------------

    def learn(self, fight: Fight, team: list[Member]) -> None:
        """Take over what a fight showed. One without a kill and shorter than a few blows tells nothing."""
        if fight.lost:
            self.lost[fight.room] = self.lost.get(fight.room, 0) + 1
        dealt = fight.damage()
        if dealt <= 0 or fight.seconds < 4.0:
            return
        kinds = [m for npc, _ in fight.mobs.values() if (m := mob(npc)) is not None]
        power = sum(sum(t.hurts(m) for t in team) for m in kinds) / len(kinds)
        blow = sum(team[0].takes(m) for m in kinds) / len(kinds)
        self._facts.setdefault(self.key(team), deque(maxlen=KEPT)).append((
            min(max(dealt / fight.seconds / max(power, 0.1), LEAST), MOST),
            min(max(fight.taken / max(blow * fight.mob_s, 1.0), LEAST), MOST), fight.healed / fight.seconds))
        self._came.setdefault(fight.room, deque(maxlen=KEPT)).append(fight.together)
        if fight.dead:
            self._lows.setdefault((self.key(team), fight.room), deque(maxlen=KEPT)).append(
                (fight.low + 1.0 - fight.start, 0.0 if any(m.heals for m in team) else fight.healed / max(fight.max_hp, 1.0)))

    def forgive(self, room: int) -> None:
        """Stronger now (a level, another team): a room lost once may be tried again."""
        self.lost.pop(room, None)

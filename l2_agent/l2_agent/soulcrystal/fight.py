"""
What a special ability does in a fight, against monsters and against players: two different things. Against a monster counts the
damage over a long hunt, against a player what a short fight turns on: blows that hit somebody quick, critical ones, speed, who is
held or stunned, how much one can take.

Both are told as the share of attack that would do as much, so that an ability can be weighed like a stronger weapon. The server's
formulas: a blow hits with (80 + 2 x (accuracy - evasion)) %, 20 to 98; a critical one does twice the damage and what the ability
adds; magic goes with the root of the magic attack; the +5 % against players count against players only.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

from .rules import Ability, Proc

#: the damage a player takes is worth this share of what it deals: on a hunt, in a fight with a player
DEFENCE_PVE, DEFENCE_PVP = 0.4, 0.8
#: so many seconds one fight takes
FIGHT_PVE, FIGHT_PVP = 20.0, 25.0
#: the estimates of a typical opponent: of the players so many are mystics, so many fight at arm's length
MYSTICS, MELEE = 0.35, 0.5
#: how often a condition of an ability holds: under 60 % of the HP; behind the target without and with a dagger
LOW_HP_PVE, LOW_HP_PVP = 0.25, 0.55
BEHIND_PVE, BEHIND_PVP, DAGGER_BEHIND = 0.1, 0.15, 0.45
#: the skills of a dagger (Deadly Blow...): so many land a second (an estimate), their power at 50, and what the server makes of
#: the critical damage an ability adds: six times as much as in a common blow (``Formulas.calcBlowDamage``)
DAGGER_BLOWS, BLOW_POWER, BLOW_ADDS = 0.15, 1600.0, 6.1
#: a pole strikes so many at once, in a fight with players fewer stand together
POLE_PVE, POLE_PVP = 3.0, 1.5
#: nobody stands longer than this share of a fight, it breaks off or the other resists
HELD_MOST = 0.6
#: of the HP of a player this much is not CP, which no ability raises
HP_OF_ALL = 0.6
#: the share of a mystic's hunt it casts, the rest it sits for the MP
CASTS = 0.6
#: what an opponent held or silenced cannot do: a stunned one nothing, a rooted one of arm's length not hit
OUT = {"stun": 1.0, "paralyze": 1.0, "root": MELEE, "silence": MYSTICS, "slow": 0.25 * MELEE}


@dataclass(frozen=True)
class Fighter:
    """The numbers of one character as its window shows them; the defaults: a fighter at 50 without buffs."""

    mage: bool = False
    dagger: bool = False
    pole: bool = False
    p_atk: float = 500.0
    m_atk: float = 300.0
    #: blows and spells a second
    blows: float = 0.9
    spells: float = 0.35
    #: critical blows, a share of all
    crit: float = 0.08
    #: accuracy over the evasion of a monster of its level, and of another player
    over_monster: float = 0.0
    over_player: float = -4.0
    #: what hits it: (80 + 2 x this) %
    hit_by: float = 0.0
    hp: float = 3000.0


@dataclass(frozen=True)
class Gain:
    """As much attack more, as a share: 0.1 is a weapon with a tenth more."""

    pve: float
    pvp: float


def _hit(over: float) -> float:
    return min(max(0.8 + 0.02 * over, 0.2), 0.98)


def _ln(x: float) -> float:
    return math.log(max(x, 0.05))


class SaFight:
    """One character's fights with and without an ability."""

    def __init__(self, me: Fighter):
        self.me = me

    def gain(self, ability: Ability) -> Gain:
        return Gain(self._one(ability, False), self._one(ability, True))

    def _one(self, ability: Ability, players: bool) -> float:
        change = self._sum(ability.stats, players)
        offence, defence = self._offence(change, players), self._defence(change, players)
        for proc in ability.procs:
            more, safer = self._proc(proc, players, change)
            offence, defence = offence + more, defence + safer
        return math.exp(offence + (DEFENCE_PVP if players else DEFENCE_PVE) * defence) - 1.0

    def _sum(self, stats: Iterable[tuple[str, str, float, str]], players: bool) -> dict[str, float]:
        """Stat -> what is added, ``*stat`` -> the factor; the ones on a condition by how often it holds."""
        out: dict[str, float] = {}
        for stat, op, value, when in stats:
            if when.startswith("hp"):
                holds = LOW_HP_PVP if players else LOW_HP_PVE
            elif when:
                holds = DAGGER_BEHIND if self.me.dagger else BEHIND_PVP if players else BEHIND_PVE
            else:
                holds = 1.0
            if op == "add":
                out[stat] = out.get(stat, 0.0) + value * holds
            else:
                out["*" + stat] = out.get("*" + stat, 1.0) * (1.0 + (value - 1.0) * holds)
        return out

    # -- what it deals -------------------------------------------------------------------------------------------------

    def _crit(self, change: dict[str, float]) -> float:
        rate = (self.me.crit + change.get("critRate", 0.0) / 1000.0) * change.get("*critRate", 1.0) * change.get("*critRatePos", 1.0)
        return min(rate, 0.5)

    def _blow(self, change: dict[str, float], over: float) -> float:
        """The damage of blows a second, in units of attack."""
        me, crit = self.me, self._crit(change)
        attack = 2.0 * (me.p_atk + change.get("pAtk", 0.0))  # with a soulshot
        each = (1.0 - crit) * attack + crit * (2.0 * attack + change.get("critDmgAdd", 0.0))
        common = _hit(over + change.get("accCombat", 0.0)) * change.get("*pAtkSpd", 1.0) * each
        if not me.dagger:
            return common
        return common + DAGGER_BLOWS / max(me.blows, 0.1) * (BLOW_POWER + 0.73 * attack + BLOW_ADDS * change.get("critDmgAdd", 0.0))

    def _offence(self, change: dict[str, float], players: bool) -> float:
        me = self.me
        if me.mage:
            damage = 0.5 * _ln(1.0 + change.get("mAtk", 0.0) / max(me.m_atk, 1.0))
            speed, mp = change.get("*mAtkSpd", 1.0), change.get("*maxMp", 1.0)
            if players:  # the fight is over before the MP is
                more = damage + _ln(speed) + 0.15 * _ln(mp)
            else:  # a kill is some spells and the rest after them
                dearer = change.get("*magicalMpConsumeRate", 1.0)
                rests = dearer / (math.exp(damage) * (1.0 + 0.3 * (mp - 1.0)) * (1.0 + 0.05 * change.get("regMp", 0.0)))
                more = -_ln(CASTS / (speed * math.exp(damage)) + (1.0 - CASTS) * rests)
            return more + (_ln(change.get("*pvpMagicalDmg", 1.0)) if players else 0.0)
        over = me.over_player if players else me.over_monster
        more = _ln(self._blow(change, over) / self._blow({}, over))
        if players:
            return more + _ln(change.get("*pvpPhysDmg", 1.0))
        return more + 0.05 * _ln(change.get("*maxMp", 1.0)) + 0.05 * (1.0 - change.get("*soulshots", 1.0))

    # -- what it takes -------------------------------------------------------------------------------------------------

    def _defence(self, change: dict[str, float], players: bool) -> float:
        me, share = self.me, HP_OF_ALL if players else 1.0
        blows = 1.0 - MYSTICS if players else 0.9
        now, then = _hit(me.hit_by), _hit(me.hit_by - change.get("rEvas", 0.0))
        safer = _ln(1.0 + share * (change.get("*maxHp", 1.0) - 1.0)) + blows * -_ln(then / now)
        return safer + (0.01 if players else 0.03) * (change.get("regHp", 0.0) + change.get("absorbDam", 0.0))

    # -- what it casts -------------------------------------------------------------------------------------------------

    def _proc(self, p: Proc, players: bool, change: dict[str, float]) -> tuple[float, float]:
        """(what it adds to the damage, how much safer it makes)."""
        me, lasts = self.me, FIGHT_PVP if players else FIGHT_PVE
        over = me.over_player if players else me.over_monster
        if p.when == "crit":
            tries = 0.0 if me.mage else lasts * me.blows * _hit(over) * self._crit(change)
            tries *= (POLE_PVP if players else POLE_PVE) if me.pole else 1.0
        else:  # a fighter's spells are few
            tries = lasts * (me.spells if me.mage else 0.03)
            if p.kind == "blessing":  # only with a spell of the good kind, a few of all
                tries *= 0.2
        works = tries * p.chance * (p.lands if p.kind not in ("blast", "blessing", "cost") else 1.0)
        if p.kind in OUT:
            # one that is held cannot be held again meanwhile; a monster rarely casts, a boss is not held at all
            held = min((1.0 - math.exp(-works)) * min(p.seconds, lasts / 2) / lasts * (1.0 + works / 4), HELD_MOST)
            share = OUT[p.kind] if players else {"silence": 0.1, "root": 0.6, "slow": 0.1}.get(p.kind, 0.9)
            free = 0.3 * held if players and p.kind in ("stun", "paralyze") else 0.0  # blows at one that does not move
            return free, -_ln(1.0 - held * share)
        if p.kind == "dot":
            on = (1.0 - math.exp(-works)) * min(p.seconds, lasts / 2)
            return _ln(1.0 + on * p.power / max(self._dealt(players) * lasts, 1.0)), 0.0
        if p.kind == "blast":
            return 0.08 * min(works, 3.0) / 3.0, 0.02 * min(works, 3.0)
        if p.kind == "curse":
            return 0.0, 0.12 * (1.0 - math.exp(-works))
        if p.kind == "blessing":
            lasting = 1.0 - math.exp(-3.0 * works)  # it stays on for the next fights
            own = self._sum(p.stats, players)
            return lasting * self._offence(own, players), lasting * self._defence(own, players) + 0.02 * lasting
        return 0.0, -0.01 * works  # the price of Critical Anger

    def _dealt(self, players: bool) -> float:
        """About the HP it takes off in a second: a fight is over when as much as its own HP is."""
        return self.me.hp / (FIGHT_PVP if players else FIGHT_PVE)

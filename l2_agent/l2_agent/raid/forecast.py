"""
Whether a party can take a raid boss: how long the fight lasts, what the boss and its guards do to the one in front
meanwhile, and what the healers, the potions and its own HP hold against it. The blows are the server's formulas
(:mod:`..tactics.facts.party`), set right by one measured trip: nine of level 28 against Greyclaw Kutus, 2026-12-31, 848 s,
22,100 damage to the tank. For other levels and bosses the numbers are still estimates.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from ..rooms.table import Mob
from ..tactics.facts.party import Fighter, PartyProfile
from ..tactics.view import guess
from .book import GUARD_BACK_S, Boss

#: a healing potion gives so much HP a second while it works (Healing Potion, Greater Healing Potion); drunk one after
#: the other it works this share of the time
POTION, GREATER_POTION, DRINKS = 24.0, 50.0, 0.8
#: of the damage of the formula this much is done; a point of MP heals this much more than the formula says (measured)
DEALT, HEALED = 0.8, 1.2
#: the formula's P. Atk. is that of level 46-51 in C grade; below it is less by the level (measured: 0.57 at level 28)
GEARED = 48.0
#: accuracy above the level (measured 31-36), what the server makes of it, and the share of hits the formula knows already
ACCURACY, LEAST_HIT, MOST_HIT, COMMON_HIT = 34.0, 0.2, 0.98, 0.95
#: ... and of the boss's blows this much comes through a shield (measured)
BLOCKED = 0.82
#: MP a healer gets back a second while it stands (measured at level 28)
MP_BACK = 1.5
#: the guards die one after the other: on average so much of them hits
GUARDS_HIT = 0.6
#: the other monsters around that attack on sight: a killed one is back after so long (the spawns by Zombie Lord Crowl), and
#: how much of the HP of the dungeons' monsters of its level it has
STRANGER_BACK_S, STRANGER_HP = 30.0, 0.4
#: the one in front may lose this share of its HP over the fight
OWN_HP = 0.5
#: a trip is counted on only when the damage is at most this share of what we hold (2026-12-31: won at 0.85; at 0.99
#: Princess Molrang had 22 % of her HP left when the healers were dry: such a one takes a second try)
SAFE = 1.0


@dataclass(frozen=True)
class RaidForecast:
    """The fight of a party with a boss."""

    #: seconds for the guards, once, and for the whole fight; ``inf``: we do not hurt it
    guards_s: float
    fight_s: float
    #: what the one in front takes, and what we have against it
    damage: float
    pool: float

    @property
    def strain(self) -> float:
        """Damage for each point we hold: 1.0 is the edge."""
        return self.damage / self.pool if self.pool > 0 else float("inf")

    @property
    def fits(self) -> bool:
        return self.fight_s < float("inf") and self.strain <= SAFE

    @classmethod
    def of(cls, party: PartyProfile, boss: Boss, potion: float = POTION, strangers: int = 0,
           left: float = 1.0) -> RaidForecast:
        """``strangers``: so many other monsters around the boss attack on sight; ``left``: of the HP of the boss."""
        front = tank(party)
        speed = lambda m: sum(f.single(m)[0] * _lands(f, m) for f in party.fighters) * DEALT
        rates = [speed(m) for m in (boss.kind, *(g for g, _ in boss.guards))]
        if front is None or min(rates) <= 0:
            return cls(float("inf"), float("inf"), float("inf"), 0.0)
        guards = sum(m.hp * n / speed(m) for m, n in boss.guards)
        alone = boss.kind.hp * left / speed(boss.kind)
        waves = 1 + int((guards + alone) // GUARD_BACK_S) if guards else 0
        fight = guards * waves + alone
        me = front.member
        around, spent = 0.0, 0.0
        if strangers:  # killed one after the other, back again and again: that much longer is the fight
            wild = guess(boss.level)
            wild = replace(wild, hp=round(wild.hp * STRANGER_HP))
            spent = strangers * wild.hp / max(speed(wild), 1e-6)
            fight *= 1 + spent / STRANGER_BACK_S
            around = strangers * me.takes(wild) * GUARDS_HIT * spent / (spent + STRANGER_BACK_S)
        damage = me.takes(boss.kind) * BLOCKED * fight + sum(me.takes(m) * n for m, n in boss.guards) * guards * GUARDS_HIT * waves
        damage += around * fight
        healers = [f for f in party.fighters if f.healer]
        healed = sum((f.max_mp + MP_BACK * fight) * f.heal[1] for f in healers) * HEALED
        return cls(guards, fight, damage, healed + me.max_hp * OWN_HP + potion * DRINKS * fight)


def _lands(f: Fighter, m: Mob) -> float:
    """What is left of a fighter's damage by its gear and the evasion of the monster; spells do not miss."""
    if f.casts:
        return 1.0
    level = f.member.level
    hit = 0.8 + 0.02 * (level + ACCURACY - m.evasion) if m.evasion else COMMON_HIT
    return min(level / GEARED, 1.0) * min(max(hit, LEAST_HIT), MOST_HIT) / COMMON_HIT


def tank(party: PartyProfile) -> Fighter | None:
    """Who stands in front: the sturdiest tank, without one the sturdiest fighter."""
    able = [f for f in party.fighters if f.tank] or [f for f in party.fighters if f.sturdy]
    return max(able, key=lambda f: (f.member.max_hp * f.member.pdef, -f.object_id), default=None)

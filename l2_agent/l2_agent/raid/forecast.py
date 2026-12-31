"""
Whether a party can take a raid boss: how long the fight lasts, what the boss and its guards do to the one in front
meanwhile, and what the healers, the potions and its own HP hold against it. The blows are the server's formulas
(:mod:`..tactics.facts.party`); how the time goes is an estimate until trips have been measured.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..tactics.facts.party import Fighter, PartyProfile
from .book import GUARD_BACK_S, Boss

#: a healing potion gives so much HP a second while it works (Healing Potion, Greater Healing Potion); drunk one after
#: the other it works this share of the time
POTION, GREATER_POTION, DRINKS = 24.0, 50.0, 0.8
#: of the damage of the formula this much is done, of the heals this much reaches
DEALT, HEALED = 0.9, 0.9
#: MP a healer gets back a second while it stands (level 25, counted from the server's regeneration)
MP_BACK = 1.3
#: the guards die one after the other: on average so much of them hits
GUARDS_HIT = 0.6
#: the one in front may lose this share of its HP over the fight
OWN_HP = 0.5
#: a trip is counted on only when the damage is at most this share of what we hold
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
    def of(cls, party: PartyProfile, boss: Boss, potion: float = POTION) -> RaidForecast:
        front = tank(party)
        speed = lambda m: sum(f.single(m)[0] for f in party.fighters) * DEALT
        rates = [speed(m) for m in (boss.kind, *(g for g, _ in boss.guards))]
        if front is None or min(rates) <= 0:
            return cls(float("inf"), float("inf"), float("inf"), 0.0)
        guards = sum(m.hp * n / speed(m) for m, n in boss.guards)
        alone = boss.kind.hp / speed(boss.kind)
        waves = 1 + int((guards + alone) // GUARD_BACK_S) if guards else 0
        fight = guards * waves + alone
        me = front.member
        damage = me.takes(boss.kind) * fight + sum(me.takes(m) * n for m, n in boss.guards) * guards * GUARDS_HIT * waves
        healers = [f for f in party.fighters if f.healer]
        healed = sum((f.max_mp + MP_BACK * fight) * f.heal[1] for f in healers) * HEALED
        return cls(guards, fight, damage, healed + me.max_hp * OWN_HP + potion * DRINKS * fight)


def tank(party: PartyProfile) -> Fighter | None:
    """Who stands in front: the sturdiest tank, without one the sturdiest fighter."""
    able = [f for f in party.fighters if f.tank] or [f for f in party.fighters if f.sturdy]
    return max(able, key=lambda f: (f.member.max_hp * f.member.pdef, -f.object_id), default=None)

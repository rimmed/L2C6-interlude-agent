"""
What a special ability is worth to one player: how much it does for his fights (:mod:`.fight`), those with monsters and those with
players by what he lives for, in the adena such strength costs.

Nobody is without the fights with players: even who never starts one is attacked, so that share is never nothing.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable

from ..enchant.choice import lasts
from ..regions import DAGGER, POLE, weapon_kind
from .fight import Fighter, Gain, SaFight
from .rules import Ability

#: the share of the fights with players: everybody's, by the motive, by traits; more while the clan is at war (estimates)
PVP_BASE, PVP_MOTIVE, PVP_RISK, PVP_STATUS, PVP_ROUGH, PVP_WAR = 0.1, 0.45, 0.08, 0.04, 0.08, 0.15
#: what an ability does is there beside the best weapon the level allows, when no adena buys a stronger one: that much dearer
#: than the same strength in a better weapon is it to who lives for monsters, and to who lives for fights with players (estimates)
EDGE, EDGE_PVP = 10.0, 15.0
#: twice as strong a weapon costs 2 to the power of this as much (:data:`~l2_agent.enchant.worth.STEEP_FIGHTER`)
STEEP = 1.6
#: players go by what they heard and like as well: so far to either side
TASTE = 0.15
#: an ability that does less than this nobody pays a smith for
LEAST = 0.015


def fighter_of(char, mage: bool, row) -> Fighter:
    """The numbers of the character's window; what is missing is that of a usual one of its level."""
    def of(name: str, other: float) -> float:
        return float(getattr(char, name, 0) or other)

    level, kind = int(char.level), weapon_kind(row) if row is not None else ""
    even = level + 33.0  # the accuracy and the evasion of a monster of the level, and of a player of 30 DEX
    accuracy, evasion = of("accuracy", even), of("evasion", even)
    return Fighter(mage, kind == DAGGER, kind == POLE, of("p_atk", 10.0 * level), of("m_atk", 6.0 * level),
                   of("p_atk_spd", 420.0) / 470.0, of("m_atk_spd", 330.0) / 900.0, min(of("critical", 80.0) / 1000.0, 0.5),
                   accuracy - even, accuracy - even - 4.0, even - evasion, of("max_hp", 60.0 * level))


class SaWorth:
    """One character's judgement of abilities. ``value``: what an item is worth between players; ``war``: its clan has one."""

    def __init__(self, session, rater, persona, value: Callable[[int], float], seed: str = "", war: Callable[[], bool] = lambda: False):
        self.session = session
        self.rater = rater
        self.persona = persona
        self.value = value
        self.seed = seed
        self.war = war

    def pvp_share(self) -> float:
        """How much of its fights it reckons with players, 0-1."""
        p = self.persona
        share = PVP_BASE + PVP_MOTIVE * p.pvp + PVP_RISK * p.risk + PVP_STATUS * p.status + PVP_ROUGH * (1.0 - p.agreeableness)
        return min(share + (PVP_WAR if self.war() else 0.0), 0.95)

    def _liked(self, name: str) -> float:
        digest = hashlib.blake2b(f"sa/{self.seed}/{name}".encode(), digest_size=2).digest()
        return 1.0 + TASTE * (int.from_bytes(digest, "little") / 0x7FFF - 1.0)

    def gains(self, ability: Ability, row) -> Gain:
        """What it does for the fights, with monsters and with players."""
        return SaFight(fighter_of(self.session.char, self.rater.mage, row)).gain(ability)

    def gain(self, ability: Ability, row) -> float:
        """The share of attack it is worth to this player; ``row``: of the weapon."""
        gain, share = self.gains(ability, row), self.pvp_share()
        both = (1.0 - share) * gain.pve + share * gain.pvp
        return both * self._liked(ability.name) if both > 0.0 else both

    def worth(self, ability: Ability, row) -> float:
        """The adena it is worth to this player on the weapon of ``row``, 0: nothing."""
        gain = self.gain(ability, row)
        if gain < LEAST:
            return 0.0
        share, p = self.pvp_share(), self.persona
        edge = EDGE + (EDGE_PVP - EDGE) * share
        strength = (1.0 + gain) ** STEEP - 1.0
        likes = 0.6 + 0.7 * max(p.progress, p.pvp) + 0.5 * p.status
        return self.value(ability.weapon) * strength * edge * lasts(int(self.session.char.level), row) * likes

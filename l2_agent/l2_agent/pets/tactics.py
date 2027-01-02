"""
What a pet does in a fight: it goes for the monster its owner fights, and uses its skills. The combat model learned with servitors and
knows no skill of a pet, so these are rules; its own order to attack may come as well and does no harm.
"""

from __future__ import annotations

from .care import PetCare
from .control import PetControl

GUARD, HEAL = 1004, 1006
#: it may still come back to its target after such a break between two blows, and needs so long to walk there
BETWEEN_S, COMES_S = 3.0, 5.0
#: a careful owner sends it only when the monster is this near or hits already; above this risk it goes at once
NEAR, DARING = 400.0, 0.5
#: under this share of its HP it heals or shields itself; a skill without a wait of its own is used again after this long
HURT, IN_NEED, SKILL_EVERY_S = 0.6, 0.35, 3.0
#: it keeps this share of its MP when it can heal itself
MP_KEPT = 0.3


class PetTactics:
    """The pet of one character in a fight. ``risk``: how daring its owner is."""

    def __init__(self, control: PetControl, care: PetCare, risk: float = 0.5):
        self.control = control
        self.care = care
        self.risk = risk
        self._sent: tuple[int, float] = (0, 0.0)
        self._used: dict[int, float] = {}

    def tick(self, now: float) -> None:
        """One look at the fight."""
        control, world = self.control, self.control.session.world
        if not control.obeys:
            return
        if self.care.held_back():
            if self._sent[0]:
                control.stop()
                control.follow(True)
                self._sent = (0, 0.0)
            self._helps(now)
            return
        control.follow(True)
        if self._helps(now) or not world.target_alive() or not self._worth(world.char.radar.entries[world.target_id], now):
            return
        if self._idle(world.target_id, now):
            control.attack(world.target_id)
            self._sent = (world.target_id, now)
        elif now - self._sent[1] >= BETWEEN_S:
            self._strikes(now)

    def _worth(self, mob: dict, now: float) -> bool:
        """Whether it goes for this one now: the character may only be looking at it."""
        if self.risk > DARING or mob.get("attacking_me_until", 0.0) > now:
            return True
        return self.control.session.world.distance_to(mob["x"], mob["y"]) <= NEAR

    def _idle(self, mob: int, now: float) -> bool:
        pet = self.control.pet
        if pet.get("target_id") == mob and now < max(pet.get("attacking_until", 0.0) + BETWEEN_S, pet.get("casting_until", 0.0)):
            return False
        return self._sent[0] != mob or now - self._sent[1] > COMES_S

    def _ready(self, skill, now: float) -> bool:
        return now - self._used.get(skill.skill_id, -1e9) >= max(skill.reuse_s, SKILL_EVERY_S) \
            and now >= self.control.pet.get("casting_until", 0.0)

    def _mana(self) -> float:
        pet = self.control.pet
        return pet.get("cur_mp", 0) / pet["max_mp"] if pet.get("max_mp") else 0.0

    def _helps(self, now: float) -> bool:
        kind, health = self.control.kind, self.care.health
        for skill in kind.skills if kind else ():
            need = HURT if skill.action == HEAL else IN_NEED
            if skill.helps and health < need and self._ready(skill, now) and self._mana() > 0.05:
                self.control.skill(skill.skill_id)
                self._used[skill.skill_id] = now
                return True
        return False

    def _strikes(self, now: float) -> bool:
        kind = self.control.kind
        skills = kind.skills if kind else ()
        kept = MP_KEPT if any(k.action == HEAL for k in skills) else 0.05
        skill = next((k for k in skills if not k.helps and self._ready(k, now)), None)
        if skill is None or self._mana() <= kept:
            return False
        self._used[skill.skill_id] = now
        return self.control.skill(skill.skill_id)

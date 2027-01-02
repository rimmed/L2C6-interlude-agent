"""
The health of a pet: its owner's healing spell between the fights, potions out of its own bag in them, back to its owner when it gets
low, and a raise when it has died. A dead pet still takes its part of the experience, which is lost then, and after 24 hours it is gone
with its collar and all it carries: so it is raised right after the fight.
"""

from __future__ import annotations

import logging

from l2_client import packets

from .control import PetControl

log = logging.getLogger(__name__)

HEALS, RESURRECTION = (1015, 1011), 1016
#: the best first; the pet gets so many, and its owner keeps so many
POTIONS, ITS_POTIONS, OWNERS_POTIONS = (1539, 1061, 1060), 5, 8
SCROLLS = (737, 9157, 3936)
#: under this share of its HP it drinks, one potion works for 15 s; between the fights its owner heals it up to this
DRINKS, DRINKS_EVERY_S, HEALED, HEAL_EVERY_S = 0.5, 15.0, 0.75, 3.0
#: its owner heals with at least this share of the own MP
HEAL_MP = 0.4
#: it is called back from a fight under this share (the daring, the careful), and sent in again so much above it
RETREATS, AGAIN = (0.15, 0.45), 0.25
#: the scroll takes 15 s and the walk to it a few; so many tries, then much later again
RAISE_S, STARTS_S, TRIES, RAISE_LATER_S = 20.0, 4.0, 3, 120.0


class PetCare:
    """Sees to the HP of the pet of one character. ``risk``: how daring its owner is."""

    def __init__(self, control: PetControl, risk: float = 0.5):
        self.control = control
        self.retreats = RETREATS[1] - (RETREATS[1] - RETREATS[0]) * risk
        self._drank_at = self._healed_at = 0.0
        #: when the raise under way was asked for (0: none is), how many came to nothing, no more before
        self._raising = self._raise_not = 0.0
        self._in_vain = 0
        self._back = False

    @property
    def health(self) -> float:
        pet = self.control.pet or {}
        return pet.get("cur_hp", 0) / pet["max_hp"] if pet.get("max_hp") else 1.0

    def held_back(self) -> bool:
        """Whether it is too weak for a fight now."""
        self._back = self.health < (self.retreats + AGAIN if self._back else self.retreats)
        return self._back

    def drinks(self, now: float) -> bool:
        """A potion in the fight or after it."""
        if self.health >= DRINKS or now - self._drank_at < DRINKS_EVERY_S:
            return False
        if not any(self.control.bag.count(p) and self.control.drink(p) for p in POTIONS):
            return False
        self._drank_at = now
        return True

    def stocks(self) -> bool:
        """In a calm moment: potions into its bag, those its owner can spare."""
        control = self.control
        count = control.session.item_count
        if sum(map(control.bag.count, POTIONS)) or sum(map(count, POTIONS)) <= OWNERS_POTIONS:
            return False
        control.give(next(p for p in POTIONS if count(p)), min(ITS_POTIONS, sum(map(count, POTIONS)) - OWNERS_POTIONS))
        return True

    def heals(self, now: float) -> bool:
        """In a calm moment its owner heals it, one who can."""
        s = self.control.session
        spell = next((h for h in HEALS if self._knows(h)), None)
        if spell is None or self.health >= HEALED or now - self._healed_at < HEAL_EVERY_S or now < s.world.cast_until \
                or s.char.cur_mp < HEAL_MP * max(s.char.max_mp, 1) or s.encoder._cooldown_until.get(spell, 0.0) > now:
            return False
        self._healed_at = now
        self._at_it(packets.build_use_skill(spell))
        return True

    def raises(self, now: float, calm: bool) -> bool:
        """It lies dead: the own spell, else a scroll. ``True`` while its owner is at it."""
        s = self.control.session
        if self._raising:
            waits = RAISE_S if s.world.cast_until > self._raising else STARTS_S
            if now - self._raising < waits and calm:
                return True
            self._raising = 0.0
            self._in_vain += 1
            self._raise_not = now + (0.0 if self._in_vain < TRIES else RAISE_LATER_S)
        if not calm or now < self._raise_not or now < s.world.cast_until or s.world.sitting:
            return False
        scroll = next((i for k in SCROLLS for i in s.items_of(k)), None)
        if self._knows(RESURRECTION) and s.encoder._cooldown_until.get(RESURRECTION, 0.0) <= now:
            self._at_it(packets.build_use_skill(RESURRECTION))
        elif scroll is not None:
            self._at_it(packets.build_use_item(scroll["object_id"]))
        else:
            self._raise_not = now + RAISE_LATER_S
            return False
        log.info("Raises its pet")
        s.journal.write({"kind": "pet_raise", "status": "note", "npc": self.control.pet.get("npc_id"), "level": self.control.pet.get("level")})
        self._raising = now
        return True

    def alive(self) -> None:
        """It stands: the next raise counts from the beginning."""
        self._raising = self._raise_not = 0.0
        self._in_vain = 0

    def _knows(self, skill: int) -> bool:
        return any(k.get("id", k.get("skill_id")) == skill for k in self.control.session.char.skills)

    def _at_it(self, packet: bytes) -> None:
        s = self.control.session
        s.send(packets.build_action(self.control.pet["object_id"], *map(int, s.position)))
        s.send(packet)

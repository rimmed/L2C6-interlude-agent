"""
The player's own healer in a second window: beside a buffer's work (:class:`~l2_agent.buffer.BufferPlay`) and the mana for a
crafter it keeps behind its main character in the hunt and heals it, in the fight as well. It is in no party with it, so it
takes none of the experience. A person at two windows is slower with the second: it answers a wound after a moment.
"""

from __future__ import annotations

from l2_client import packets

from ..craft.mana import RechargePlay
from ..knowledge import Point

HEAL, BATTLE_HEAL, GREATER_HEAL, GREATER_BATTLE_HEAL = 1011, 1015, 1217, 1218
#: under this share of its HP the main character is healed, and under this one with the quick heal
HURT, BADLY = 0.7, 0.45
#: a heal reaches 600; it stands so far behind: near enough to heal, too far for most monsters
REACH, KEEPS = 550.0, 420.0
#: the player notices in the other window
NOTICES_S = (0.6, 2.0)
#: with nothing to heal it sits from the first share of MP on until it has the second
SITS, RESTED = 0.6, 0.95
#: a cast that did not begin is tried again after this long
AGAIN_S = 1.5


class HelperPlay(RechargePlay):
    """The healer's window."""

    GUARDING, HEALING = "guarding", "healing"

    def __init__(self, window, pilot, rng=None):
        super().__init__(window, pilot, rng)
        self._hurt_at: float | None = None
        self._heal_sent = -1e9
        self.heals = 0

    def describe(self) -> dict:
        return {**super().describe(), "heals": self.heals}

    @property
    def ready(self) -> bool:
        """It buffs from where it guards as well."""
        char = self.session.char
        return super().ready or self.state == self.GUARDING and bool(char.max_mp) and char.cur_mp >= 0.4 * char.max_mp

    def _serve(self, now: float, main: Point) -> bool:
        if super()._serve(now, main):
            return True
        lead, him = self.pilot.lead, self.pilot.main
        if self.jumps < lead.jumps or self.trip is not None or lead.town() or him.world.dead:
            self._hurt_at = None
            return False
        skill = self._heal_for(him.char)
        if skill:
            if self._hurt_at is None:
                self._hurt_at = now + self.rng.uniform(*NOTICES_S)
            if now >= self._hurt_at:
                self._heal(now, main, skill)
                return True
        else:
            self._hurt_at = None
        if self.session.distance(main.x, main.y) > KEEPS * 6:
            return False  # behind on the way: the buffer's following
        self._guard(now, main)
        return True

    def _heal_for(self, char) -> int:
        """The heal for the wounds of ``char``, 0: none is due or none is known."""
        hp = char.cur_hp / char.max_hp if char.max_hp else 1.0
        if hp >= HURT or char.cur_hp <= 0:
            return 0
        known = {int(k["id"]) for k in self.session.char.skills}
        quick, slow = (GREATER_BATTLE_HEAL, BATTLE_HEAL), (GREATER_HEAL, HEAL)
        return next((k for k in (*quick, *slow) if k in known), 0) if hp < BADLY else \
            next((k for k in (*slow, *quick) if k in known), 0)

    def _heal(self, now: float, main: Point, skill: int) -> None:
        s = self.session
        self._set(self.HEALING)
        self._sit_at = None
        if s.distance(main.x, main.y) > REACH:
            if self._on_its_feet(now):
                self.walker.go(main, arrive=KEEPS)
                self.walker.step(now)
            return
        self.walker.stop()
        if now < s.world.cast_until or now - self._heal_sent < AGAIN_S or not self._on_its_feet(now):
            return
        target = self.pilot.main.char.object_id
        if s.world.target_id != target:
            x, y, z = s.position
            s.send(packets.build_action(target, int(x), int(y), int(z)))
            s.world.target_id = target
            return
        s.send(packets.build_use_skill(skill))
        self._heal_sent = now
        self.heals += 1

    def _guard(self, now: float, main: Point) -> None:
        s, char = self.session, self.session.char
        self._set(self.GUARDING)
        far = s.distance(main.x, main.y) > KEEPS + 60.0
        mp = char.cur_mp / char.max_mp if char.max_mp else 1.0
        if s.world.sitting:
            if far or mp >= RESTED:
                self._on_its_feet(now)
            return
        if far or self.walker.busy:
            if far:
                self.walker.go(main, arrive=KEEPS - 60.0)
            self.walker.step(now)
        elif mp < SITS:
            self._sit_down(now)

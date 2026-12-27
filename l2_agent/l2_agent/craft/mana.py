"""
Mana for a crafter's work out of a second window: :class:`ManaNeed`, what the work under way still takes, and
:class:`RechargePlay`, the healer beside it that casts Recharge until that is there. The crafter rests meanwhile as it
does without one, and goes on as soon as the MP is enough.
"""

from __future__ import annotations

from dataclasses import dataclass

from l2_client import packets

from ..buffer import CAST_START_S, BufferPlay
from ..knowledge import Point

RECHARGE = 1013
#: by the level of Recharge: the MP it gives, what it costs, the level up to which (and 5 more) it gives all of it
AMOUNT = (49, 52, 57, 60, 66, 70, 73, 77, 81, 86, 90, 94, 98, 102, 104, 106, 108, 110, 113, 115, 116, 118, 120, 122, 124,
          126, 128, 129, 131, 133, 134, 136)
COST = (49, 53, 57, 60, 67, 70, 74, 78, 82, 87, 90, 94, 98, 103, 104, 107, 109, 110, 113, 115, 117, 119, 120, 123, 124,
        127, 128, 130, 132, 133, 135, 137)
MADE_FOR = (28, 30, 33, 35, 38, 40, 42, 44, 46, 48, 50, 52, 54, *range(56, 75))
#: it is cast from this close (400 in the skill)
REACH = 350.0
#: from the start of one to the next: the reuse of the skill, and a moment
AGAIN_S = 12.5
#: after one that did not begin
FAILED_S = 4.0
#: out of MP the healer sits until it has this share of the bar
RESTED = 0.5


@dataclass
class ManaNeed:
    """The MP the work of the main character still takes, from now on."""

    mp: float

    def lacks(self, char) -> float:
        """What ``char`` could take of it now."""
        return max(min(self.mp, char.max_mp or 0) - char.cur_mp, 0.0)


def gives(skill_level: int, target_level: int) -> float:
    """The MP one Recharge of ``skill_level`` gives a character of ``target_level``: a tenth less for each level over."""
    n = min(skill_level, len(AMOUNT)) - 1
    over = target_level - MADE_FOR[n] - 5
    return AMOUNT[n] * min(max(1.0 - 0.1 * over, 0.0), 1.0)


class RechargePlay(BufferPlay):
    """A healer's window: a buffer that gives its main character mana while that one crafts."""

    RECHARGING, RESTING = "recharging", "resting"

    def __init__(self, window, pilot, rng=None):
        super().__init__(window, pilot, rng)
        self._next_at = 0.0
        self._asked: float | None = None
        self.recharges = 0

    def describe(self) -> dict:
        return {**super().describe(), "role": "healer", "recharges": self.recharges}

    @property
    def level(self) -> int:
        """Its level of Recharge, 0: it has not learned it."""
        return next((int(k["level"]) for k in self.session.char.skills if int(k["id"]) == RECHARGE), 0)

    def _serve(self, now: float, main: Point) -> bool:
        need, level = self.pilot.mana, self.level
        if need is None or not level:
            return False
        s, target = self.session, self.pilot.main.char
        one = gives(level, target.level)
        if one <= 0.0:
            return False  # the main character has outgrown it
        if s.distance(main.x, main.y) > REACH:
            if self.jumps < self.pilot.lead.jumps:
                return False  # it jumped: after it first
            self._set(self.RECHARGING)
            self.walker.go(main, arrive=REACH - 150.0)
            self.walker.step(now)
            return True
        self.walker.stop()
        self._cast(now, need.lacks(target) >= one, COST[min(level, len(COST)) - 1])
        return True

    def _cast(self, now: float, wanted: bool, cost: float) -> None:
        s = self.session
        if self._asked is not None:
            if s.world.cast_until > self._asked:
                self.recharges += 1
                self._next_at, self._asked = self._asked + AGAIN_S, None
            elif now - self._asked > CAST_START_S:
                self.failed_casts += 1
                self._targeted = False  # it may have lost the target
                self._next_at, self._asked = now + FAILED_S, None
            return
        if now < s.world.cast_until:
            return
        if s.char.cur_mp < (cost if self.state != self.RESTING else max(s.char.max_mp * RESTED, cost)):
            self._set(self.RESTING)
            self._sit_down(now)
            return
        self._set(self.RECHARGING)
        if not wanted or now < self._next_at or not self._on_its_feet(now):
            return
        if not self._targeted:
            x, y, z = s.position
            s.send(packets.build_action(self.pilot.main.char.object_id, int(x), int(y), int(z)))
            self._targeted = True
            return
        s.send(packets.build_use_skill(RECHARGE))
        self._asked = now

"""
Who of us fights with soulshots: they double a blow, and every forecast of a fight hangs on it. The packet of a blow
says whether it carried one; before the first blows of a member the character goes by its own bag - a party fills up
together. (2026-12-25: every forecast took shots for granted, two without them died six times in 24 minutes.)
"""

from __future__ import annotations

from collections import deque

#: an Attack's hit flag: the hit carried a soulshot
HIT_SOULSHOT = 0x10
#: so many blows tell; the last so many count; fewer shots than this in the bag are as good as none
TELLS, LAST, FEW = 3, 10, 50


class ShotWatch:
    """The soulshots of the character and its party."""

    def __init__(self, session):
        self.session = session
        self._blows: dict[int, deque] = {}

    def blow(self, attack: dict) -> None:
        """A blow of anybody (``packets.parse_attack``)."""
        self._blows.setdefault(attack["attacker_id"], deque(maxlen=LAST)).append(
            any(flags & HIT_SOULSHOT for _, _, flags in attack["hits"]))
        if len(self._blows) > 200:  # the strangers and monsters of a long day
            del self._blows[next(iter(self._blows))]

    def of(self, member: int) -> bool:
        blows = self._blows.get(member, ())
        if len(blows) >= TELLS:
            return sum(blows) * 2 >= len(blows)
        return self._in_the_bag()

    def _in_the_bag(self) -> bool:
        from ..equipment import shot_of  # noqa: PLC0415 (it imports the session, which leads back here)

        shot = shot_of(self.session)
        return shot is None or self.session.item_count(shot) >= FEW

"""
Leave to fight one raid boss. Everywhere else a raid boss and its guards are no targets (2026-12-26: a mage pulled one as
the next monster and died of it twice); a permit opens that boss alone, to a party that came for it, and only while it
fights: it is taken back with the word to retreat.
"""

from __future__ import annotations

import time

from l2_client.tools.data import npc_data

from .book import Boss

#: more levels above the boss: the server turns to stone who attacks it or heals the attackers (raid curse)
CURSE = 8
#: a permit that nobody renews ends by itself
LASTS_S = 20.0


class RaidPermit:
    """What one character may fight of a raid."""

    def __init__(self, session):
        self.session = session
        self._ids: frozenset[int] = frozenset()
        self._until = 0.0

    @classmethod
    def of(cls, session) -> RaidPermit:
        found = getattr(session, "raid_permit", None)
        if not isinstance(found, cls):
            found = session.raid_permit = cls(session)
        return found

    def give(self, boss: Boss, now: float | None = None) -> bool:
        """Leave for this boss from now on, for :data:`LASTS_S`; ``False``: the curse would strike."""
        if (getattr(self.session.char, "level", 0) or 0) > boss.level + CURSE:
            self.end()
            return False
        self._until = (time.time() if now is None else now) + LASTS_S
        self._set(boss.ids)
        return True

    def end(self) -> None:
        self._until = 0.0
        self._set(frozenset())

    def allows(self, npc_id: int | None) -> bool:
        if self._ids and time.time() >= self._until:
            self.end()
        return (npc_id or 0) in self._ids

    def _set(self, ids: frozenset[int]) -> None:
        self._ids = ids
        encoder = getattr(self.session, "encoder", None)
        if encoder is not None:
            encoder.raid_allowed = ids  # else the model does not see them


def forbidden(session, npc_id: int | None) -> bool:
    """Whether a monster is of a raid the character has no leave to fight."""
    return npc_data.is_raid(npc_id or 0) and not RaidPermit.of(session).allows(npc_id)

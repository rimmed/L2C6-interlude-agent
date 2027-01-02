"""
What a servitor and a pet have in common for the one who keeps it: it is called in a calm moment, before a pull and before a way with
monsters on it, and the server loads its shots by itself (:class:`.servitor.ServitorKeeper`, :class:`..pets.keeper.PetKeeper`).
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from l2_client import packets

from ..servitors import BEAST_SHOTS

log = logging.getLogger(__name__)

#: after login the server brings back the one that was out, and refuses a new one meanwhile
LOGIN_S = 8.0
#: the one in front waits this long for the call to begin before a pull; when it does not, not for so long again
HOLDS_S, NOT_AGAIN_S = 4.0, 30.0
#: its shots are asked for again this often while they are not on
SHOTS_EVERY_S = 60.0
#: says the same again at the soonest after so long
TOLD_AGAIN_S = 1800.0


class Companion:
    """The creature at the side of one character."""

    def __init__(self, session):
        self.session = session
        #: says a line to the party (set by the play), ``None``: alone
        self.say: Callable[[str], None] | None = None
        self._began = self._retry_at = self._shots_at = 0.0
        #: the creature the shots were asked for, and which
        self._armed: tuple[int, frozenset[int]] = (0, frozenset())
        #: since when a pull waits for the call, and until when none does
        self._holds_since = self._holds_not = 0.0
        self._said: dict[tuple[int, str], float] = {}

    def pet(self) -> dict | None:
        """The living servitor (or pet), ``None``: none."""
        pet = getattr(self.session.char, "pet", None)
        return pet if pet and not pet.get("dead") else None

    def wants(self, now: float) -> bool:
        """Whether a call would begin in a calm moment now."""
        raise NotImplementedError

    def tick(self, now: float, calm: bool) -> bool:
        """The upkeep; ``True`` while the character is at it: no step and no blow then."""
        raise NotImplementedError

    def bring(self, stand_up: Callable[[], None], timeout: float) -> bool:
        """Before a way with monsters on it: stand and call it, when there is one to call. ``True``: it is out."""
        raise NotImplementedError

    def ready(self, now: float) -> bool:
        """
        Whether the one in front may go for the next monster: the servitor is called first. The next pull began in the
        moment the last monster fell, with the last cast not yet over, and no moment was calm enough for the call
        (2026-12-27: 2 min 42 s and 15 kills without a servitor).
        """
        if now < self._holds_not or not self.wants(now):
            self._holds_since = 0.0
            return True
        self._holds_since = self._holds_since or now
        if now - self._holds_since < HOLDS_S:
            return False
        self._holds_since, self._holds_not = 0.0, now + NOT_AGAIN_S
        return True

    def _hit(self, now: float) -> bool:
        return any(e.get("attacking_me_until", 0.0) > now for e in self.session.char.radar.entries.values())

    def _load(self, pet: dict, now: float) -> None:
        """The server loads the shots of a servitor or pet by itself, once told to while it is out."""
        has = frozenset(i for i in BEAST_SHOTS if self.session.item_count(i))
        if self._armed == (pet["object_id"], has) or now - self._shots_at < SHOTS_EVERY_S and self._armed[0] == pet["object_id"]:
            return
        self._armed, self._shots_at = (pet["object_id"], has), now
        for item in sorted(has):
            self.session.send(packets.build_auto_soulshot(item, True))

    def _tell(self, item: int, what: str, text: str, now: float) -> None:
        if now - self._said.get((item, what), -1e9) < TOLD_AGAIN_S:
            return
        self._said[item, what] = now
        log.info("Companion: %s", text)
        if self.say is not None:
            self.say(text)

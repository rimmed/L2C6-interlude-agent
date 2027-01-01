"""
Reads an enchant scroll over a piece of gear, as the client does it: a click on the scroll, the window that asks for the
piece, the piece. The server's answer 0 stands for a failure and for a refusal alike: only the bag tells what happened.
"""

from __future__ import annotations

import logging
import random
import struct
import time

from l2_client import packets
from l2_client.packets import GameServerPacket as G

from ..journal import FAILED, OK, REFUSED, recorded
from . import rules

log = logging.getLogger(__name__)

#: how an attempt ends: a plus more; the piece is gone; back to +0; the server would not
RAISED, BROKEN, RESET, REFUSAL = "raised", "broken", "reset", "refused"
#: "inappropriate conditions", "cancelled", "not with a private store open"
NO = (355, 423, 1688)
#: the server takes one scroll in so many seconds
BETWEEN_S = 1.6
#: waiting for the window, and for the result
WINDOW_S, RESULT_S = 2.0, 4.0
#: so long the player looks for the piece in the bag before it clicks
LOOKS_S = (0.6, 1.8)


def judge(_enchanter, result: str, details: dict) -> tuple[str, str]:
    """A broken piece is no failure of the client: the server did what the scroll is for."""
    details["result"] = result
    return (REFUSED, "") if result == REFUSAL else (OK, "") if result else (FAILED, "no answer")


class Enchanter:
    """Reads the scrolls of one character."""

    def __init__(self, session, rng: random.Random | None = None):
        self.session = session
        self.rng = rng or random.Random()
        #: items the server does not enchant (shadow weapons, rewards): not tried again
        self.refused: set[int] = set()
        self._window: tuple[int, float] = (0, 0.0)
        self._at = -1e9
        session.listeners.append(self._hear)

    def _hear(self, body: bytes, now: float) -> None:
        if body[0] == G.CHOOSE_INVENTORY_ITEM and len(body) >= 5:
            self._window = struct.unpack_from("<i", body, 1)[0], now

    def _entry(self, object_id: int) -> dict | None:
        return next((i for i in self.session.char.items if i["object_id"] == object_id), None)

    def _may(self) -> bool:
        s = self.session
        return not s.world.dead and getattr(s, "trade", None) is None and not getattr(s.char, "private_store_type", 0)

    @recorded("enchant", lambda self, scroll, piece: {
        "scroll": scroll["item_id"], "item": piece["item_id"], "plus": int(piece.get("enchant") or 0),
        "worn": bool(piece.get("equipped"))}, judge)
    def read(self, scroll: dict, piece: dict) -> str:
        """Entries of the bag: ``scroll`` over ``piece``; how it ended, "": nothing came back."""
        s, oid, plus = self.session, piece["object_id"], int(piece.get("enchant") or 0)
        kind, row = rules.SCROLLS.get(scroll["item_id"]), s.knowledge.item(piece["item_id"])
        if kind is None or row is None or not rules.fits(kind, row, plus) or piece["item_id"] in self.refused or not self._may():
            return REFUSAL
        s.idle(max(self._at + BETWEEN_S - time.time(), 0.0))
        if not self._open(scroll):
            return ""
        s.idle(self.rng.uniform(*LOOKS_S))
        had, asked = self._count(scroll), time.time()
        s.send(packets.build_enchant_item(oid))
        self._at = asked
        s.wait_until(lambda: self._count(scroll) < had or self._no(asked), RESULT_S)
        if self._count(scroll) >= had:
            if not self._no(asked):
                self._cancel()
                return ""
            self.refused.add(piece["item_id"])
            return REFUSAL
        s.wait_until(lambda: self._changed(oid, plus), 0.5)  # mostly in the same packet as the scroll
        now = self._entry(oid)
        new = int(now.get("enchant") or 0) if now is not None else -1
        result = BROKEN if now is None else RAISED if new > plus else RESET
        name = s.knowledge.item_name(piece["item_id"])
        log.info("Enchant of +%d %s: %s", plus, name, f"+{new}" if result == RAISED else result)
        return result

    def _open(self, scroll: dict) -> bool:
        """The click on the scroll, until the window asks for a piece."""
        s = self.session
        for _ in range(2):
            asked = time.time()
            s.send(packets.build_use_item(scroll["object_id"]))
            if s.wait_until(lambda: self._window[0] == scroll["item_id"] and self._window[1] >= asked, WINDOW_S):
                return True
            self._cancel()  # the server may still wait for the piece of a scroll before this one
            s.idle(BETWEEN_S)
        return False

    def _cancel(self) -> None:
        self.session.send(packets.build_enchant_item(-1))
        self._at = time.time()

    def _count(self, scroll: dict) -> int:
        entry = self._entry(scroll["object_id"])
        return int(entry.get("count", 1)) if entry is not None else 0

    def _no(self, asked: float) -> bool:
        return any(at >= asked and m in NO for at, m in self.session.system_messages)

    def _changed(self, oid: int, plus: int) -> bool:
        now = self._entry(oid)
        return now is None or int(now.get("enchant") or 0) != plus

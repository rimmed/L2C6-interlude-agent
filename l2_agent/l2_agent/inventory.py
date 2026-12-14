"""What a character does with the things it carries: take off, drop, destroy."""

from __future__ import annotations

import logging
import time

from l2_client import packets

from .journal import recorded
from .session import Session

log = logging.getLogger(__name__)

#: the paperdoll slot numbers of the server (``Inventory.PAPERDOLL_*``)
SLOTS = {"right_hand": 7, "left_hand": 8, "gloves": 9, "chest": 10, "legs": 11, "feet": 12, "head": 6, "neck": 3,
         "left_ear": 1, "right_ear": 2, "left_finger": 4, "right_finger": 5}
#: FloodProtectorDropItemInterval
DROP_INTERVAL_S = 1.2


class Belongings:
    """Handles the carried items of one character."""

    def __init__(self, session: Session):
        self.session = session
        self._dropped_at = 0.0

    def _item(self, object_id: int) -> dict | None:
        return next((i for i in self.session.char.items if i.get("object_id") == object_id), None)

    def _count(self, object_id: int) -> int:
        item = self._item(object_id)
        return int(item.get("count", 0)) if item else 0

    @recorded("take_off", lambda self, object_id, slot: {"item": object_id, "slot": slot})
    def take_off(self, object_id: int, slot: str) -> bool:
        """Take off the worn item ``object_id`` from ``slot`` (a name of ``SLOTS``)."""
        s = self.session
        s.send(packets.build_unequip_item(SLOTS[slot]))
        return s.wait_until(lambda: not (self._item(object_id) or {}).get("equipped"), 4.0)

    @recorded("drop", lambda self, object_id, count=1: {"item": object_id, "count": count})
    def drop(self, object_id: int, count: int = 1) -> bool:
        """Drop an item at the character's feet."""
        s, before = self.session, self._count(object_id)
        s.idle(max(0.0, self._dropped_at + DROP_INTERVAL_S - time.time()))
        s.send(packets.build_drop_item(object_id, count, *s.position))
        self._dropped_at = time.time()
        return s.wait_until(lambda: self._count(object_id) < before, 4.0)

    @recorded("destroy", lambda self, object_id, count=1: {"item": object_id, "count": count})
    def destroy(self, object_id: int, count: int = 1) -> bool:
        """Throw an item into the trash bin."""
        s, before = self.session, self._count(object_id)
        s.transact(packets.build_destroy_item(object_id, count))
        return s.wait_until(lambda: self._count(object_id) < before, 4.0)

"""
Whom the server has the character aim at. A spell, a blow and a servitor's order go at the target of the *server*;
``world.target_id`` is what the client takes for it, and who finds the right one there does not click again.

2026-12-31: a healer had aimed at itself, talked to a merchant (a click, too) and "still aimed at itself": five buffs
went to the merchant. So every click of the session, whoever sends it, and every word of the server about the target pass
here: when they name another than ``target_id``, that one is forgotten, and the next cast clicks first. Who clicks to fight
or to help sets ``target_id`` right after the click, as before. An item is picked up, not aimed at.
"""

from __future__ import annotations

import struct

from l2_client import packets
from l2_client.packets import GameClientPacket as C

MY_TARGET_SELECTED, TARGET_UNSELECTED = 0xA6, 0x2A
PACKETS = {MY_TARGET_SELECTED, TARGET_UNSELECTED}
#: the server's word on an older click may come so long after a newer one: it is not about this
ANSWER_S = 1.5
#: a spell waits so long for the server's word that the click before it has taken
TAKES_S = 0.6
#: ... and a moment more: the server sends that word a little before it sets the target (``Player.setTarget``: the packet, what
#: all around are told, then the target). 2026-12-31: ten more buffs on merchants, each in the same millisecond as the word
SETTLES_S = 0.15


def aim(session, oid: int) -> None:
    """
    Click ``oid`` and wait until the server has it as the target. It works at a click and at the spell after it at the same
    time: 2026-12-31 in two hours seven buffs were cast some 0.1 ms before their click counted, on the merchant of a moment ago.
    """
    selection = getattr(session, "selection", None)
    if selection is not None:
        selection.taken = 0
    session.send(packets.build_action(oid, *map(int, session.position)))
    session.world.target_id = oid
    if selection is not None:
        if session.wait_until(lambda: selection.taken == oid, TAKES_S):
            session.idle(SETTLES_S)
        session.world.target_id = oid


class Selection:
    """Keeps ``world.target_id`` of one session true."""

    def __init__(self, session):
        self.session = session
        self._clicked_at = -1e9
        #: whom the server named last as the target
        self.taken = 0

    def sent(self, packet: bytes, now: float) -> None:
        """A packet (with its two bytes of length) on its way to the server."""
        if len(packet) < 7 or packet[2] not in (C.ACTION, C.ATTACK_REQUEST):
            return
        s, oid = self.session, struct.unpack_from("<i", packet, 3)[0]
        if s.world is None or not (oid in s.npcs or oid in s.players or oid in s.servitors or oid in s.world.char.radar.entries
                                   or oid == s.world.char.object_id or oid in self._mates()):
            return
        self._clicked_at = now
        self._aims_at(oid)

    def handle(self, body: bytes, now: float) -> None:
        if body[0] == MY_TARGET_SELECTED and len(body) >= 5:
            self.taken = struct.unpack_from("<i", body, 1)[0]
        if body[0] not in PACKETS or now - self._clicked_at < ANSWER_S or len(body) < 5:
            return
        oid = struct.unpack_from("<i", body, 1)[0]
        if body[0] == MY_TARGET_SELECTED:
            self._aims_at(oid)
        elif body[0] == TARGET_UNSELECTED and oid == self.session.world.char.object_id:
            self._aims_at(0)

    def _mates(self):
        party = getattr(self.session, "party", None)
        return party.members if party is not None else ()

    def _aims_at(self, oid: int) -> None:
        world = self.session.world
        if world.target_id != oid:
            world.target_id = 0

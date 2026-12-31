"""
The character's place told to the server, as the game client does all the time (ValidatePosition).

The server remembers where a player was when it last heard so from the client, or where it appeared (login, teleport,
return to life). On each move order it draws a straight line from there to where the character is now, and when the line
crosses a closed door it takes the character back (``MoveToLocation.java``, against walking through doors by a lost
connection). An agent that never reports is judged by the line from the town it woke up in: on 2026-12-31 one was
thrown back twice from the road, for the doors of a clan hall of Gludio.

A report away from the server's own count moves the character there, and one below it is a fall with its damage. So
:class:`PlaceReport` tells nothing but what the server has just said itself: the start of a move, the place of a stop.
The server names them at each order, each turn of its way and each arrival, so the line is the leg just walked.
"""

from __future__ import annotations

import math
import struct
from typing import Callable

from l2_client import packets
from l2_client.packets import GameServerPacket as G

from .tracking import MOVE_TO_PAWN, STOP_MOVE, VALIDATE_LOCATION, Spot

#: where in a packet, after the object id, the place of the one that moves or stops is
PLACE_AT = {int(G.CHAR_MOVE_TO_LOCATION): 17, MOVE_TO_PAWN: 13, STOP_MOVE: 5, VALIDATE_LOCATION: 5}
#: a place this near the last one reported is no news, unless that was so long ago (the server ignores the reports
#: of a character that casts)
STEP, AGAIN_S = 100.0, 5.0
#: a place read later than this after the server may have said it is not reported (game seconds): the character has gone
#: on, and more than a second's run away the server would put it back there
FRESH_S = 0.5


class PlaceReport:
    """Reports the places the server names for the character; ``send`` takes the packet."""

    def __init__(self, send: Callable[[bytes], None], server_speed: float = 1.0):
        self.send = send
        self.fresh = FRESH_S / server_speed
        self._last: Spot | None = None
        self._at = 0.0

    def handle(self, body: bytes, me: int, now: float, unread_since: float) -> None:
        """A packet of the server, which may have waited to be read since ``unread_since``."""
        at = PLACE_AT.get(body[0])
        if at is None or len(body) < at + 12 or struct.unpack_from("<i", body, 1)[0] != me:
            return
        spot = struct.unpack_from("<iii", body, at)
        if now - unread_since > self.fresh or not any(spot):
            return
        if self._last is not None and now - self._at < AGAIN_S and math.dist(spot, self._last) < STEP:
            return
        self._last, self._at = spot, now
        self.send(packets.build_validate_position(*spot))

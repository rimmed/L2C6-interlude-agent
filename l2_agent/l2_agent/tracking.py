"""
Where everybody is now. The server tells the ends of a movement and its start, not the steps between: a monster that
runs at the tank was "seen" for seconds where it had stood, and an attacker "stood" at its target while the server had
stopped it at the first corner.

:class:`Track` is one movement counted along its line by the clock; :class:`Tracker` keeps one for each creature in sight
that moves, from every packet that tells a place: the moves, the runs at somebody (MoveToPawn), the stops, the blows and
the casts (they carry where both stand), teleports and deaths. :meth:`Tracker.sync` writes the present places of the
monsters into the radar, which is what the combat model and the tactics look at.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from typing import Callable

from l2_client import packets
from l2_client.packets import GameServerPacket as G

from .knowledge import Point

CHANGE_MOVE_TYPE, STOP_MOVE, MOVE_TO_PAWN, VALIDATE_LOCATION = 0x2E, 0x47, 0x60, 0x61
#: packets a tracker reads besides those of ``GameServerPacket``
PACKETS = {CHANGE_MOVE_TYPE, STOP_MOVE, MOVE_TO_PAWN, VALIDATE_LOCATION}
#: the speed of a creature whose own is not known
RUN = 120.0

Spot = tuple[int, int, int]


@dataclass
class Track:
    """A movement: from ``origin`` to ``destination``, started at ``started`` (real time)."""

    origin: Spot
    destination: Spot
    started: float
    speed: float  # units per real second
    #: whom it runs at (MoveToPawn), 0: a spot
    follows: int = 0

    def position(self, now: float) -> Spot:
        ox, oy, oz = self.origin
        dx, dy, dz = (d - o for d, o in zip(self.destination, self.origin))
        length = math.hypot(dx, dy)
        if length < 1 or self.speed <= 0:
            return self.destination
        share = min(1.0, max(0.0, (now - self.started) * self.speed / length))
        return int(ox + dx * share), int(oy + dy * share), int(oz + dz * share)

    def arrived(self, now: float) -> bool:
        return self.position(now) == self.destination

    def moving(self, now: float) -> bool:
        return not self.arrived(now)

    def rebase(self, spot: Spot, now: float) -> None:
        """The creature was seen at ``spot`` on its way: go on from there."""
        self.origin, self.started = spot, now


class Tracker:
    """The movements of the creatures in sight of a session, the character's own among them."""

    def __init__(self, session, enabled: bool = True):
        self.session = session
        self._enabled = enabled
        #: object id -> its movement: of the others only while it lasts, of the character the last one
        self.tracks: dict[int, Track] = {}
        #: the heights of the other players, where their walks end (``Session.players`` has x and y)
        self.heights: dict[int, int] = {}
        #: object id of an NPC -> (run, walk, runs): units per game second, NpcInfo and ChangeMoveType
        self.speeds: dict[int, tuple[float, float, bool]] = {}
        #: where an attack order ends, (start, goal, reach, speed) -> (place, whether it strikes from there):
        #: ``GeoMap.last_free``, set by the navigator that has the geodata
        self.order_end: Callable[..., tuple[Point, bool]] | None = None
        #: when the server last said where the character stands
        self.stopped_at = 0.0

    @property
    def enabled(self) -> bool:
        """Off: the radar keeps a monster where it was seen last and an attack order does not move the character."""
        return self._enabled

    @enabled.setter
    def enabled(self, on: bool) -> None:
        if on != self._enabled:
            self._enabled = on
            own = self.tracks.get(self._me)
            self.tracks = {self._me: own} if own is not None and not own.follows else {}

    @property
    def _me(self) -> int:
        return self.session.world.char.object_id

    # ------------------------------------------------------------------
    # Packets
    # ------------------------------------------------------------------

    def handle(self, body: bytes, now: float) -> None:
        """A packet of the server: whatever tells a place or a movement."""
        pid = body[0]
        if pid == G.CHAR_MOVE_TO_LOCATION and len(body) >= 29:
            oid, tx, ty, tz, ox, oy, oz = struct.unpack_from("<iiiiiii", body, 1)
            self._move(oid, (ox, oy, oz), (tx, ty, tz), now)
        elif pid == MOVE_TO_PAWN and len(body) >= 25:
            self._run_at(body, now)
        elif pid in (STOP_MOVE, VALIDATE_LOCATION) and len(body) >= 17:
            oid, x, y, z = struct.unpack_from("<iiii", body, 1)
            if oid == self._me:
                self.stopped_at = now
            if self._enabled or oid == self._me:
                self._stop(oid, (x, y, z))
        elif pid == G.ATTACK:
            attack = packets.parse_attack(body)
            if attack and len(body) >= 40:
                self._blow(attack["attacker_id"], struct.unpack_from("<iii", body, 14),
                           attack["hits"][0][0], struct.unpack_from("<iii", body, len(body) - 12), now)
        elif pid == G.MAGIC_SKILL_USE and self._enabled and len(body) >= 53:
            caster, target = struct.unpack_from("<ii", body, 1)
            self._blow(caster, struct.unpack_from("<iii", body, 25),
                       target, struct.unpack_from("<iii", body, len(body) - 12), now)
        elif pid == G.USER_INFO and self._enabled and self._me in self.tracks:
            self._seen(self._me, self.session.world.pos, now)  # the server's own count of where the character is
        elif pid == G.NPC_INFO:
            npc = packets.parse_npc_info(body)
            if npc:
                oid, by = npc["object_id"], npc["move_multiplier"]
                self.speeds[oid] = (npc["run_spd"] * by, npc["walk_spd"] * by, npc["is_running"])
                track = self.tracks.get(oid)
                if track is not None:
                    track.rebase((npc["x"], npc["y"], npc["z"]), now)
                    track.speed = self._speed(oid)
        elif pid == CHANGE_MOVE_TYPE and len(body) >= 9:
            oid, runs = struct.unpack_from("<ii", body, 1)
            if oid in self.speeds:
                self.speeds[oid] = (*self.speeds[oid][:2], bool(runs))
                track = self.tracks.get(oid)
                if track is not None:
                    track.rebase(track.position(now), now)
                    track.speed = self._speed(oid)
        elif pid == G.DIE:
            die = packets.parse_die(body)
            if die:
                self._stop(die["object_id"], self.position(die["object_id"], now))
        elif pid == G.DELETE_OBJECT:
            gone = packets.parse_delete_object(body)
            if gone:
                self.tracks.pop(gone["object_id"], None)
                self.heights.pop(gone["object_id"], None)
                self.speeds.pop(gone["object_id"], None)
        elif pid == G.TELEPORT_TO_LOCATION:
            tp = packets.parse_teleport_to_location(body)
            if tp and tp["object_id"] == self._me:  # new surroundings
                self.tracks.clear()
                self.heights.clear()
                self.speeds.clear()
            elif tp:
                self._stop(tp["object_id"], (tp["x"], tp["y"], tp["z"]))

    def _blow(self, attacker: int, spot: Spot, target: int, target_spot: Spot, now: float) -> None:
        """A blow or a cast: the one stands for it, the other is seen where it is."""
        if not self._enabled:  # as it was: only the monsters on the radar
            for oid, place in ((attacker, spot), (target, target_spot)):
                if oid != self._me and any(place):
                    self._write(oid, place)
            return
        self._stop(attacker, spot)
        if target != attacker:
            self._seen(target, target_spot, now)

    def _speed(self, oid: int) -> float:
        char = self.session.world.char
        if oid == char.object_id:
            speed = float(getattr(char, "run_spd", 0) or RUN) * float(getattr(char, "move_multiplier", 1.0) or 1.0)
        else:
            run, walk, runs = self.speeds.get(oid, (RUN, RUN, True))
            speed = (run if runs else walk) or RUN
        return speed * self.session.cfg.server_speed

    def _move(self, oid: int, origin: Spot, destination: Spot, now: float) -> None:
        s = self.session
        if oid == self._me:
            self.tracks[oid] = Track(origin, destination, now, self._speed(oid))
            return
        npc = s.npcs.get(oid)
        if npc is not None:
            npc.x, npc.y, npc.z = destination
            if self._enabled:
                self.tracks[oid] = Track(origin, destination, now, self._speed(oid))
        elif oid in s.players:
            s.players[oid], self.heights[oid] = destination[:2], destination[2]
            if self._enabled:  # where it is on its way: a trade was asked of one still walking up, 160 away (2026-12-31)
                self.tracks[oid] = Track(origin, destination, now, self._speed(oid))

    def _run_at(self, body: bytes, now: float) -> None:
        """
        MoveToPawn: a creature runs straight at another, up to ``reach`` of where that one is now; the server sends it
        again every second while it lasts. The character's own is an attack order: it ends at the first cell beside a
        wall. A way around comes as ordinary moves.
        """
        oid, target, reach, x, y, z = struct.unpack_from("<iiiiii", body, 1)
        spot = (x, y, z)
        aim = struct.unpack_from("<iii", body, 25) if len(body) >= 37 else self.position(target, now)
        if len(body) >= 37:
            self._seen(target, aim, now)
        if not self._enabled or aim is None:
            if oid == self._me:
                self._stop(oid, spot)
            return
        far, reach = math.hypot(aim[0] - x, aim[1] - y), max(reach - abs(aim[2] - z), 5) - 5
        share = max(0.0, (far - reach) / far) if far else 0.0
        end = (int(x + (aim[0] - x) * share), int(y + (aim[1] - y) * share), aim[2])
        speed = self._speed(oid)
        if oid == self._me:
            self._place(oid, spot)
            if self.order_end is not None:
                last, _ = self.order_end(Point(*spot), Point(*end), 0.0, speed)
                end = (last.x, last.y, last.z)
        elif oid in self.session.npcs:
            npc = self.session.npcs[oid]
            npc.x, npc.y, npc.z = end
        elif oid in self.session.players:
            self.session.players[oid], self.heights[oid] = end[:2], end[2]
        else:
            return
        self.tracks[oid] = Track(spot, end, now, speed, target)

    def _stop(self, oid: int, spot: Spot | None) -> None:
        """It stands at ``spot`` now."""
        self.tracks.pop(oid, None)
        if spot is not None and any(spot):
            self._place(oid, spot)

    def _seen(self, oid: int, spot: Spot, now: float) -> None:
        """It is at ``spot`` now, standing or on its way."""
        if not any(spot):
            return
        track = self.tracks.get(oid)
        if track is not None and track.moving(now):
            track.rebase(spot, now)
            self._write(oid, spot)
        else:
            self._stop(oid, spot)

    def _place(self, oid: int, spot: Spot) -> None:
        s = self.session
        self._write(oid, spot)
        npc = s.npcs.get(oid)
        if npc is not None:
            npc.x, npc.y, npc.z = spot
        elif oid in s.players:
            s.players[oid], self.heights[oid] = spot[:2], spot[2]

    def _entry(self, oid: int) -> dict | None:
        world = self.session.world
        return world.char.radar.entries.get(oid) or world._ignored_entries.get(oid)

    def _write(self, oid: int, spot: Spot) -> None:
        world = self.session.world
        if oid == world.char.object_id:
            world.pos = spot
            world.char.x, world.char.y, world.char.z = spot
            return
        entry = self._entry(oid)
        if entry is not None:
            entry["x"], entry["y"], entry["z"] = spot

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def position(self, object_id: int, now: float) -> Spot | None:
        """Where a creature in sight is now (``None``: not known)."""
        track = self.tracks.get(object_id)
        if track is not None:
            return track.position(now)
        if object_id == self._me:
            return self.session.world.pos
        entry = self._entry(object_id)
        if entry is not None:
            return entry["x"], entry["y"], entry["z"]
        npc = self.session.npcs.get(object_id)
        return (npc.x, npc.y, npc.z) if npc is not None else None

    def walker(self, object_id: int, now: float) -> Spot | None:
        """Where a player on its way is by now, ``None``: it walks nowhere (``Session.players`` has where its way ends)."""
        track = self.tracks.get(object_id)
        return track.position(now) if track is not None and track.moving(now) and object_id in self.session.players else None

    def moving(self, object_id: int, now: float) -> bool:
        track = self.tracks.get(object_id)
        return track is not None and track.moving(now)

    def sync(self, now: float) -> None:
        """The present places of the monsters that move into the radar (and into what the character leaves alone)."""
        me = self._me
        for oid, track in list(self.tracks.items()):
            if oid == me:
                continue
            self._write(oid, track.position(now))
            if track.arrived(now):
                del self.tracks[oid]

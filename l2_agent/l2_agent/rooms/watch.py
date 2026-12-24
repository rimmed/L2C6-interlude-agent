"""
Whose room is it: the strangers a character sees in the rooms of a dungeon.

A room is taken by a stranger (nobody of the party) who fights, sits or stands in it for longer than it takes to pass
through; for a while after it was last seen there the room still counts as its. Who only runs by takes nothing.
"""

from __future__ import annotations

from dataclasses import dataclass

from l2_client import packets
from l2_client.packets import GameServerPacket as G

from .map import Room, RoomMap

#: standing this long (within so many units) in a room is staying in it
STANDS_S, STOOD_NEAR = 10.0, 100.0
#: a room is free this long after a stranger was last seen staying there
FREE_AFTER_S = 60.0
#: a blow at a monster or from one makes a fight for this long
FIGHTS_S = 8.0


@dataclass
class Stranger:
    """One player outside of the party, as last seen."""

    at: tuple[float, float]
    since: float


class RoomWatch:
    """The strangers around one character."""

    def __init__(self, session):
        self.session = session
        self._seen: dict[int, Stranger] = {}
        #: stranger -> when it last fought; monster -> when a stranger last fought it
        self._fights: dict[int, float] = {}
        self.their_mobs: dict[int, float] = {}
        #: room -> (when a stranger was last seen staying there, since when it is taken)
        self.taken: dict[int, tuple[float, float]] = {}

    def friends(self) -> set[int]:
        """The character, its party and its own windows."""
        s = self.session
        party = getattr(s, "party", None)
        own = getattr(s, "own_windows", ())
        out = {s.char.object_id, *(party.members if party is not None else ())}
        return out | {o for o, i in s.player_info.items() if (i.get("name") or "").lower() in own} if own else out

    def listen(self, body: bytes, now: float) -> None:
        """Session listener: which stranger fights which monster."""
        if body[0] == G.ATTACK:
            attack = packets.parse_attack(body)
            if attack:
                self._blow(attack["attacker_id"], [hit[0] for hit in attack["hits"]], now)
        elif body[0] == G.MAGIC_SKILL_USE:
            cast = packets.parse_magic_skill_use(body)
            if cast and cast["caster_id"] != cast["target_id"]:
                self._blow(cast["caster_id"], [cast["target_id"]], now)

    def _blow(self, attacker: int, targets: list[int], now: float) -> None:
        s = self.session
        for target in targets:
            for player, mob in ((attacker, target), (target, attacker)):
                if player in s.players and mob in s.npcs and player not in self.friends():
                    self._fights[player] = self.their_mobs[mob] = now

    def see(self, rooms: RoomMap, now: float) -> None:
        """Look at the players around once."""
        s = self.session
        friends = self.friends()
        for oid in self._seen.keys() - s.players.keys():
            del self._seen[oid]
        self.their_mobs = {m: t for m, t in self.their_mobs.items() if now - t <= FIGHTS_S * 2}
        for oid, (x, y) in s.players.items():
            if oid in friends:
                self._seen.pop(oid, None)
                continue
            seen = self._seen.get(oid)
            if seen is None or (x - seen.at[0]) ** 2 + (y - seen.at[1]) ** 2 > STOOD_NEAR ** 2:
                seen = self._seen[oid] = Stranger((x, y), now)
            if oid not in s.players_sitting and now - self._fights.get(oid, -1e9) > FIGHTS_S and now - seen.since < STANDS_S:
                continue
            room = rooms.room_of(x, y)
            if room is not None:
                last, since = self.taken.get(room.id, (0.0, now))
                self.taken[room.id] = (now, since if now - last <= FREE_AFTER_S else now)

    def occupied(self, room: Room | int, now: float) -> bool:
        """Whether strangers hold a room."""
        return now - self.taken.get(getattr(room, "id", room), (-1e9, 0.0))[0] <= FREE_AFTER_S

    def since(self, room: Room | int) -> float:
        """Since when they do."""
        return self.taken.get(getattr(room, "id", room), (0.0, 0.0))[1]

    def theirs(self, mob: int, now: float) -> bool:
        """Whether a stranger fights a monster."""
        return now - self.their_mobs.get(mob, -1e9) <= FIGHTS_S * 2

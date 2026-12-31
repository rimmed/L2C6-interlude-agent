"""
Buffs for a player who is not of the party and asked for them in the chat (:class:`BuffFavour`): the action
``buff_player`` of the mind. The society decides whether to (:mod:`l2_agent.society.favours`); here the character walks
up to the player, casts what it knows of the usual set for a fighter or a mystic, and stops when a monster is on it,
one of its party is hurt or its MP is down to what the own party needs.

2026-12-31 the owner asked three healers in Gludin for buffs, and none could give any to one outside its party.
"""

from __future__ import annotations

import time

from l2_client import packets
from l2_client.packets import GameServerPacket as G

from .. import buffsets
from ..knowledge import Point
from ..roles import mp_cost

#: this share of the MP stays for the own party, and for itself when it is alone
KEEP_IN_PARTY, KEEP_ALONE = 0.5, 0.3
#: a member of the party below this share of its HP needs the healer more
HURT = 0.6
#: nobody is gone after farther than this
FAR = 1500.0
#: the same player is given buffs again only after this long (one that died in between has none)
AGAIN_S = 300.0
#: who only volunteered leaves it to another whose cast on the player began this short ago
OTHERS_S = 12.0
#: a cast that has not begun after this long was refused; after so many of them it is given up
BEGINS_S, REFUSED = 2.5, 2
WALKS, WALK_S = 3, 12.0
#: every buff a player gives on one target
SINGLE = frozenset(buffsets.BUFFS_FIGHTER + buffsets.BUFFS_MYSTIC)

#: how it ended, the first word of the note: the society words it
DONE, LATELY, ANOTHERS, FIGHT, STORE, FLAGGED, NOTHING, MANA, AWAY, REFUSES = (
    "buffed", "lately", "another", "fight", "store", "flagged", "nothing", "mana", "away", "refused")


def keeps(in_party: bool) -> float:
    """The share of MP a character does not give away to strangers."""
    return KEEP_IN_PARTY if in_party else KEEP_ALONE


class BuffFavour:
    """Buffs one player outside the party."""

    def __init__(self, character):
        self.character, self.session = character, character.session
        #: player -> when others began to cast buffs on it, and the last cast
        self._others: dict[int, tuple[float, float]] = {}
        self._given: dict[str, float] = {}
        self._began = 0
        self.session.listeners.append(self.listen)

    def listen(self, body: bytes, now: float) -> None:
        if body[0] != G.MAGIC_SKILL_USE:
            return
        cast = packets.parse_magic_skill_use(body)
        if not cast or cast["skill_id"] not in SINGLE or cast["caster_id"] == cast["target_id"]:
            return
        if cast["caster_id"] == self.session.char.object_id:
            self._began = cast["skill_id"]
            return
        first, last = self._others.get(cast["target_id"], (now, now))
        self._others = {p: t for p, t in self._others.items() if now - t[1] < OTHERS_S}
        self._others[cast["target_id"]] = (first if now - last < OTHERS_S else now, now)

    def give(self, name: str, oid: int | None, volunteer: bool = False) -> tuple[bool, str]:
        """Buff the player; whether that came out as it should, and how (:data:`DONE` ... first)."""
        s, now = self.session, time.time()
        self._given = {n: t for n, t in self._given.items() if now - t < AGAIN_S}
        why = self._unfit(oid)
        if why:
            return False, why
        if name.lower() in self._given:
            return True, LATELY
        if volunteer and self._another(oid):
            return True, ANOTHERS
        skills = self.skills(oid)
        if not skills:
            return False, NOTHING
        if s.world.sitting:
            s.send(packets.build_request_action_use(0))
            s.wait_until(lambda: not s.world.sitting, 3.0)
        given, refused, started = [], 0, 0.0
        for skill in skills:
            why = self._stops(oid, skill) or ("" if self._walk_up(oid) else self._stops(oid, skill) or AWAY)
            if not why and volunteer and self._another(oid, started):
                why = ANOTHERS
            if why:
                break
            if self._cast(oid, skill):
                started = started or time.time()
                given.append(skill)
            else:
                refused += 1
                if refused >= REFUSED:
                    why = REFUSES
                    break
        if given:
            self._given[name.lower()] = time.time()
            s.journal.write({"kind": "favour", "status": "ok", "player": name, "skills": given, "end": why})
            return True, f"{DONE} {len(given)}" + (f", {why}" if why else "")
        return why == ANOTHERS, why or REFUSES

    def skills(self, oid: int) -> list[int]:
        """What it knows of the set for this player, in the order it is cast."""
        known = {sk.get("id", sk.get("skill_id")) for sk in self.session.char.skills}
        mystic = (self.session.player_info.get(oid) or {}).get("base_class") in buffsets.MYSTIC_CLASSES
        order = buffsets.BUFFS_MYSTIC if mystic else buffsets.BUFFS_FIGHTER
        return [skill for skill in order if skill in known]

    # ------------------------------------------------------------------

    def _unfit(self, oid: int | None) -> str:
        """Why this player gets nothing now, ``""``: it may."""
        s = self.session
        if s.world.dead or self.character.in_fight:
            return FIGHT
        if oid is None or oid not in s.players:
            return AWAY
        if oid in s.shops:
            return STORE
        info = s.player_info.get(oid) or {}
        if info.get("pvp") or info.get("karma"):
            return FLAGGED  # the server flags who helps one
        members = s.party.members.values() if s.party else ()
        if any(m.get("max_hp") and m.get("cur_hp", 1) / m["max_hp"] < HURT for m in members):
            return FIGHT
        x, y = s.player_at(oid) or s.position[:2]
        return AWAY if s.distance(x, y) > FAR else ""

    def _stops(self, oid: int, skill: int) -> str:
        char = self.session.char
        level = next((sk.get("level", 1) for sk in char.skills if sk.get("id", sk.get("skill_id")) == skill), 1)
        if char.cur_mp - mp_cost(skill, level) < keeps(bool(self.session.party)) * char.max_mp:
            return MANA
        return self._unfit(oid)

    def _another(self, oid: int, since: float = 0.0) -> bool:
        """Whether another one is casting buffs on the player, who began before ``since`` (0: before us)."""
        first, last = self._others.get(oid, (0.0, 0.0))
        return time.time() - last < OTHERS_S and (not since or first < since)

    def _walk_up(self, oid: int) -> bool:
        s = self.session

        def off() -> float:
            x, y = s.player_at(oid) or (1e9, 1e9)
            return s.distance(x, y)

        for _ in range(WALKS):
            if off() <= buffsets.TARGET_RANGE:
                return True
            if self._unfit(oid):
                return False
            x, y = s.player_at(oid)
            # not the traveller's walk: that one goes for the monsters beside the way first (live check of 2026-12-31)
            self.character.fighter.nav.move_to(Point(int(x), int(y), int(s.height_of(oid))),
                                               arrive=buffsets.TARGET_RANGE * 0.6, timeout=WALK_S,
                                               interrupt=lambda: bool(self._unfit(oid)))
        return off() <= buffsets.TARGET_RANGE

    def _cast(self, oid: int, skill: int) -> bool:
        """One buff, to its end; whether the server took it."""
        s = self.session
        s.wait_until(lambda: time.time() >= s.world.cast_until, 6.0)
        if s.world.target_id != oid:
            s.send(packets.build_action(oid, *map(int, s.position)))
            s.world.target_id = oid
            s.idle(0.4)
        self._began = 0
        s.send(packets.build_use_skill(skill))
        if not s.wait_until(lambda: self._began == skill, BEGINS_S):
            return False
        s.wait_until(lambda: time.time() >= s.world.cast_until, 8.0)
        return True

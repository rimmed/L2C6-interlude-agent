"""
What the mind hears about: the events of the game that a player would notice.

:class:`EventFeed` listens to the session's packets (chat, invitations) and looks at the state a few times a second
(the party's HP, players coming near, supplies, death and level). The character adds its own (a step started or
finished, a directive done). The port takes the events out and writes them for the mind.
"""

from __future__ import annotations

import itertools
import math
import time
from collections import deque
from dataclasses import dataclass, field

from l2_client import packets
from l2_client.packets import GameServerPacket as G

from ..equipment import LESSER_HEALING_POTION, shots_in_bag
from ..session import Session

#: a party member below this share of HP is in trouble; the alarm is set again above RE_ARM
LOW_HP, RE_ARM_HP = 0.4, 0.6
#: another player within this distance is "near"; the same one is reported again only after PLAYER_AGAIN_S
NEAR, PLAYER_AGAIN_S = 1500.0, 300.0
#: supplies that are short: healing potions, shots, and how often the same shortage is reported
FEW_POTIONS, FEW_SHOTS, SUPPLIES_AGAIN_S = 10, 500, 300.0
HEARTBEAT_S = 90.0
#: the state is looked at this often
POLL_S = 0.5
HEALING_POTIONS = (LESSER_HEALING_POTION, 1061, 1539)
SOULSHOTS = (1835, 1463, 1464, 1465, 1466, 1467)
SPIRITSHOTS = (2509, 2510, 2511, 2512, 2513, 2514, 3947, 3948, 3949, 3950, 3951, 3952)

#: from this id on a "skill" is an item in use: a shot, a potion, a scroll
ITEM_SKILLS = range(2000, 3000)

_seq = itertools.count(1)


@dataclass
class Event:
    """One thing that happened."""

    kind: str
    data: dict = field(default_factory=dict)
    time: float = field(default_factory=time.time)
    id: int = field(default_factory=lambda: next(_seq))

    def line(self) -> dict:
        return {"id": self.id, "time": round(self.time, 2), "kind": self.kind, **self.data}


class EventFeed:
    """The events of one session, waiting to be taken by the port."""

    def __init__(self, session: Session):
        self.session = session
        self.queue: deque[Event] = deque(maxlen=2000)
        self._polled = 0.0
        self._heartbeat = time.time()
        self._chat_last: dict | None = session.chat[-1] if session.chat else None
        self._party: dict[int, dict] | None = None
        self._low: set[int] = set()
        self._dead_members: set[int] = set()
        self._players_seen: dict[int, float] = {}
        self._supplies_at: dict[str, float] = {}
        #: its own plain hits and skills since the login
        self._hits = self._casts = 0
        self._level = 0
        self._dead = False
        self._invite_at = 0.0
        self._ally_invite_at = 0.0
        self._clan_invite_at = 0.0
        #: the clan as it was at the last look: its id, level, and the members with their presence
        self._clan: tuple[int, int, dict[str, bool]] | None = None
        self._trade_request_at = 0.0
        self._trade_state: tuple | None = None
        self._trade_result_at = 0.0
        #: the trade window seen last: who gave something for nothing is known when it is closed
        self._trade = None
        session.listeners.append(self._packet)

    def emit(self, kind: str, /, **data) -> Event:
        event = Event(kind, data)
        self.queue.append(event)
        return event

    def take(self) -> list[Event]:
        out = list(self.queue)
        self.queue.clear()
        return out

    # ------------------------------------------------------------------

    def _packet(self, body: bytes, now: float) -> None:
        # the session read the packet first: its line is the newest one
        if body[0] == G.CREATURE_SAY and self.session.chat and self.session.chat[-1] is not self._chat_last:
            line = self._chat_last = self.session.chat[-1]
            self.emit("chat", channel=line["channel"], name=line["name"], text=line["text"], own=line["own"])
        elif body[0] == G.ATTACK:
            self._hits += packets.parse_attack(body).get("attacker_id") == self.session.char.object_id
        elif body[0] == G.MAGIC_SKILL_USE:
            cast = packets.parse_magic_skill_use(body)
            self._casts += cast.get("caster_id") == self.session.char.object_id and cast["skill_id"] not in ITEM_SKILLS

    def poll(self, now: float | None = None) -> None:
        """Look at the state; called from the session's tickers, so it runs whatever the character does."""
        now = time.time() if now is None else now
        if now - self._polled < POLL_S or self.session.world is None or not self.session.world.ready:
            return
        self._polled = now
        s = self.session
        self._self(now)
        self._party_state(now)
        self._clan_state(now)
        self._players(now)
        self._supplies(now)
        invite = s.party_invite
        if invite and invite["received"] > self._invite_at:
            self._invite_at = invite["received"]
            self.emit("party_invite", name=invite.get("name"), distribution=invite.get("distribution"))
        if s.trade_request and s.trade_request[1] > self._trade_request_at:
            self._trade_request_at = s.trade_request[1]
            oid = s.trade_request[0]
            self.emit("trade_request", player=self.name_of(oid), object_id=oid)
        trade = s.trade
        if trade is not None:
            self._trade = trade
        state = None if trade is None else (len(trade.own), len(trade.other), trade.own_ok, trade.other_ok)
        if state != self._trade_state and trade is not None:
            self.emit("trade_changed", player=self.name_of(trade.partner_id), own=trade.own, other=trade.other,
                      own_ok=trade.own_ok, other_ok=trade.other_ok)
        self._trade_state = state
        if s.trade_result and s.trade_result[1] > self._trade_result_at:
            self._trade_result_at = s.trade_result[1]
            last, self._trade = self._trade, None
            self.emit("trade_done", done=s.trade_result[0] == 1, player=self.name_of(last.partner_id) if last else None,
                      gift=bool(last and last.other and not last.own))
        if now - self._heartbeat >= HEARTBEAT_S:
            self._heartbeat = now
            char = s.char
            world_events = getattr(s.world, "events", None)
            self.emit("heartbeat", hp=_pct(char.cur_hp, char.max_hp), mp=_pct(char.cur_mp, char.max_mp),
                      at=list(s.position), level=getattr(char, "level", 0), exp=getattr(char, "exp", 0),
                      adena=s.adena, shots=sum(s.item_count(i) for i in (*SOULSHOTS, *SPIRITSHOTS)),
                      potions=sum(s.item_count(i) for i in HEALING_POTIONS),
                      kills=getattr(world_events, "kills", 0), hits=self._hits, casts=self._casts,
                      dealt=getattr(world_events, "damage_dealt", 0), taken=getattr(world_events, "damage_taken", 0))

    def name_of(self, object_id: int) -> str | None:
        s = self.session
        if s.party and object_id in s.party.members:
            return s.party.members[object_id].get("name")
        return (s.player_info.get(object_id) or {}).get("name")

    def _self(self, now: float) -> None:
        s = self.session
        level = s.char.level
        if self._level and level > self._level:
            self.emit("level_up", level=level)
        self._level = level
        dead = s.world.dead
        if dead != self._dead:
            self.emit("died" if dead else "revived", at=list(s.position))
        self._dead = dead

    def _party_state(self, now: float) -> None:
        s = self.session
        members = None if s.party is None else {oid: dict(m) for oid, m in s.party.members.items()}
        before = self._party
        if before is None and members is not None:
            self.emit("party_joined", members=[m.get("name") for m in members.values()],
                      leader=self.name_of(s.party.leader_id) or ("me" if s.party.leader_id == s.char.object_id else None))
        elif before is not None and members is None:
            self.emit("party_left")
        elif before is not None and members is not None and set(before) != set(members):
            self.emit("party_changed", joined=[members[o].get("name") for o in set(members) - set(before)],
                      left=[before[o].get("name") for o in set(before) - set(members)])
        self._party = members
        for oid, m in (members or {}).items():
            share = _share(m.get("cur_hp"), m.get("max_hp"))
            if share is None:
                continue
            if share <= 0.0:
                if oid not in self._dead_members:
                    self._dead_members.add(oid)
                    self.emit("member_died", name=m.get("name"))
                continue
            self._dead_members.discard(oid)
            if share < LOW_HP and oid not in self._low:
                self._low.add(oid)
                self.emit("member_low_hp", name=m.get("name"), hp=round(100 * share))
            elif share > RE_ARM_HP:
                self._low.discard(oid)

    def _clan_state(self, now: float) -> None:
        """An invitation into a clan, joining and leaving one, members that come, go, log in and out, a new level."""
        clan = self.session.clan
        invite = clan.invite
        if invite and invite["received"] > self._clan_invite_at:
            self._clan_invite_at = invite["received"]
            self.emit("clan_invite", name=self.name_of(invite["requester_id"]), object_id=invite["requester_id"],
                      clan=invite["clan"], pledge_type=invite["pledge_type"])
        asked = clan.ally_invite
        if asked and asked["received"] > self._ally_invite_at:
            self._ally_invite_at = asked["received"]
            self.emit("ally_invite", name=self.name_of(asked["requester_id"]), ally=asked["ally"])
        before = self._clan
        if clan.settling(now):
            return
        if not clan.in_clan or not clan.listed_at:  # no clan, or its member list has not come yet
            if before is not None:
                self.emit("clan_left", clan=clan.name_of(before[0]))
            self._clan = None
            return
        members = {m.name: m.online for m in clan.members.values()}
        self._clan = (clan.clan_id, clan.level, members)
        if before is None or before[0] != clan.clan_id:
            if before is not None:
                self.emit("clan_left", clan=clan.name_of(before[0]))
            clan_id, rest = clan.clan_id, {k: v for k, v in clan.summary().items() if k != "id"}
            self.emit("clan_joined", clan_id=clan_id, **rest)  # "id" is the event's own number
            return
        if clan.level > before[1]:
            self.emit("clan_level_up", clan=clan.name, level=clan.level)
        own = self.session.char.name
        joined, left = sorted(set(members) - set(before[2])), sorted(set(before[2]) - set(members))
        if joined or left:
            self.emit("clan_changed", clan=clan.name, joined=joined, left=left)
        for name, online in members.items():
            if name != own and name in before[2] and online != before[2][name]:
                self.emit("clan_member_online" if online else "clan_member_offline", name=name)

    def _players(self, now: float) -> None:
        s = self.session
        x, y, _ = s.position
        party = set(s.party.members) if s.party else set()
        for oid, (px, py) in list(s.players.items()):
            if oid in party or math.hypot(px - x, py - y) > NEAR:
                continue
            if now - self._players_seen.get(oid, -1e9) < PLAYER_AGAIN_S:
                self._players_seen[oid] = now
                continue
            self._players_seen[oid] = now
            info = s.player_info.get(oid) or {}
            self.emit("player_near", name=info.get("name"), object_id=oid, base_class=info.get("base_class"),
                      distance=round(math.hypot(px - x, py - y)))

    def _supplies(self, now: float) -> None:
        s = self.session
        char = s.char
        short = {}
        potions = sum(s.item_count(i) for i in HEALING_POTIONS)
        if potions < FEW_POTIONS:
            short["potions"] = potions
        count = shots_in_bag(s)
        if count < FEW_SHOTS:
            short["shots"] = count
        if getattr(char, "weight_penalty", 0):
            short["weight"] = char.weight_penalty
        for what, value in short.items():
            if now - self._supplies_at.get(what, -1e9) >= SUPPLIES_AGAIN_S:
                self._supplies_at[what] = now
                self.emit("low_supplies", what=what, left=value)


def _share(cur, top) -> float | None:
    return None if not top else max(0.0, float(cur or 0) / float(top))


def _pct(cur, top) -> int | None:
    share = _share(cur, top)
    return None if share is None else round(100 * share)

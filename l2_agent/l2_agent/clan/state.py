"""
The clan as a player sees it in the clan window: the members with their units and presence, the level, reputation,
castle and clan hall, the alliance, wars and clan skills. The session feeds it the pledge packets
(:meth:`ClanState.handle`, :meth:`ClanState.handle_ex`); the character, the events of the mind and the clan logic of
the later stages read it.

Where a character is in no clan, the state is empty but still holds the invitation it got and the names of the clans
it asked about.
"""

from __future__ import annotations

import logging
import struct
from dataclasses import dataclass, field
from enum import IntFlag

from l2_client import packets
from l2_client.packets import GameServerExPacket as X
from l2_client.packets import GameServerPacket as G

log = logging.getLogger(__name__)

#: the pledge packets of the session (the ex ones by their sub-opcode)
PACKETS = frozenset({G.ASK_JOIN_PLEDGE, G.JOIN_PLEDGE, G.PLEDGE_SHOW_MEMBER_LIST_ALL, G.PLEDGE_SHOW_MEMBER_LIST_UPDATE,
                     G.PLEDGE_SHOW_MEMBER_LIST_ADD, G.PLEDGE_SHOW_MEMBER_LIST_DELETE,
                     G.PLEDGE_SHOW_MEMBER_LIST_DELETE_ALL, G.PLEDGE_INFO, G.PLEDGE_SHOW_INFO_UPDATE,
                     G.PLEDGE_STATUS_CHANGED, G.MANAGE_PLEDGE_POWER, G.ASK_JOIN_ALLIANCE})
EX_PACKETS = frozenset(int(x) for x in X)
#: members a clan of each level holds in its main unit (Clan.getMaxNrOfMembers); the academy holds 20, a royal guard
#: 20, an order of knights 10
MAIN_UNIT_SIZE = {0: 10, 1: 15, 2: 20, 3: 30}
MAIN_UNIT_SIZE_TOP, ACADEMY_SIZE, ROYAL_GUARD_SIZE, KNIGHTS_SIZE = 40, 20, 20, 10


class Privilege(IntFlag):
    """The privileges of a rank (ClanAccess of the server: bit = position in its list)."""

    INVITE_MEMBER = 1 << 1
    ASSIGN_TITLE = 1 << 2
    ACCESS_WAREHOUSE = 1 << 3
    MODIFY_RANKS = 1 << 4
    WAR_DECLARATION = 1 << 5
    REMOVE_MEMBER = 1 << 6
    CHANGE_CREST = 1 << 7
    DISMISS_MENTEE = 1 << 8
    MEMBER_FAME = 1 << 9
    ACCESS_AIRSHIP = 1 << 10
    HALL_OPEN_DOOR = 1 << 11
    HALL_FUNCTIONS = 1 << 12
    HALL_AUCTION = 1 << 13
    HALL_BANISH = 1 << 14
    HALL_MANAGE_FUNCTIONS = 1 << 15
    CASTLE_OPEN_DOOR = 1 << 16
    CASTLE_MANOR = 1 << 17
    CASTLE_SIEGE = 1 << 18
    CASTLE_FUNCTIONS = 1 << 19
    CASTLE_BANISH = 1 << 20
    CASTLE_VAULT = 1 << 21
    CASTLE_MERCENARIES = 1 << 22
    CASTLE_MANAGE_FUNCTIONS = 1 << 23


@dataclass
class ClanMember:
    """A line of the member list. ``object_id`` is 0 while the member is offline."""

    name: str
    level: int = 0
    class_id: int = 0
    pledge_type: int = packets.PLEDGE_MAIN
    online: bool = False
    object_id: int = 0
    has_sponsor: bool = False
    #: known only after the member's card was asked for (PledgeReceiveMemberInfo / PowerInfo)
    title: str = ""
    grade: int = 0
    seen_at: float = 0.0


#: the server takes the member list away and sends it anew at once (within this time) when a rank or a unit changes
RELIST_S = 10.0
#: a list taken away for less than this may be on its way back: the character has not left yet
SETTLES_S = 2.0
#: what the new list does not tell and stays as it was
KEPT = ("members", "units", "skills", "grades", "grade_privileges", "wars", "attackers")


@dataclass
class ClanState:
    """The clan of one character."""

    clan_id: int = 0
    name: str = ""
    leader: str = ""
    leader_id: int = 0
    level: int = 0
    castle_id: int = 0
    hall_id: int = 0
    rank: int = 0
    reputation: int = 0
    crest_id: int = 0
    ally_id: int = 0
    ally_name: str = ""
    at_war: bool = False
    #: members of every unit by lower-case name (the server compares names without case)
    members: dict[str, ClanMember] = field(default_factory=dict)
    #: the sub-units that exist: pledge type -> {name, leader}
    units: dict[int, dict] = field(default_factory=dict)
    #: clan skills: skill id -> level
    skills: dict[int, int] = field(default_factory=dict)
    #: rank -> how many members hold it (asked for)
    grades: dict[int, int] = field(default_factory=dict)
    #: privileges by rank, as far as the server told them (bit masks of :class:`Privilege`)
    grade_privileges: dict[int, int] = field(default_factory=dict)
    #: names of the clans war is declared on, and of the ones that declared it on this clan (asked for)
    wars: list[str] = field(default_factory=list)
    attackers: list[str] = field(default_factory=list)
    #: an open invitation into a clan: {requester_id, clan, pledge_type, unit, received}
    invite: dict | None = None
    #: an open invitation of the clan into an alliance (the leader's): {requester_id, ally, received}
    ally_invite: dict | None = None
    #: the server let the character into a clan: (clan id, when)
    joined: tuple[int, float] | None = None
    #: when the member list was taken away (the character left, was expelled, or the clan was dissolved)
    left_at: float = 0.0
    #: when the whole member list came last
    listed_at: float = 0.0
    #: names of clans by id, the character's own and the ones asked about (PledgeInfo): id -> (name, alliance)
    names: dict[int, tuple[str, str]] = field(default_factory=dict)
    #: what the list taken away last had: (clan id, {field: value} of :data:`KEPT`)
    _cleared: tuple[int, dict] | None = field(default=None, repr=False)

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------

    @property
    def in_clan(self) -> bool:
        return self.clan_id != 0

    def settling(self, now: float) -> bool:
        """The member list was taken away a moment ago: gone, or sent anew at once (:data:`RELIST_S`)."""
        return not self.in_clan and self._cleared is not None and now - self.left_at < SETTLES_S

    def member(self, name: str) -> ClanMember | None:
        return self.members.get(name.lower())

    def online(self) -> list[ClanMember]:
        return [m for m in self.members.values() if m.online]

    def unit(self, pledge_type: int) -> list[ClanMember]:
        return [m for m in self.members.values() if m.pledge_type == pledge_type]

    def room(self, pledge_type: int = packets.PLEDGE_MAIN) -> int:
        """Free places in a unit (0 for a unit the clan has not made)."""
        if not self.in_clan:
            return 0
        if pledge_type == packets.PLEDGE_MAIN:
            size = MAIN_UNIT_SIZE.get(self.level, MAIN_UNIT_SIZE_TOP)
        elif pledge_type not in self.units:
            return 0
        elif pledge_type == packets.PLEDGE_ACADEMY:
            size = ACADEMY_SIZE
        else:
            size = ROYAL_GUARD_SIZE if pledge_type in packets.PLEDGE_ROYAL_GUARDS else KNIGHTS_SIZE
        return max(0, size - len(self.unit(pledge_type)))

    def is_leader(self, name: str) -> bool:
        return self.in_clan and name.lower() == self.leader.lower()

    def may(self, privileges: int, what: Privilege) -> bool:
        """Does a character with the privilege mask of its UserInfo hold ``what``?"""
        return self.in_clan and bool(privileges & what)

    def name_of(self, clan_id: int) -> str | None:
        known = self.names.get(clan_id)
        return known[0] if known else None

    def summary(self) -> dict:
        """The clan in a few words, for the mind's status and the journal."""
        if not self.in_clan:
            return {}
        return {"id": self.clan_id, "name": self.name, "leader": self.leader, "level": self.level,
                "reputation": self.reputation, "members": len(self.members), "online": len(self.online()),
                "castle": self.castle_id, "hall": self.hall_id, "ally": self.ally_name, "at_war": self.at_war}

    # ------------------------------------------------------------------
    # Packets
    # ------------------------------------------------------------------

    def handle(self, pid: int, body: bytes, now: float) -> None:
        """A pledge packet of the server (one of :data:`PACKETS`). A packet that cannot be read is left out."""
        try:
            self._handle(pid, body, now)
        except (struct.error, IndexError):
            log.warning("clan packet 0x%02X not read (%d bytes)", pid, len(body))

    def handle_ex(self, sub: int, body: bytes, now: float) -> None:
        """A pledge ExPacket (one of :data:`EX_PACKETS`)."""
        try:
            self._handle_ex(sub, body, now)
        except (struct.error, IndexError):
            log.warning("clan packet 0xFE:%02X not read (%d bytes)", sub, len(body))

    def _handle(self, pid: int, body: bytes, now: float) -> None:
        if pid == G.ASK_JOIN_PLEDGE:
            self.invite = {**packets.parse_ask_join_pledge(body), "received": now}
        elif pid == G.ASK_JOIN_ALLIANCE:
            self.ally_invite = {**packets.parse_ask_join_ally(body), "received": now}
        elif pid == G.JOIN_PLEDGE:
            self.joined = (packets.parse_int(body), now)
            self.invite = None
        elif pid == G.PLEDGE_SHOW_MEMBER_LIST_ALL:
            self._take_list(packets.parse_pledge_member_list_all(body), now)
        elif pid == G.PLEDGE_SHOW_MEMBER_LIST_DELETE_ALL:
            self._leave(now)
        elif pid == G.PLEDGE_INFO:
            info = packets.parse_pledge_info(body)
            self.names[info["clan_id"]] = (info["name"], info["ally_name"])
        elif pid == G.PLEDGE_SHOW_INFO_UPDATE:
            info = packets.parse_pledge_info_update(body)
            if not self.clan_id or info["clan_id"] == self.clan_id:
                self._take_head(info)
        elif pid == G.PLEDGE_STATUS_CHANGED:
            status = packets.parse_pledge_status_changed(body)
            if not self.clan_id or status["clan_id"] == self.clan_id:
                self.clan_id, self.leader_id = status["clan_id"], status["leader_id"]
                self.crest_id, self.ally_id = status["crest_id"], status["ally_id"]
        elif not self.in_clan:
            return  # member lines of a clan the character is not in (yet): the whole list follows
        elif pid == G.PLEDGE_SHOW_MEMBER_LIST_ADD:
            added = packets.parse_pledge_member_add(body)
            member = self.members.setdefault(added["name"].lower(), ClanMember(added["name"]))
            member.level, member.class_id = added["level"], added["class_id"]
            member.pledge_type, member.seen_at = added["pledge_type"], now
            # the line carries no object id: one known from the list is kept while the member stays online
            member.online = added["online"]
            if not member.online:
                member.object_id = 0
        elif pid == G.PLEDGE_SHOW_MEMBER_LIST_UPDATE:
            update = packets.parse_pledge_member_update(body)
            member = self.members.setdefault(update["name"].lower(), ClanMember(update["name"]))
            member.level, member.class_id = update["level"], update["class_id"]
            member.online, member.object_id = update["online"], update["object_id"]
            member.has_sponsor, member.seen_at = update["has_sponsor"], now
            if update["pledge_type"] is not None:
                member.pledge_type = update["pledge_type"]
        elif pid == G.PLEDGE_SHOW_MEMBER_LIST_DELETE:
            self.members.pop(packets.parse_pledge_member_delete(body).lower(), None)

    def _handle_ex(self, sub: int, body: bytes, now: float) -> None:
        if sub == X.PLEDGE_SKILL_LIST:
            self.skills = packets.parse_pledge_skill_list(body)
        elif sub == X.PLEDGE_SKILL_LIST_ADD:
            skill_id, level = packets.parse_pledge_skill_add(body)
            self.skills[skill_id] = level
        elif sub == X.PLEDGE_POWER_GRADE_LIST:
            self.grades = packets.parse_pledge_power_grades(body)
        elif sub == X.PLEDGE_RECEIVE_POWER_INFO:
            info = packets.parse_pledge_power_info(body)
            self.grade_privileges[info["grade"]] = info["privileges"]
            member = self.member(info["name"])
            if member:
                member.grade = info["grade"]
        elif sub == X.PLEDGE_RECEIVE_MEMBER_INFO:
            info = packets.parse_pledge_member_info(body)
            member = self.member(info["name"])
            if member:
                member.title, member.grade, member.pledge_type = info["title"], info["grade"], info["pledge_type"]
        elif sub == X.PLEDGE_RECEIVE_WAR_LIST:
            listed = packets.parse_pledge_war_list(body)
            if listed["attackers"]:
                self.attackers = listed["clans"]
            else:
                self.wars = listed["clans"]
        elif sub == X.PLEDGE_RECEIVE_SUB_PLEDGE_CREATED:
            unit = packets.parse_sub_pledge_created(body)
            self.units[unit["pledge_type"]] = {"name": unit["name"], "leader": unit["leader"]}

    def _take_head(self, info: dict) -> None:
        self.clan_id = info["clan_id"]
        for key in ("level", "castle_id", "hall_id", "rank", "reputation", "crest_id", "ally_id", "ally_name", "at_war"):
            setattr(self, key, info[key])

    def _take_list(self, listed: dict, now: float) -> None:
        """The whole list of one unit; the server sends the main unit and adds the sub-units line by line."""
        if not self.in_clan and self._cleared is not None and self._cleared[0] == listed["clan_id"] \
                and now - self.left_at <= RELIST_S:
            # Clan.broadcastClanStatus (a rank given, a unit founded): "delete all" and the list anew, without the
            # ranks, skills and units, which are as they were
            self.__dict__.update(self._cleared[1])
            self.clan_id = listed["clan_id"]
        self._cleared = None
        if listed["clan_id"] != self.clan_id:  # another clan than before: nothing of the old one is true
            self.members.clear()
            self.units.clear()
            self.skills.clear()
            self.grades.clear()
            self.grade_privileges.clear()
            self.wars, self.attackers = [], []
        self._take_head(listed)
        self.name, self.leader = listed["name"], listed["leader"]
        self.names[self.clan_id] = (self.name, self.ally_name)
        unit, before = listed["pledge_type"], self.members
        # a member of this unit that the list no longer names is gone; the other units keep their lines
        self.members = {key: m for key, m in before.items() if m.pledge_type != unit}
        for line in listed["members"]:
            old = before.get(line["name"].lower())
            self.members[line["name"].lower()] = ClanMember(
                line["name"], line["level"], line["class_id"], unit, line["online"], line["object_id"],
                line["has_sponsor"], old.title if old else "", old.grade if old else 0, now)
        self.listed_at = now
        self.left_at = 0.0

    def _leave(self, now: float) -> None:
        # back to the state of a character without a clan; what it knows of other clans stays
        cleared = (self.clan_id, {name: getattr(self, name) for name in KEPT})
        self.__dict__.update(ClanState(names=self.names, invite=self.invite, left_at=now).__dict__)
        self._cleared = cleared if cleared[0] else None

"""
The clan window of the agent: the pledge packets as the server writes them (serverpackets/Pledge*.java), the state
kept from them and the events the mind hears.

    python -m unittest tests.test_clan_state
"""

import struct
import unittest
from types import SimpleNamespace

from l2_agent.clan import ClanState, Privilege
from l2_agent.mind.events import EventFeed
from l2_client import packets
from l2_client.packets import GameServerExPacket as X
from l2_client.packets import GameServerPacket as G


def text(value: str) -> bytes:
    return value.encode("utf-16-le") + b"\x00\x00"


def ints(*values: int) -> bytes:
    return struct.pack(f"<{len(values)}i", *values)


def ex(sub: int, payload: bytes) -> bytes:
    return bytes([G.EX_PACKET]) + struct.pack("<H", sub) + payload


def head(level=1, castle=0, hall=0, reputation=0, ally_id=0, ally="", at_war=0) -> bytes:
    """Crest .. war flag, as PledgeShowMemberListAll and PledgeShowInfoUpdate write them."""
    return ints(0, level, castle, hall, 0, reputation, 0, 0, ally_id) + text(ally) + ints(0, at_war)


def member_list(members, clan_id=7, name="Wolves", leader="Aldric", pledge_type=0, **clan) -> bytes:
    """``members``: (name, level, class id, object id or 0 when offline)."""
    body = bytes([G.PLEDGE_SHOW_MEMBER_LIST_ALL]) + ints(0, clan_id, pledge_type) + text(name) + text(leader)
    body += head(**clan) + ints(len(members))
    for member, level, class_id, object_id in members:
        body += text(member) + ints(level, class_id, 0, 1, object_id, 0)
    return body


WOLVES = [("Aldric", 24, 4, 1001), ("Mira", 22, 15, 1002), ("Borvik", 21, 54, 0)]


def wolves() -> ClanState:
    clan = ClanState()
    clan.handle(G.PLEDGE_SHOW_MEMBER_LIST_ALL, member_list(WOLVES), 10.0)
    return clan


class RequestTest(unittest.TestCase):
    """What the agent sends is what the server reads (clientpackets/Request*Pledge*.java)."""

    def test_invite_and_answer(self):
        self.assertEqual(packets.build_request_join_pledge(1002), struct.pack("<HBii", 11, 0x24, 1002, 0))
        self.assertEqual(packets.build_request_join_pledge(1002, packets.PLEDGE_ACADEMY)[-4:], ints(-1))
        self.assertEqual(packets.build_answer_join_pledge(True), struct.pack("<HBi", 7, 0x25, 1))
        self.assertEqual(packets.build_withdraw_pledge(), struct.pack("<HB", 3, 0x26))

    def test_names_are_sent_as_the_server_reads_them(self):
        self.assertEqual(packets.build_oust_pledge_member("Mira")[2:], bytes([0x27]) + text("Mira"))
        self.assertEqual(packets.build_pledge_set_member_power_grade("Mira", 3)[2:],
                         bytes([0xD0, 0x1C, 0x00]) + text("Mira") + ints(3))
        self.assertEqual(packets.build_request_pledge_member_info("Mira")[2:],
                         bytes([0xD0, 0x1D, 0x00]) + ints(0) + text("Mira"))
        self.assertEqual(packets.build_request_pledge_war_list(attackers=True)[2:], bytes([0xD0, 0x1E, 0x00]) + ints(0, 1))


class MemberListTest(unittest.TestCase):
    """The member list and the lines that change it."""

    def test_the_list_fills_the_clan(self):
        clan = wolves()
        self.assertTrue(clan.in_clan)
        self.assertEqual((clan.clan_id, clan.name, clan.leader, clan.level), (7, "Wolves", "Aldric", 1))
        self.assertEqual([m.name for m in clan.online()], ["Aldric", "Mira"])
        self.assertEqual(clan.member("borvik").object_id, 0)
        self.assertTrue(clan.is_leader("ALDRIC"))
        self.assertEqual(clan.room(), 15 - 3)
        self.assertEqual(clan.name_of(7), "Wolves")

    def test_members_come_go_and_log_out(self):
        clan = wolves()
        clan.handle(G.PLEDGE_SHOW_MEMBER_LIST_ADD,
                    bytes([G.PLEDGE_SHOW_MEMBER_LIST_ADD]) + text("Seliora") + ints(25, 30, 0, 1, 1, 0), 11.0)
        self.assertTrue(clan.member("Seliora").online)
        # Mira logs out: the server sends 0 for the object id and for the unit
        clan.handle(G.PLEDGE_SHOW_MEMBER_LIST_UPDATE,
                    bytes([G.PLEDGE_SHOW_MEMBER_LIST_UPDATE]) + text("Mira") + ints(23, 15, 1, 0, 0, 0, 0), 12.0)
        mira = clan.member("Mira")
        self.assertEqual((mira.online, mira.level, mira.pledge_type), (False, 23, 0))
        clan.handle(G.PLEDGE_SHOW_MEMBER_LIST_DELETE, bytes([G.PLEDGE_SHOW_MEMBER_LIST_DELETE]) + text("Borvik"), 13.0)
        self.assertIsNone(clan.member("Borvik"))
        self.assertEqual(len(clan.members), 3)

    def test_a_new_list_drops_who_is_gone_but_keeps_the_other_units(self):
        clan = wolves()
        clan.handle_ex(X.PLEDGE_RECEIVE_SUB_PLEDGE_CREATED,
                       ex(X.PLEDGE_RECEIVE_SUB_PLEDGE_CREATED, ints(1, -1) + text("Cubs") + text("")), 10.0)
        clan.handle(G.PLEDGE_SHOW_MEMBER_LIST_ADD,
                    bytes([G.PLEDGE_SHOW_MEMBER_LIST_ADD]) + text("Pup") + ints(12, 0, 0, 1, 1, -1), 10.0)
        clan.handle(G.PLEDGE_SHOW_MEMBER_LIST_ALL, member_list(WOLVES[:2], level=5), 20.0)
        self.assertEqual(sorted(m.name for m in clan.members.values()), ["Aldric", "Mira", "Pup"])
        self.assertEqual(clan.units[-1]["name"], "Cubs")
        self.assertEqual(clan.room(packets.PLEDGE_ACADEMY), 19)
        self.assertEqual(clan.room(packets.PLEDGE_ROYAL_GUARDS[0]), 0)  # no such unit yet
        self.assertEqual(clan.room(), 40 - 2)

    def test_the_list_sent_anew_keeps_ranks_and_skills(self):
        """A rank given: "delete all" and the whole list without the ranks (Clan.broadcastClanStatus)."""
        clan = wolves()
        clan.member("Mira").grade = 3
        clan.skills[370] = 1
        clan.handle(G.PLEDGE_SHOW_MEMBER_LIST_DELETE_ALL, bytes([G.PLEDGE_SHOW_MEMBER_LIST_DELETE_ALL]), 30.0)
        self.assertFalse(clan.in_clan)
        clan.handle(G.PLEDGE_SHOW_MEMBER_LIST_ALL, member_list(WOLVES[:2]), 30.1)
        self.assertEqual((clan.member("Mira").grade, clan.skills), (3, {370: 1}))
        self.assertIsNone(clan.member("Borvik"))
        # another clan, or the same one much later: nothing is kept
        clan.handle(G.PLEDGE_SHOW_MEMBER_LIST_DELETE_ALL, bytes([G.PLEDGE_SHOW_MEMBER_LIST_DELETE_ALL]), 40.0)
        clan.handle(G.PLEDGE_SHOW_MEMBER_LIST_ALL, member_list(WOLVES), 90.0)
        self.assertEqual((clan.member("Mira").grade, clan.skills), (0, {}))

    def test_leaving_empties_the_clan_and_keeps_the_names(self):
        clan = wolves()
        clan.handle(G.PLEDGE_SHOW_MEMBER_LIST_DELETE_ALL, bytes([G.PLEDGE_SHOW_MEMBER_LIST_DELETE_ALL]), 30.0)
        self.assertFalse(clan.in_clan)
        self.assertEqual((clan.members, clan.left_at, clan.summary()), ({}, 30.0, {}))
        self.assertEqual(clan.name_of(7), "Wolves")
        self.assertEqual(clan.room(), 0)

    def test_the_clan_grows(self):
        clan = wolves()
        update = bytes([G.PLEDGE_SHOW_INFO_UPDATE]) + ints(7) + head(level=3, hall=22, reputation=140, ally_id=9,
                                                                    ally="Pact", at_war=1)
        clan.handle(G.PLEDGE_SHOW_INFO_UPDATE, update, 40.0)
        self.assertEqual((clan.level, clan.hall_id, clan.reputation, clan.ally_name, clan.at_war),
                         (3, 22, 140, "Pact", True))
        clan.handle(G.PLEDGE_STATUS_CHANGED, bytes([G.PLEDGE_STATUS_CHANGED]) + ints(1002, 7, 5, 9, 0, 0, 0), 41.0)
        self.assertEqual((clan.leader_id, clan.crest_id), (1002, 5))
        self.assertEqual(clan.summary()["members"], 3)

    def test_a_broken_packet_changes_nothing(self):
        clan = wolves()
        clan.handle(G.PLEDGE_SHOW_INFO_UPDATE, bytes([G.PLEDGE_SHOW_INFO_UPDATE, 1, 2]), 50.0)
        clan.handle_ex(X.PLEDGE_SKILL_LIST, ex(X.PLEDGE_SKILL_LIST, ints(3)), 50.0)
        self.assertEqual((clan.level, clan.skills), (1, {}))


class InvitationTest(unittest.TestCase):
    """AskJoinPledge, JoinPledge and the names of other clans."""

    def test_into_the_main_clan(self):
        clan = ClanState()
        clan.handle(G.ASK_JOIN_PLEDGE, bytes([G.ASK_JOIN_PLEDGE]) + ints(1001) + text("Wolves"), 5.0)
        self.assertEqual(clan.invite, {"requester_id": 1001, "clan": "Wolves", "pledge_type": 0, "unit": "",
                                       "received": 5.0})
        clan.handle(G.JOIN_PLEDGE, bytes([G.JOIN_PLEDGE]) + ints(7), 6.0)
        self.assertEqual((clan.joined, clan.invite), ((7, 6.0), None))
        self.assertFalse(clan.in_clan)  # until the member list comes

    def test_into_a_unit(self):
        academy = packets.parse_ask_join_pledge(bytes([G.ASK_JOIN_PLEDGE]) + ints(1001) + text("Wolves") + ints(-1)
                                                + text("Wolves"))
        self.assertEqual((academy["clan"], academy["pledge_type"], academy["unit"]), ("Wolves", -1, ""))
        guard = packets.parse_ask_join_pledge(bytes([G.ASK_JOIN_PLEDGE]) + ints(1001) + text("Fangs") + ints(100)
                                              + text("Wolves"))
        self.assertEqual((guard["clan"], guard["pledge_type"], guard["unit"]), ("Wolves", 100, "Fangs"))

    def test_names_of_other_clans(self):
        clan = ClanState()
        clan.handle(G.PLEDGE_INFO, bytes([G.PLEDGE_INFO]) + ints(12) + text("Ravens") + text("Pact"), 1.0)
        self.assertEqual(clan.names[12], ("Ravens", "Pact"))
        self.assertIsNone(clan.name_of(13))


class ExtrasTest(unittest.TestCase):
    """The ExPackets: clan skills, ranks, member cards, wars."""

    def test_skills_ranks_cards_and_wars(self):
        clan = wolves()
        clan.handle_ex(X.PLEDGE_SKILL_LIST, ex(X.PLEDGE_SKILL_LIST, ints(2, 370, 1, 373, 2)), 1.0)
        clan.handle_ex(X.PLEDGE_SKILL_LIST_ADD, ex(X.PLEDGE_SKILL_LIST_ADD, ints(370, 2)), 2.0)
        self.assertEqual(clan.skills, {370: 2, 373: 2})
        clan.handle_ex(X.PLEDGE_POWER_GRADE_LIST, ex(X.PLEDGE_POWER_GRADE_LIST, ints(2, 1, 1, 5, 2)), 3.0)
        self.assertEqual(clan.grades, {1: 1, 5: 2})
        mask = Privilege.INVITE_MEMBER | Privilege.ACCESS_WAREHOUSE
        clan.handle_ex(X.PLEDGE_RECEIVE_POWER_INFO, ex(X.PLEDGE_RECEIVE_POWER_INFO, ints(2) + text("Mira") + ints(mask)), 4.0)
        self.assertEqual(clan.member("Mira").grade, 2)
        self.assertTrue(clan.may(clan.grade_privileges[2], Privilege.INVITE_MEMBER))
        self.assertFalse(clan.may(clan.grade_privileges[2], Privilege.REMOVE_MEMBER))
        card = ints(0) + text("Mira") + text("Scout") + ints(2) + text("Wolves") + text("")
        clan.handle_ex(X.PLEDGE_RECEIVE_MEMBER_INFO, ex(X.PLEDGE_RECEIVE_MEMBER_INFO, card), 5.0)
        self.assertEqual(clan.member("Mira").title, "Scout")
        clan.handle_ex(X.PLEDGE_RECEIVE_WAR_LIST, ex(X.PLEDGE_RECEIVE_WAR_LIST, ints(0, 0, 1) + text("Ravens") + ints(0, 0)), 6.0)
        clan.handle_ex(X.PLEDGE_RECEIVE_WAR_LIST, ex(X.PLEDGE_RECEIVE_WAR_LIST, ints(1, 0, 2) + text("Owls") + ints(1, 1)), 7.0)
        self.assertEqual((clan.wars, clan.attackers), (["Ravens"], ["Owls"]))  # the second attacker no longer exists
        # the card and the rank outlive a new list
        clan.handle(G.PLEDGE_SHOW_MEMBER_LIST_ALL, member_list(WOLVES), 8.0)
        self.assertEqual((clan.member("Mira").title, clan.member("Mira").grade), ("Scout", 2))

    def test_another_clan_starts_clean(self):
        clan = wolves()
        clan.handle_ex(X.PLEDGE_SKILL_LIST, ex(X.PLEDGE_SKILL_LIST, ints(1, 370, 1)), 1.0)
        clan.handle(G.PLEDGE_SHOW_MEMBER_LIST_ALL, member_list([("Kara", 30, 2, 2001)], clan_id=12, name="Ravens",
                                                               leader="Kara"), 2.0)
        self.assertEqual((clan.name, list(clan.members), clan.skills), ("Ravens", ["kara"], {}))


class EventTest(unittest.TestCase):
    """What the mind hears of the clan."""

    def setUp(self):
        self.clan = ClanState()
        char = SimpleNamespace(name="Mira", level=22, object_id=1002, cur_hp=1, max_hp=1, cur_mp=1, max_mp=1,
                               weight_penalty=0, exp=0)
        self.session = SimpleNamespace(
            clan=self.clan, chat=[], listeners=[], char=char, party=None, party_invite=None, trade_request=None,
            trade=None, trade_result=None, players={}, player_info={1001: {"name": "Aldric"}}, position=(0, 0, 0),
            adena=0, item_count=lambda item: 1000, items_of=lambda item: [],
            world=SimpleNamespace(ready=True, dead=False, events=None, char=char))
        self.feed = EventFeed(self.session)
        self.now = 100.0

    def kinds(self) -> list[tuple]:
        self.now += 1.0
        self.feed.poll(self.now)
        return [(e.kind, e.data) for e in self.feed.take() if e.kind.startswith("clan")]

    def test_the_heartbeat_counts_own_hits_and_skills(self):
        listener = self.session.listeners[0]

        def blow(attacker):
            return bytes([G.ATTACK]) + ints(attacker, 5, 40) + bytes(1 + 12 + 2 + 12)

        def cast(caster, skill):
            return bytes([G.MAGIC_SKILL_USE]) + ints(caster, 5, skill, 1, 1000, 1000) + bytes(28)

        for body in (blow(1002), blow(1002), blow(77), cast(1002, 1230), cast(77, 1230), cast(1002, 2039)):
            listener(body, 1.0)
        self.feed._heartbeat = 0.0
        self.now += 1.0
        self.feed.poll(self.now)
        beat = next(e.data for e in self.feed.take() if e.kind == "heartbeat")
        self.assertEqual((beat["hits"], beat["casts"]), (2, 1))  # another's do not count, nor does a shot

    def test_from_the_invitation_to_leaving(self):
        self.assertEqual(self.kinds(), [])
        self.clan.handle(G.ASK_JOIN_PLEDGE, bytes([G.ASK_JOIN_PLEDGE]) + ints(1001) + text("Wolves"), self.now)
        self.assertEqual(self.kinds(), [("clan_invite", {"name": "Aldric", "object_id": 1001, "clan": "Wolves",
                                                         "pledge_type": 0})])
        self.assertEqual(self.kinds(), [])  # told once
        self.clan.handle(G.JOIN_PLEDGE, bytes([G.JOIN_PLEDGE]) + ints(7), self.now)
        self.clan.handle(G.PLEDGE_SHOW_INFO_UPDATE, bytes([G.PLEDGE_SHOW_INFO_UPDATE]) + ints(7) + head(), self.now)
        self.assertEqual(self.kinds(), [])  # the list has not come yet
        self.clan.handle(G.PLEDGE_SHOW_MEMBER_LIST_ALL, member_list(WOLVES), self.now)
        (kind, data), = self.kinds()
        self.assertEqual((kind, data["name"], data["members"], data["online"]), ("clan_joined", "Wolves", 3, 2))
        self.assertEqual(data["clan_id"], 7)
        self.assertNotIn("id", data)  # that is the event's own number

        self.clan.handle(G.PLEDGE_SHOW_MEMBER_LIST_ADD,
                         bytes([G.PLEDGE_SHOW_MEMBER_LIST_ADD]) + text("Seliora") + ints(25, 30, 0, 1, 1, 0), self.now)
        self.clan.handle(G.PLEDGE_SHOW_MEMBER_LIST_UPDATE,
                         bytes([G.PLEDGE_SHOW_MEMBER_LIST_UPDATE]) + text("Aldric") + ints(24, 4, 0, 0, 0, 0, 0), self.now)
        self.assertEqual(self.kinds(), [("clan_changed", {"clan": "Wolves", "joined": ["Seliora"], "left": []}),
                                        ("clan_member_offline", {"name": "Aldric"})])
        self.clan.handle(G.PLEDGE_SHOW_INFO_UPDATE, bytes([G.PLEDGE_SHOW_INFO_UPDATE]) + ints(7) + head(level=2), self.now)
        self.assertEqual(self.kinds(), [("clan_level_up", {"clan": "Wolves", "level": 2})])
        self.clan.handle(G.PLEDGE_SHOW_MEMBER_LIST_DELETE_ALL, bytes([G.PLEDGE_SHOW_MEMBER_LIST_DELETE_ALL]), self.now)
        self.assertEqual(self.kinds(), [])  # perhaps the server only sends the list anew (a rank given)
        self.clan.handle(G.PLEDGE_SHOW_MEMBER_LIST_ALL, member_list(WOLVES, level=2), self.now)
        self.assertNotIn("clan_joined", [kind for kind, _ in self.kinds()])
        self.clan.handle(G.PLEDGE_SHOW_MEMBER_LIST_DELETE_ALL, bytes([G.PLEDGE_SHOW_MEMBER_LIST_DELETE_ALL]), self.now)
        self.now += 2.0
        self.assertEqual(self.kinds(), [("clan_left", {"clan": "Wolves"})])
        self.assertEqual(self.kinds(), [])


if __name__ == "__main__":
    unittest.main()

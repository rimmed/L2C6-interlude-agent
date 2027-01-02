"""
Lineage2 C6 Interlude -- packet builders and parsers for all known server packets.

The MIT License (MIT)

Copyright (c) 2026 Viacheslav Reutskyi <viacheslav.reutskyi@gmail.com>

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

import re
import struct
from enum import IntEnum

# ---------------------------------------------------------------------------
# Opcodes
#
# Names and values mirror the server sources (L2J_Mobius_CT_0_Interlude):
# gameserver/network/ServerPackets.java, ClientPackets.java, ExClientPackets.java and
# loginserver/network/LoginClientPackets.java + loginserver/network/serverpackets/*.java.
# Login and game server use separate opcode spaces, and so do both directions, so the same
# byte means different packets in different enums (e.g. 0xA8 is the client's RequestNetPing
# but the server's AskJoinAlliance).
# ---------------------------------------------------------------------------


class LoginServerPacket(IntEnum):
    """Login server -> client."""

    INIT = 0x00
    LOGIN_FAIL = 0x01
    ACCOUNT_KICKED = 0x02
    LOGIN_OK = 0x03
    SERVER_LIST = 0x04
    PLAY_FAIL = 0x06
    PLAY_OK = 0x07
    GG_AUTH = 0x0B


class LoginClientPacket(IntEnum):
    """Client -> login server."""

    REQUEST_AUTH_LOGIN = 0x00
    REQUEST_SERVER_LOGIN = 0x02
    REQUEST_SERVER_LIST = 0x05
    AUTH_GAME_GUARD = 0x07


class GameServerPacket(IntEnum):
    """Game server -> client (the subset the client knows about)."""

    KEY_PACKET = 0x00
    CHAR_MOVE_TO_LOCATION = 0x01
    CHAR_INFO = 0x03
    USER_INFO = 0x04
    ATTACK = 0x05
    DIE = 0x06
    REVIVE = 0x07
    SPAWN_ITEM = 0x0B
    DROP_ITEM = 0x0C
    GET_ITEM = 0x0D
    STATUS_UPDATE = 0x0E
    NPC_HTML_MESSAGE = 0x0F
    SELL_LIST = 0x10
    BUY_LIST = 0x11
    DELETE_OBJECT = 0x12
    WAREHOUSE_DEPOSIT_LIST = 0x41
    WAREHOUSE_WITHDRAW_LIST = 0x42
    ACQUIRE_SKILL_LIST = 0x8A
    ACQUIRE_SKILL_INFO = 0x8B
    ACQUIRE_SKILL_DONE = 0x8E
    CHAR_SELECT_INFO = 0x13
    LOGIN_FAIL = 0x14
    CHAR_SELECTED = 0x15
    NPC_INFO = 0x16
    CHAR_TEMPLATES = 0x17
    CHAR_CREATE_OK = 0x19
    CHAR_CREATE_FAIL = 0x1A
    ACTION_FAILED = 0x25
    LEAVE_WORLD = 0x7E
    ITEM_LIST = 0x1B
    SUNRISE = 0x1C
    SUNSET = 0x1D
    SERVER_CLOSE = 0x26
    INVENTORY_UPDATE = 0x27
    TELEPORT_TO_LOCATION = 0x28
    TARGET_SELECTED = 0x29
    CHANGE_WAIT_TYPE = 0x2F
    MAGIC_SKILL_USE = 0x48
    CREATURE_SAY = 0x4A
    SKILL_LIST = 0x58
    SYSTEM_MESSAGE = 0x64
    CHOOSE_INVENTORY_ITEM = 0x6F  # the scroll just used wants a piece to enchant
    ENCHANT_RESULT = 0x81
    ABNORMAL_STATUS_UPDATE = 0x7F
    QUEST_LIST = 0x80
    TUTORIAL_SHOW_HTML = 0xA0
    TUTORIAL_SHOW_QUESTION_MARK = 0xA1
    TUTORIAL_ENABLE_CLIENT_EVENT = 0xA2
    TUTORIAL_CLOSE_HTML = 0xA3
    ASK_JOIN_ALLIANCE = 0xA8
    RIDE = 0x86
    PET_INFO = 0xB1
    PET_ITEM_LIST = 0xB2
    PET_INVENTORY_UPDATE = 0xB3
    PET_STATUS_UPDATE = 0xB5
    PET_DELETE = 0xB6
    SET_SUMMON_REMAIN_TIME = 0xD1
    SKILL_COOL_TIME = 0xC1
    NET_PING = 0xD3  # only ever the answer to the client's RequestNetPing
    CONFIRM_DLG = 0xED
    ETC_STATUS_UPDATE = 0xF3
    GAME_GUARD_QUERY = 0xF9
    TRADE_START = 0x1E
    TRADE_OWN_ADD = 0x20
    TRADE_OTHER_ADD = 0x21
    TRADE_DONE = 0x22
    ASK_JOIN_PARTY = 0x39
    JOIN_PARTY = 0x3A
    PARTY_SMALL_WINDOW_ALL = 0x4E
    PARTY_SMALL_WINDOW_ADD = 0x4F
    PARTY_SMALL_WINDOW_DELETE_ALL = 0x50
    PARTY_SMALL_WINDOW_DELETE = 0x51
    PARTY_SMALL_WINDOW_UPDATE = 0x52
    SEND_TRADE_REQUEST = 0x5E
    TRADE_PRESS_OWN_OK = 0x75
    TRADE_PRESS_OTHER_OK = 0x7C
    PARTY_MEMBER_POSITION = 0xA7
    MULTI_SELL_LIST = 0xD0
    RECIPE_BOOK_ITEM_LIST = 0xD6
    RECIPE_ITEM_MAKE_INFO = 0xD7
    RECIPE_SHOP_SELL_LIST = 0xD9
    RECIPE_SHOP_MSG = 0xDB
    RADAR_CONTROL = 0xEB
    PARTY_SPELLED = 0xEE
    PRIVATE_STORE_MANAGE_LIST_SELL = 0x9A
    PRIVATE_STORE_LIST_SELL = 0x9B
    PRIVATE_STORE_MSG_SELL = 0x9C
    PRIVATE_STORE_MANAGE_LIST_BUY = 0xB7
    PRIVATE_STORE_LIST_BUY = 0xB8
    PRIVATE_STORE_MSG_BUY = 0xB9
    MANAGE_PLEDGE_POWER = 0x30
    ASK_JOIN_PLEDGE = 0x32
    JOIN_PLEDGE = 0x33
    PLEDGE_SHOW_MEMBER_LIST_ALL = 0x53
    PLEDGE_SHOW_MEMBER_LIST_UPDATE = 0x54
    PLEDGE_SHOW_MEMBER_LIST_ADD = 0x55
    PLEDGE_SHOW_MEMBER_LIST_DELETE = 0x56
    PLEDGE_SHOW_MEMBER_LIST_DELETE_ALL = 0x82
    PLEDGE_INFO = 0x83
    PLEDGE_SHOW_INFO_UPDATE = 0x88
    PLEDGE_STATUS_CHANGED = 0xCD
    EX_PACKET = 0xFE


class GameServerExPacket(IntEnum):
    """Sub-opcodes (uint16) of :attr:`GameServerPacket.EX_PACKET` the clan state reads."""

    PLEDGE_SKILL_LIST = 0x39
    PLEDGE_SKILL_LIST_ADD = 0x3A
    PLEDGE_POWER_GRADE_LIST = 0x3B
    PLEDGE_RECEIVE_POWER_INFO = 0x3C
    PLEDGE_RECEIVE_MEMBER_INFO = 0x3D
    PLEDGE_RECEIVE_WAR_LIST = 0x3E
    PLEDGE_RECEIVE_SUB_PLEDGE_CREATED = 0x3F


class GameClientPacket(IntEnum):
    """Client -> game server."""

    PROTOCOL_VERSION = 0x00
    MOVE_TO_LOCATION = 0x01
    ENTER_WORLD = 0x03
    ACTION = 0x04
    AUTH_LOGIN = 0x08
    LOGOUT = 0x09
    ATTACK_REQUEST = 0x0A
    CHARACTER_CREATE = 0x0B
    CHARACTER_SELECT = 0x0D
    NEW_CHARACTER = 0x0E
    USE_ITEM = 0x14
    SEND_WARE_HOUSE_DEPOSIT_LIST = 0x31
    SEND_WARE_HOUSE_WITH_DRAW_LIST = 0x32
    REQUEST_SELL_ITEM = 0x1E
    REQUEST_BUY_ITEM = 0x1F
    REQUEST_LINK_HTML = 0x20
    REQUEST_BYPASS_TO_SERVER = 0x21
    SEND_BYPASS_BUILD_CMD = 0x5B
    REQUEST_MAGIC_SKILL_USE = 0x2F
    REQUEST_ACTION_USE = 0x45
    APPEARING = 0x30
    SAY2 = 0x38
    VALIDATE_POSITION = 0x48
    REQUEST_QUEST_LIST = 0x63
    REQUEST_ACQUIRE_SKILL_INFO = 0x6B
    REQUEST_ACQUIRE_SKILL = 0x6C
    REQUEST_RESTART_POINT = 0x6D
    REQUEST_TUTORIAL_LINK_HTML = 0x7B
    REQUEST_TUTORIAL_PASS_CMD_TO_SERVER = 0x7C
    REQUEST_TUTORIAL_QUESTION_MARK = 0x7D
    REQUEST_TUTORIAL_CLIENT_EVENT = 0x7E
    REQUEST_SKILL_COOL_TIME = 0x9D
    REQUEST_ITEM_LIST = 0x0F
    NET_PING = 0xA8
    DLG_ANSWER = 0xC5
    GAME_GUARD_REPLY = 0xCA
    UN_EQUIP_ITEM = 0x11
    REQUEST_DROP_ITEM = 0x12
    TRADE_REQUEST = 0x15
    ADD_TRADE_ITEM = 0x16
    TRADE_DONE = 0x17
    SOCIAL_ACTION = 0x1B
    REQUEST_JOIN_PARTY = 0x29
    REQUEST_ANSWER_JOIN_PARTY = 0x2A
    REQUEST_WITHDRAWAL_PARTY = 0x2B
    REQUEST_TARGET_CANCEL = 0x37
    ANSWER_TRADE_REQUEST = 0x44
    REQUEST_ENCHANT_ITEM = 0x58
    REQUEST_DESTROY_ITEM = 0x59
    REQUEST_QUEST_ABORT = 0x64
    REQUEST_CRYSTALLIZE_ITEM = 0x72
    MULTI_SELL_CHOOSE = 0xA7
    BYPASS_USER_CMD = 0xAA
    REQUEST_PRIVATE_STORE_MANAGE_SELL = 0x73
    SET_PRIVATE_STORE_LIST_SELL = 0x74
    REQUEST_PRIVATE_STORE_QUIT_SELL = 0x76
    SET_PRIVATE_STORE_MSG_SELL = 0x77
    REQUEST_PRIVATE_STORE_BUY = 0x79
    REQUEST_PRIVATE_STORE_MANAGE_BUY = 0x90
    SET_PRIVATE_STORE_LIST_BUY = 0x91
    REQUEST_PRIVATE_STORE_QUIT_BUY = 0x93
    SET_PRIVATE_STORE_MSG_BUY = 0x94
    REQUEST_PRIVATE_STORE_SELL = 0x96
    REQUEST_RECIPE_BOOK_OPEN = 0xAC
    REQUEST_RECIPE_BOOK_DESTROY = 0xAD
    REQUEST_RECIPE_ITEM_MAKE_SELF = 0xAF
    REQUEST_RECIPE_SHOP_MESSAGE_SET = 0xB1
    REQUEST_RECIPE_SHOP_LIST_SET = 0xB2
    REQUEST_RECIPE_SHOP_MANAGE_QUIT = 0xB3
    REQUEST_RECIPE_SHOP_MAKE_INFO = 0xB5
    REQUEST_RECIPE_SHOP_MAKE_ITEM = 0xB6
    REQUEST_EVALUATE = 0xB9
    REQUEST_JOIN_PLEDGE = 0x24
    REQUEST_ANSWER_JOIN_PLEDGE = 0x25
    REQUEST_WITHDRAWAL_PLEDGE = 0x26
    REQUEST_OUST_PLEDGE_MEMBER = 0x27
    REQUEST_JOIN_ALLY = 0x82
    REQUEST_ANSWER_JOIN_ALLY = 0x83
    REQUEST_CHANGE_PET_NAME = 0x89
    REQUEST_PET_USE_ITEM = 0x8A
    REQUEST_GIVE_ITEM_TO_PET = 0x8B
    REQUEST_GET_ITEM_FROM_PET = 0x8C
    REQUEST_PLEDGE_POWER = 0xC0
    REQUEST_PLEDGE_MEMBER_LIST = 0x3C
    REQUEST_PLEDGE_INFO = 0x66
    EX_PACKET = 0xD0


class GameClientExPacket(IntEnum):
    """Sub-opcodes (uint16) of :attr:`GameClientPacket.EX_PACKET`."""

    REQUEST_AUTO_SOUL_SHOT = 0x05
    REQUEST_PLEDGE_POWER_GRADE_LIST = 0x1A
    REQUEST_PLEDGE_MEMBER_POWER_INFO = 0x1B
    REQUEST_PLEDGE_SET_MEMBER_POWER_GRADE = 0x1C
    REQUEST_PLEDGE_MEMBER_INFO = 0x1D
    REQUEST_PLEDGE_WAR_LIST = 0x1E


class SystemMessageId(IntEnum):
    """SystemMessage (0x64) ids the bots react to."""

    YOU_DID_DAMAGE = 35  # "You hit for $s1 damage."
    DAMAGE_TAKEN = 36  # "$s1 hit you for $s2 damage."
    DAMAGE_TAKEN_2 = 37  # same message for another attacker kind
    CANNOT_RECOMMEND_YOURSELF = 829
    YOU_RECOMMENDED = 830  # "You have recommended $s1. You are authorized to make $s2 more recommendations."
    RECOMMENDED_BY = 831  # "You have been recommended by $s1."
    ALREADY_RECOMMENDED = 832
    NO_RECOMMENDATIONS_LEFT = 833
    TOO_YOUNG_TO_RECOMMEND = 898  # under level 10
    TAKES_NO_RECOMMENDATION = 1188  # the target has 255
    PET_DID_DAMAGE = 1015  # "Your pet hit for $s1 damage."


#: Game server opcode -> packet name, for logging.
PACKET_NAMES = {packet.value: packet.name for packet in GameServerPacket}

STATUS_ATTRIBUTE_NAMES = {
    0x01: "LEVEL", 0x02: "EXP", 0x03: "STR", 0x04: "DEX",
    0x05: "CON", 0x06: "INT", 0x07: "WIT", 0x08: "MEN",
    0x09: "CUR_HP", 0x0A: "MAX_HP", 0x0B: "CUR_MP", 0x0C: "MAX_MP",
    0x0D: "SP", 0x0E: "CUR_LOAD", 0x0F: "MAX_LOAD",
    0x11: "P_ATK", 0x12: "ATK_SPD", 0x13: "P_DEF", 0x14: "EVASION",
    0x15: "ACCURACY", 0x16: "CRITICAL", 0x17: "M_ATK", 0x18: "CAST_SPD",
    0x19: "M_DEF", 0x1A: "PVP_FLAG", 0x1B: "KARMA",
    0x21: "CUR_CP", 0x22: "MAX_CP",
}

PAPERDOLL_NAMES = [
    "UNDER", "REAR", "LEAR", "NECK", "RFINGER", "LFINGER",
    "HEAD", "RHAND", "LHAND", "GLOVES", "CHEST", "LEGS",
    "FEET", "CLOAK", "RHAND2", "HAIR", "FACE",
]


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def _read_utf16le_string(data: bytes, offset: int) -> tuple[str, int]:
    """Read a null-terminated UTF-16-LE string, return (string, new_offset)."""
    chars = bytearray()
    pos = offset
    while pos + 2 <= len(data):
        c0, c1 = data[pos], data[pos + 1]
        pos += 2
        if c0 == 0 and c1 == 0:
            break
        chars += struct.pack("<BB", c0, c1)
    return chars.decode('utf-16-le', errors='replace'), pos


# ---------------------------------------------------------------------------
# Packet builders (client -> server)
# ---------------------------------------------------------------------------

def pack(p: bytearray) -> bytes:
    return struct.pack("<H", len(p) + 2) + p


def build_auth_game_guard(sid: int) -> bytes:
    return bytes(bytearray([LoginClientPacket.AUTH_GAME_GUARD]) + struct.pack("<I", sid) + b'\x00' * 16)


def build_request_auth_login(login: str, pw: str, sid: int, rsa_mod: bytes) -> bytes:
    r = bytearray(128)
    r[0] = 0x80
    r[0x5E:0x5E + 14] = login.encode('utf-8').ljust(14, b'\x00')
    r[0x6C:0x6C + 16] = pw.encode('utf-8').ljust(16, b'\x00')
    struct.pack_into("<I", r, 124, sid)
    m = int.from_bytes(rsa_mod, 'big')
    encrypted = pow(int.from_bytes(r, 'big'), 65537, m).to_bytes(128, 'big')
    return bytes(bytearray([LoginClientPacket.REQUEST_AUTH_LOGIN]) + encrypted + b'\x00' * 8)


def build_request_server_list(l1: int, l2: int) -> bytes:
    return bytes(bytearray([LoginClientPacket.REQUEST_SERVER_LIST]) + struct.pack("<II", l1, l2))


def build_request_server_login(l1: int, l2: int, sid: int) -> bytes:
    return bytes(bytearray([LoginClientPacket.REQUEST_SERVER_LOGIN]) + struct.pack("<II", l1, l2) + bytes([sid]))


def build_proto_version(v: int = 746) -> bytes:
    return pack(bytearray([GameClientPacket.PROTOCOL_VERSION]) + struct.pack("<I", v))


def build_auth_login_gs(name: str, pk2: int, pk1: int, lk1: int, lk2: int) -> bytes:
    p = bytearray([GameClientPacket.AUTH_LOGIN]) + name.encode('utf-16-le') + b'\x00\x00'
    p += struct.pack("<IIII", pk2, pk1, lk1, lk2)
    return pack(p)


def build_character_select(slot: int) -> bytes:
    p = bytearray([GameClientPacket.CHARACTER_SELECT]) + struct.pack("<I", slot)
    p += struct.pack("<H", 0) + struct.pack("<III", 0, 0, 0)
    return pack(p)


def build_enter_world() -> bytes:
    p = bytearray([GameClientPacket.ENTER_WORLD]) + b'\x00' * 32 + struct.pack("<IIII", 0, 0, 0, 0)
    p += b'\x00' * 32 + struct.pack("<I", 0) + b'\x00' * 20
    return pack(p)


def build_request_item_list() -> bytes:
    """RequestItemList (0x0F): ask the server for a fresh ItemList (0x1B)."""
    return pack(bytearray([GameClientPacket.REQUEST_ITEM_LIST]))


def build_request_skill_cool_time() -> bytes:
    """RequestSkillCoolTime (0x9D): ask the server for a SkillCoolTime (0xC1) answer."""
    return pack(bytearray([GameClientPacket.REQUEST_SKILL_COOL_TIME]))


def build_net_ping(pid: int) -> bytes:
    return pack(bytearray([GameClientPacket.NET_PING]) + struct.pack("<I", pid))


def build_appearing() -> bytes:
    """Appearing (0x30): tells the server the client finished a teleport (TeleportToLocation)."""
    return pack(bytearray([GameClientPacket.APPEARING]))


def build_game_guard_reply() -> bytes:
    """GameGuardReply (0xCA): answer to the server's GameGuardQuery (0xF9)."""
    return pack(bytearray([GameClientPacket.GAME_GUARD_REPLY]) + struct.pack("<I", 0))


def build_move_to_location(tx: int, ty: int, tz: int,
                           ox: int, oy: int, oz: int, mode: int = 1) -> bytes:
    return pack(bytearray([GameClientPacket.MOVE_TO_LOCATION]) + struct.pack("<iiiiiii", tx, ty, tz, ox, oy, oz, mode))


def build_validate_position(x: int, y: int, z: int, heading: int = 0) -> bytes:
    """ValidatePosition (0x48): where the character is by the client's count; the last field is the boat it is on."""
    return pack(bytearray([GameClientPacket.VALIDATE_POSITION]) + struct.pack("<iiiii", x, y, z, heading, 0))


def build_say2(msg: str, chat_type: int = 0, target: str = "") -> bytes:
    p = bytearray([GameClientPacket.SAY2])
    p += msg.encode('utf-16-le') + b'\x00\x00'
    p += struct.pack("<I", chat_type)
    if chat_type == 2 and target:
        p += target.encode('utf-16-le') + b'\x00\x00'
    return pack(p)


def build_action(target_obj_id: int, x: int, y: int, z: int, shift_click: bool = False) -> bytes:
    """
    Packet 0x04: Action -- interact/pickup (simple click = 0, shift-click = 1).

    Format: c dddd c
    """
    p = bytearray([GameClientPacket.ACTION])
    p += struct.pack("<iiii", target_obj_id, x, y, z)
    p += struct.pack("<B", 1 if shift_click else 0)
    return pack(p)


def build_attack_request(target_obj_id: int, x: int, y: int, z: int, shift_click: bool = False) -> bytes:
    """
    Packet 0x0A: AttackRequest -- initiate auto-attack on a target.

    Format: c dddd c
    """
    p = bytearray([GameClientPacket.ATTACK_REQUEST])
    p += struct.pack("<iiii", target_obj_id, x, y, z)
    p += struct.pack("<B", 1 if shift_click else 0)
    return pack(p)


def build_request_action_use(action_id: int, ctrl_pressed: bool = False, shift_pressed: bool = False) -> bytes:
    """
    Packet 0x45: RequestActionUse -- an action of the action panel, e.g. a summon command (22 = attack,
    21 = follow, 23 = stop for a servitor; 16 / 15 / 17 for a pet) or a summon skill (43 = Hydro Screw ...).

    Format: c d d c
    """
    p = bytearray([GameClientPacket.REQUEST_ACTION_USE])
    p += struct.pack("<iiB", action_id, 1 if ctrl_pressed else 0, 1 if shift_pressed else 0)
    return pack(p)


def build_change_pet_name(name: str) -> bytes:
    """RequestChangePetName (0x89): name the own pet, once in its life; 1-8 letters and digits."""
    return pack(bytes([GameClientPacket.REQUEST_CHANGE_PET_NAME]) + name.encode("utf-16-le") + b"\x00\x00")


def build_pet_use_item(object_id: int) -> bytes:
    """RequestPetUseItem (0x8A): the pet uses, puts on or takes off an item of its own bag."""
    return pack(struct.pack("<Bi", GameClientPacket.REQUEST_PET_USE_ITEM, object_id))


def build_give_item_to_pet(object_id: int, count: int = 1) -> bytes:
    """RequestGiveItemToPet (0x8B). More than there is in the own bag counts as cheating on the server."""
    return pack(struct.pack("<Bii", GameClientPacket.REQUEST_GIVE_ITEM_TO_PET, object_id, count))


def build_get_item_from_pet(object_id: int, count: int = 1) -> bytes:
    """RequestGetItemFromPet (0x8C). More than there is in the pet's bag counts as cheating on the server."""
    return pack(struct.pack("<Biii", GameClientPacket.REQUEST_GET_ITEM_FROM_PET, object_id, count, 0))


def build_use_skill(skill_id: int, ctrl_pressed: bool = False, shift_pressed: bool = False) -> bytes:
    """
    Packet 0x2F: RequestMagicSkillUse -- use an active skill.

    Format: c ii B  (skillId int, ctrlPressed int, shiftPressed byte)
    """
    p = bytearray([GameClientPacket.REQUEST_MAGIC_SKILL_USE])
    p += struct.pack("<iiB", skill_id, 1 if ctrl_pressed else 0, 1 if shift_pressed else 0)
    return pack(p)


def build_use_item(object_id: int, ctrl_pressed: bool = False) -> bytes:
    """
    Packet 0x14: UseItem -- use an inventory item by its object ID.

    Format: c ii  (objectId int, ctrlPressed int)
    """
    p = bytearray([GameClientPacket.USE_ITEM])
    p += struct.pack("<ii", object_id, 1 if ctrl_pressed else 0)
    return pack(p)


def build_request_restart_point(requested_point_type: int = 0) -> bytes:
    """
    Packet 0x6D: RequestRestartPoint — return to town/clanhall/castle after death.

    Point types: 0 = town (default), 1 = clan hall, 2 = castle, 27 = jail.
    Format: c i
    """
    p = bytearray([GameClientPacket.REQUEST_RESTART_POINT])
    p += struct.pack("<i", requested_point_type)
    return pack(p)


def build_dlg_answer(message_id: int, answer: int, requester_id: int = 0) -> bytes:
    """
    Packet 0xC5: DlgAnswer — respond to a confirmation dialog.

    Used for accepting/rejecting resurrection, summons, etc.
    Format: c iii
    """
    p = bytearray([GameClientPacket.DLG_ANSWER])
    p += struct.pack("<iii", message_id, answer, requester_id)
    return pack(p)


def _utf16(text: str) -> bytes:
    return text.encode("utf-16-le") + b"\x00\x00"


def build_new_character() -> bytes:
    """NewCharacter (0x0E): open the character creation; the server answers with CharTemplates (0x17)."""
    return pack(bytearray([GameClientPacket.NEW_CHARACTER]))


def build_character_create(name: str, race: int, female: bool, class_id: int,
                           hair_style: int = 0, hair_color: int = 0, face: int = 0) -> bytes:
    """
    CharacterCreate (0x0B): a new character on the account. The server takes the base stats from the class
    template and ignores the six it reads here. Answer: CharCreateOk (0x19) + CharSelectInfo, or CharCreateFail.

    Format: c S d d d dddddd d d d
    """
    p = bytearray([GameClientPacket.CHARACTER_CREATE]) + _utf16(name)
    p += struct.pack("<iii", race, 1 if female else 0, class_id) + b"\x00" * 24
    p += struct.pack("<iii", hair_style, hair_color, face)
    return pack(p)


def build_bypass_to_server(command: str) -> bytes:
    """RequestBypassToServer (0x21): an ``<a action="bypass -h ...">`` link of a dialog (without ``bypass -h``)."""
    return pack(bytearray([GameClientPacket.REQUEST_BYPASS_TO_SERVER]) + _utf16(command))


def build_bypass_build_cmd(command: str) -> bytes:
    """SendBypassBuildCmd (0x5B): a ``//command`` of the chat line, run as ``admin_<command>`` (needs GM access)."""
    return pack(bytearray([GameClientPacket.SEND_BYPASS_BUILD_CMD]) + _utf16(command))


def build_link_html(link: str) -> bytes:
    """RequestLinkHtml (0x20): an ``<a action="link ...">`` link of a dialog (an .htm file under data/html)."""
    return pack(bytearray([GameClientPacket.REQUEST_LINK_HTML]) + _utf16(link))


def build_request_buy_item(list_id: int, items: list[tuple[int, int]]) -> bytes:
    """
    RequestBuyItem (0x1F): buy (item id, count) pairs from the targeted merchant's list ``list_id``.

    Format: c d d (d d)*
    """
    p = bytearray([GameClientPacket.REQUEST_BUY_ITEM]) + struct.pack("<ii", list_id, len(items))
    for item_id, count in items:
        p += struct.pack("<ii", item_id, count)
    return pack(p)


def build_request_sell_item(items: list[tuple[int, int, int]]) -> bytes:
    """
    RequestSellItem (0x1E): sell (object id, item id, count) to the targeted merchant (list id 0 = a sale).

    Format: c d d (d d d)*
    """
    p = bytearray([GameClientPacket.REQUEST_SELL_ITEM]) + struct.pack("<ii", 0, len(items))
    for object_id, item_id, count in items:
        p += struct.pack("<iii", object_id, item_id, count)
    return pack(p)


def build_request_acquire_skill_info(skill_id: int, level: int, skill_type: int = 0) -> bytes:
    """RequestAcquireSkillInfo (0x6B): the cost of a skill of the trainer's list (type 0 = class skill)."""
    return pack(bytearray([GameClientPacket.REQUEST_ACQUIRE_SKILL_INFO]) + struct.pack("<iii", skill_id, level, skill_type))


def build_request_acquire_skill(skill_id: int, level: int, skill_type: int = 0) -> bytes:
    """RequestAcquireSkill (0x6C): learn a skill of the trainer's AcquireSkillList (type 0 = class skill)."""
    return pack(bytearray([GameClientPacket.REQUEST_ACQUIRE_SKILL]) + struct.pack("<iii", skill_id, level, skill_type))


def build_warehouse_deposit(items: list[tuple[int, int]]) -> bytes:
    """SendWareHouseDepositList (0x31): deposit (object id, count) pairs into the open warehouse."""
    p = bytearray([GameClientPacket.SEND_WARE_HOUSE_DEPOSIT_LIST]) + struct.pack("<i", len(items))
    for object_id, count in items:
        p += struct.pack("<ii", object_id, count)
    return pack(p)


def build_warehouse_withdraw(items: list[tuple[int, int]]) -> bytes:
    """SendWareHouseWithDrawList (0x32): take (object id, count) pairs out of the open warehouse."""
    p = bytearray([GameClientPacket.SEND_WARE_HOUSE_WITH_DRAW_LIST]) + struct.pack("<i", len(items))
    for object_id, count in items:
        p += struct.pack("<ii", object_id, count)
    return pack(p)


def build_request_quest_list() -> bytes:
    """RequestQuestList (0x63): the server answers with QuestList (0x80)."""
    return pack(bytearray([GameClientPacket.REQUEST_QUEST_LIST]))


def build_tutorial_link_html(bypass: str) -> bytes:
    """RequestTutorialLinkHtml (0x7B): a ``link`` of a tutorial window."""
    return pack(bytearray([GameClientPacket.REQUEST_TUTORIAL_LINK_HTML]) + _utf16(bypass))


def build_tutorial_pass_cmd(bypass: str) -> bytes:
    """RequestTutorialPassCmdToServer (0x7C): a ``bypass`` of a tutorial window (e.g. ``close``)."""
    return pack(bytearray([GameClientPacket.REQUEST_TUTORIAL_PASS_CMD_TO_SERVER]) + _utf16(bypass))


def build_tutorial_question_mark(number: int) -> bytes:
    """RequestTutorialQuestionMark (0x7D): a click on the tutorial question mark ``number``."""
    return pack(bytearray([GameClientPacket.REQUEST_TUTORIAL_QUESTION_MARK]) + struct.pack("<i", number))


def build_tutorial_client_event(event_id: int) -> bytes:
    """RequestTutorialClientEvent (0x7E): a client event the tutorial asked for (TutorialEnableClientEvent)."""
    return pack(bytearray([GameClientPacket.REQUEST_TUTORIAL_CLIENT_EVENT]) + struct.pack("<i", event_id))


def build_quest_abort(quest_id: int) -> bytes:
    """RequestQuestAbort (0x64): give up a started quest."""
    return pack(bytearray([GameClientPacket.REQUEST_QUEST_ABORT]) + struct.pack("<i", quest_id))


def build_user_command(command: int) -> bytes:
    """BypassUserCmd (0xAA): a chat command of the client by its number, e.g. 52 /unstuck."""
    return pack(bytearray([GameClientPacket.BYPASS_USER_CMD]) + struct.pack("<i", command))


def build_unequip_item(slot: int) -> bytes:
    """
    RequestUnEquipItem (0x11): take off what is worn on a paperdoll slot (the server's numbers: 1, 2 ears, 3 neck,
    4, 5 fingers, 6 head, 7 right hand, 8 left hand, 9 gloves, 10 chest, 11 legs, 12 feet).
    """
    return pack(bytearray([GameClientPacket.UN_EQUIP_ITEM]) + struct.pack("<i", slot))


def build_destroy_item(object_id: int, count: int) -> bytes:
    """RequestDestroyItem (0x59): the trash bin of the inventory."""
    return pack(bytearray([GameClientPacket.REQUEST_DESTROY_ITEM]) + struct.pack("<ii", object_id, count))


def build_drop_item(object_id: int, count: int, x: int, y: int, z: int) -> bytes:
    """RequestDropItem (0x12): drop an item on the ground next to the character."""
    return pack(bytearray([GameClientPacket.REQUEST_DROP_ITEM]) + struct.pack("<iiiii", object_id, count, x, y, z))


def build_crystallize_item(object_id: int, count: int = 1) -> bytes:
    """RequestCrystallizeItem (0x72): break an item into crystals (needs the Crystallize skill)."""
    return pack(bytearray([GameClientPacket.REQUEST_CRYSTALLIZE_ITEM]) + struct.pack("<ii", object_id, count))


def build_enchant_item(object_id: int) -> bytes:
    """RequestEnchantItem (0x58): the piece for the scroll used before (ChooseInventoryItem asks for it); -1 cancels."""
    return pack(bytearray([GameClientPacket.REQUEST_ENCHANT_ITEM]) + struct.pack("<i", object_id))


def build_recipe_book_open(dwarven: bool = True) -> bytes:
    """RequestRecipeBookOpen (0xAC): show the dwarven or the common recipe book."""
    return pack(bytearray([GameClientPacket.REQUEST_RECIPE_BOOK_OPEN]) + struct.pack("<i", 0 if dwarven else 1))


def build_recipe_book_destroy(recipe_id: int) -> bytes:
    """RequestRecipeBookDestroy (0xAD): forget the recipe of that number; the server answers with the book."""
    return pack(bytearray([GameClientPacket.REQUEST_RECIPE_BOOK_DESTROY]) + struct.pack("<i", recipe_id))


def build_recipe_make_self(recipe_id: int) -> bytes:
    """
    RequestRecipeItemMakeSelf (0xAF): make the thing once. ``recipe_id`` is the recipe's number (not its item) and
    must be one of the character's own book: the server punishes any other as a hack.
    """
    return pack(bytearray([GameClientPacket.REQUEST_RECIPE_ITEM_MAKE_SELF]) + struct.pack("<i", recipe_id))


def parse_recipe_book(body: bytes) -> dict:
    """RecipeBookItemList (0xD6): ``dwarven``, ``max_mp`` and the numbers of the ``recipes`` in the book."""
    common, max_mp, count = struct.unpack_from("<iii", body, 1)
    return {"dwarven": common == 0, "max_mp": max_mp,
            "recipes": [struct.unpack_from("<ii", body, 13 + 8 * i)[0] for i in range(count)]}


def build_recipe_shop_msg(text: str) -> bytes:
    """RequestRecipeShopMessageSet (0xB1): the title over the craft store, cut to ``STORE_MSG_MAX`` letters."""
    return pack(bytearray([GameClientPacket.REQUEST_RECIPE_SHOP_MESSAGE_SET]) + _utf16(text[:STORE_MSG_MAX]))


def build_recipe_shop_list(offers: list[tuple[int, int]]) -> bytes:
    """
    RequestRecipeShopListSet (0xB2): open a craft store with (recipe number, fee for one run). Every recipe must be in the
    character's own books: the server punishes any other as a hack.
    """
    p = bytearray([GameClientPacket.REQUEST_RECIPE_SHOP_LIST_SET]) + struct.pack("<i", len(offers))
    for recipe_id, fee in offers:
        p += struct.pack("<ii", recipe_id, fee)
    return pack(p)


def build_recipe_shop_quit() -> bytes:
    """RequestRecipeShopManageQuit (0xB3): close the craft store and stand up."""
    return pack(bytearray([GameClientPacket.REQUEST_RECIPE_SHOP_MANAGE_QUIT]))


def build_recipe_shop_make_info(store_id: int, recipe_id: int) -> bytes:
    """RequestRecipeShopMakeInfo (0xB5): the goods a recipe on the list of another's craft store takes."""
    return pack(bytearray([GameClientPacket.REQUEST_RECIPE_SHOP_MAKE_INFO]) + struct.pack("<ii", store_id, recipe_id))


def build_recipe_shop_make_item(store_id: int, recipe_id: int) -> bytes:
    """RequestRecipeShopMakeItem (0xB6): one run there, for the fee on the list, out of the goods in the own bag."""
    return pack(bytearray([GameClientPacket.REQUEST_RECIPE_SHOP_MAKE_ITEM]) + struct.pack("<iii", store_id, recipe_id, 0))


def parse_recipe_shop_sell_list(body: bytes) -> dict:
    """
    RecipeShopSellList (0xD9): the craft store of ``store_id``: its owner's ``mp`` and per item the number of the recipe
    (``recipe_id``) and the fee for one run (``price``).
    """
    store_id, mp, max_mp, adena, count = struct.unpack_from("<iiiii", body, 1)
    rows = (struct.unpack_from("<iii", body, 21 + 12 * i) for i in range(min(count, (len(body) - 21) // 12)))
    return {"store_id": store_id, "mp": mp, "max_mp": max_mp, "adena": adena,
            "items": [{"recipe_id": recipe_id, "price": fee} for recipe_id, _, fee in rows]}


def build_multisell_choose(list_id: int, entry_id: int, amount: int = 1) -> bytes:
    """MultiSellChoose (0xA7): exchange entry ``entry_id`` of the open MultiSellList."""
    return pack(bytearray([GameClientPacket.MULTI_SELL_CHOOSE]) + struct.pack("<iii", list_id, entry_id, amount))


def build_social_action(action_id: int) -> bytes:
    """RequestSocialAction (0x1B): a gesture (2 greeting, 3 victory, 4 advance, 5 no, 6 yes, 7 bow, ...)."""
    return pack(bytearray([GameClientPacket.SOCIAL_ACTION]) + struct.pack("<i", action_id))


def build_evaluate(object_id: int) -> bytes:
    """RequestEvaluate (0xB9): a recommendation. The server reads the id and gives it to the *target* of the character."""
    return pack(bytearray([GameClientPacket.REQUEST_EVALUATE]) + struct.pack("<i", object_id))


def build_target_cancel(cast_too: bool = False) -> bytes:
    """RequestTargetCancel (0x37): Escape; 0 stops a running cast first, 1 drops the target."""
    return pack(bytearray([GameClientPacket.REQUEST_TARGET_CANCEL]) + struct.pack("<h", 0 if cast_too else 1))


def build_request_join_party(name: str, distribution: int = 0) -> bytes:
    """
    RequestJoinParty (0x29): invite the player ``name``. ``distribution``: 0 finders keepers, 1 random, 2 random with
    spoil, 3 by turn, 4 by turn with spoil.
    """
    return pack(bytearray([GameClientPacket.REQUEST_JOIN_PARTY]) + _utf16(name) + struct.pack("<i", distribution))


def build_answer_join_party(accept: bool) -> bytes:
    """RequestAnswerJoinParty (0x2A): the answer to AskJoinParty."""
    return pack(bytearray([GameClientPacket.REQUEST_ANSWER_JOIN_PARTY]) + struct.pack("<i", int(accept)))


def build_withdraw_party() -> bytes:
    """RequestWithdrawalParty (0x2B): leave the party."""
    return pack(bytearray([GameClientPacket.REQUEST_WITHDRAWAL_PARTY]))

# ---------------------------------------------------------------------------
# Clan (pledge) requests
# ---------------------------------------------------------------------------

#: the units of a clan (``pledge_type``): the main clan, the academy, two royal guards, four orders of knights
PLEDGE_MAIN, PLEDGE_ACADEMY = 0, -1
PLEDGE_ROYAL_GUARDS, PLEDGE_KNIGHTS = (100, 200), (1001, 1002, 2001, 2002)


def _ex(sub: int, payload: bytes = b"") -> bytes:
    return pack(bytearray([GameClientPacket.EX_PACKET]) + struct.pack("<H", sub) + payload)


def build_request_join_pledge(object_id: int, pledge_type: int = PLEDGE_MAIN) -> bytes:
    """RequestJoinPledge (0x24): invite the player ``object_id`` (in the world) into a unit of the clan."""
    return pack(bytearray([GameClientPacket.REQUEST_JOIN_PLEDGE]) + struct.pack("<ii", object_id, pledge_type))


def build_answer_join_pledge(accept: bool) -> bytes:
    """RequestAnswerJoinPledge (0x25): the answer to AskJoinPledge."""
    return pack(bytearray([GameClientPacket.REQUEST_ANSWER_JOIN_PLEDGE]) + struct.pack("<i", int(accept)))


def build_pledge_power(grade: int, privileges: int) -> bytes:
    """RequestPledgePower (0xC0), action 2: the leader sets what the members of a rank (1-9) may do."""
    return pack(bytearray([GameClientPacket.REQUEST_PLEDGE_POWER]) + struct.pack("<iii", grade, 2, privileges))


def build_request_join_ally(object_id: int) -> bytes:
    """RequestJoinAlly (0x82): the alliance's leader invites the clan of the targeted clan leader."""
    return pack(bytearray([GameClientPacket.REQUEST_JOIN_ALLY]) + struct.pack("<i", object_id))


def build_answer_join_ally(accept: bool) -> bytes:
    """RequestAnswerJoinAlly (0x83): the answer to AskJoinAlly."""
    return pack(bytearray([GameClientPacket.REQUEST_ANSWER_JOIN_ALLY]) + struct.pack("<i", int(accept)))


def build_withdraw_pledge() -> bytes:
    """RequestWithdrawalPledge (0x26): leave the clan (not for its leader, not in combat)."""
    return pack(bytearray([GameClientPacket.REQUEST_WITHDRAWAL_PLEDGE]))


def build_oust_pledge_member(name: str) -> bytes:
    """RequestOustPledgeMember (0x27): expel the member ``name`` (needs the privilege)."""
    return pack(bytearray([GameClientPacket.REQUEST_OUST_PLEDGE_MEMBER]) + _utf16(name))


def build_request_pledge_member_list() -> bytes:
    """RequestPledgeMemberList (0x3C): ask for PledgeShowMemberListAll of the character's clan."""
    return pack(bytearray([GameClientPacket.REQUEST_PLEDGE_MEMBER_LIST]))


def build_request_pledge_info(clan_id: int) -> bytes:
    """RequestPledgeInfo (0x66): ask for the name of a clan seen on a player (PledgeInfo)."""
    return pack(bytearray([GameClientPacket.REQUEST_PLEDGE_INFO]) + struct.pack("<i", clan_id))


def build_request_pledge_power_grade_list() -> bytes:
    """RequestPledgePowerGradeList (ex 0x1A): the ranks of the clan and how many members hold each."""
    return _ex(GameClientExPacket.REQUEST_PLEDGE_POWER_GRADE_LIST)


def build_request_pledge_member_power_info(name: str) -> bytes:
    """RequestPledgeMemberPowerInfo (ex 0x1B): the rank and the privileges of a member."""
    return _ex(GameClientExPacket.REQUEST_PLEDGE_MEMBER_POWER_INFO, struct.pack("<i", 0) + _utf16(name))


def build_pledge_set_member_power_grade(name: str, grade: int) -> bytes:
    """RequestPledgeSetMemberPowerGrade (ex 0x1C): give the member ``name`` the rank ``grade`` (1 highest .. 9)."""
    return _ex(GameClientExPacket.REQUEST_PLEDGE_SET_MEMBER_POWER_GRADE, _utf16(name) + struct.pack("<i", grade))


def build_request_pledge_member_info(name: str) -> bytes:
    """RequestPledgeMemberInfo (ex 0x1D): the title, rank and unit of a member."""
    return _ex(GameClientExPacket.REQUEST_PLEDGE_MEMBER_INFO, struct.pack("<i", 0) + _utf16(name))


def build_request_pledge_war_list(attackers: bool = False) -> bytes:
    """RequestPledgeWarList (ex 0x1E): the clans the clan declared war on, or the ones that declared it on the clan."""
    return _ex(GameClientExPacket.REQUEST_PLEDGE_WAR_LIST, struct.pack("<ii", 0, int(attackers)))


def build_trade_request(object_id: int) -> bytes:
    """TradeRequest (0x15): ask a player standing near for a trade."""
    return pack(bytearray([GameClientPacket.TRADE_REQUEST]) + struct.pack("<i", object_id))


def build_answer_trade_request(accept: bool) -> bytes:
    """AnswerTradeRequest (0x44): the answer to SendTradeRequest."""
    return pack(bytearray([GameClientPacket.ANSWER_TRADE_REQUEST]) + struct.pack("<i", int(accept)))


def build_add_trade_item(object_id: int, count: int, trade_id: int = 1) -> bytes:
    """AddTradeItem (0x16): put an item into the open trade window."""
    return pack(bytearray([GameClientPacket.ADD_TRADE_ITEM]) + struct.pack("<iii", trade_id, object_id, count))


def build_trade_done(confirm: bool) -> bytes:
    """TradeDone (0x17): the OK (or Cancel) button of the trade window."""
    return pack(bytearray([GameClientPacket.TRADE_DONE]) + struct.pack("<i", int(confirm)))


def build_auto_soulshot(item_id: int, enable: bool = True) -> bytes:
    """
    ExPacket (client->server) 0xD0 0x05: RequestAutoSoulShot -- enable/disable auto soulshot use.

    Format: D0 (H)05 dd
    """
    p = bytearray([GameClientPacket.EX_PACKET])
    p += struct.pack("<H", GameClientExPacket.REQUEST_AUTO_SOUL_SHOT)
    p += struct.pack("<ii", item_id, 1 if enable else 0)
    return pack(p)


# -- private stores ------------------------------------------------------------
#
# A sell store lists the seller's own items by object id; a buy store lists item ids, and a player selling into it
# names his own object ids. The server checks every price against its list: a request with another price is ignored.

#: PrivateStoreType ids (CharInfo / UserInfo)
STORE_NONE, STORE_SELL, STORE_SELL_MANAGE, STORE_BUY, STORE_BUY_MANAGE, STORE_MANUFACTURE, STORE_PACKAGE_SELL = \
    0, 1, 2, 3, 4, 5, 8
#: the server refuses a longer store message (SetPrivateStoreMsgSell / Buy: MAX_MSG_LENGTH, more is "illegal")
STORE_MSG_MAX = 29


def build_private_store_manage(sell: bool) -> bytes:
    """RequestPrivateStoreManageSell (0x73) / ...Buy (0x90): the store window; the server answers PrivateStoreManageList."""
    op = GameClientPacket.REQUEST_PRIVATE_STORE_MANAGE_SELL if sell else GameClientPacket.REQUEST_PRIVATE_STORE_MANAGE_BUY
    return pack(bytearray([op]))


def build_logout() -> bytes:
    """Logout (0x09): leave the game; a character sitting in a store stays as an offline store (OfflineTradeEnable)."""
    return pack(bytearray([GameClientPacket.LOGOUT]))


def build_private_store_quit(sell: bool) -> bytes:
    """RequestPrivateStoreQuitSell (0x76) / ...Buy (0x93): close the store and stand up."""
    op = GameClientPacket.REQUEST_PRIVATE_STORE_QUIT_SELL if sell else GameClientPacket.REQUEST_PRIVATE_STORE_QUIT_BUY
    return pack(bytearray([op]))


def build_private_store_msg(sell: bool, text: str) -> bytes:
    """SetPrivateStoreMsgSell (0x77) / ...Buy (0x94): the title over the store, cut to ``STORE_MSG_MAX`` letters."""
    op = GameClientPacket.SET_PRIVATE_STORE_MSG_SELL if sell else GameClientPacket.SET_PRIVATE_STORE_MSG_BUY
    return pack(bytearray([op]) + _utf16(text[:STORE_MSG_MAX]))


def build_private_store_list_sell(items: list[tuple[int, int, int]], package: bool = False) -> bytes:
    """
    SetPrivateStoreListSell (0x74): open a sell store with (object id, count, price per piece) of the inventory.

    Format: c d d (d d d)*
    """
    p = bytearray([GameClientPacket.SET_PRIVATE_STORE_LIST_SELL]) + struct.pack("<ii", int(package), len(items))
    for object_id, count, price in items:
        p += struct.pack("<iii", object_id, count, price)
    return pack(p)


def build_private_store_list_buy(items: list[tuple[int, int, int]]) -> bytes:
    """
    SetPrivateStoreListBuy (0x91): open a buy store for (item id, count, price per piece).

    Format: c d (d h h d d)*
    """
    p = bytearray([GameClientPacket.SET_PRIVATE_STORE_LIST_BUY]) + struct.pack("<i", len(items))
    for item_id, count, price in items:
        p += struct.pack("<iHHii", item_id, 0, 0, count, price)
    return pack(p)


def build_private_store_buy(store_id: int, items: list[tuple[int, int, int]]) -> bytes:
    """
    RequestPrivateStoreBuy (0x79): buy (object id of the seller's item, count, price) from the sell store of
    ``store_id``.

    Format: c d d (d d d)*
    """
    p = bytearray([GameClientPacket.REQUEST_PRIVATE_STORE_BUY]) + struct.pack("<ii", store_id, len(items))
    for object_id, count, price in items:
        p += struct.pack("<iii", object_id, count, price)
    return pack(p)


def build_private_store_sell(store_id: int, items: list[tuple[int, int, int, int]]) -> bytes:
    """
    RequestPrivateStoreSell (0x96): sell (own object id, item id, count, price) into the buy store of ``store_id``.

    Format: c d d (d d h h d d)*
    """
    p = bytearray([GameClientPacket.REQUEST_PRIVATE_STORE_SELL]) + struct.pack("<ii", store_id, len(items))
    for object_id, item_id, count, price in items:
        p += struct.pack("<iiHHii", object_id, item_id, 0, 0, count, price)
    return pack(p)


# ---------------------------------------------------------------------------
# Packet parsers (server -> client)
# ---------------------------------------------------------------------------

def parse_user_info(body: bytes) -> dict:
    """Parse UserInfo (0x04) packet -- comprehensive character info."""
    if len(body) < 13:
        return {}
    info = {}
    pos = 1  # skip packet ID

    info['x'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['y'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['z'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['vehicle_id'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['object_id'] = struct.unpack_from("<i", body, pos)[0]; pos += 4

    info['name'], pos = _read_utf16le_string(body, pos)

    info['race'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['sex'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['base_class'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['level'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['exp'] = struct.unpack_from("<q", body, pos)[0]; pos += 8
    info['STR'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['DEX'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['CON'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['INT'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['WIT'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['MEN'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['max_hp'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['cur_hp'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['max_mp'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['cur_mp'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['sp'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['cur_load'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['max_load'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['weapon_slot_flag'] = struct.unpack_from("<i", body, pos)[0]; pos += 4

    # Paperdoll object IDs
    info['paperdoll'] = {}
    for slot_name in PAPERDOLL_NAMES:
        info['paperdoll'][slot_name] = struct.unpack_from("<i", body, pos)[0]; pos += 4

    # Paperdoll item display IDs
    info['paperdoll_display'] = {}
    for slot_name in PAPERDOLL_NAMES:
        info['paperdoll_display'][slot_name] = struct.unpack_from("<i", body, pos)[0]; pos += 4

    # c6 new h's block 1: 14 shorts
    pos += 14 * 2
    info['augment1'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    # c6 new h's block 2: 12 shorts
    pos += 12 * 2
    info['augment2'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    # c6 new h's block 3: 4 shorts
    pos += 4 * 2

    info['p_atk'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['p_atk_spd'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['p_def'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['evasion'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['accuracy'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['critical'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['m_atk'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['m_atk_spd'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    pos += 4  # duplicate pAtkSpd
    info['m_def'] = struct.unpack_from("<i", body, pos)[0]; pos += 4

    info['pvp_flag'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['karma'] = struct.unpack_from("<i", body, pos)[0]; pos += 4

    info['run_spd'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['walk_spd'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['swim_run_spd'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['swim_walk_spd'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['fly_run_spd'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['fly_walk_spd'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    pos += 4  # duplicate flyRunSpd
    pos += 4  # duplicate flyWalkSpd

    info['move_multiplier'] = struct.unpack_from("<d", body, pos)[0]; pos += 8
    info['atk_spd_multiplier'] = struct.unpack_from("<d", body, pos)[0]; pos += 8

    info['collision_radius'] = struct.unpack_from("<d", body, pos)[0]; pos += 8
    info['collision_height'] = struct.unpack_from("<d", body, pos)[0]; pos += 8

    info['hair_style'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['hair_color'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['face'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['is_gm'] = struct.unpack_from("<i", body, pos)[0]; pos += 4

    info['title'], pos = _read_utf16le_string(body, pos)

    info['clan_id'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['clan_crest_id'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['ally_id'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['ally_crest_id'] = struct.unpack_from("<i", body, pos)[0]; pos += 4

    info['relation'] = struct.unpack_from("<i", body, pos)[0]; pos += 4

    info['mount_type'] = body[pos]; pos += 1
    info['private_store_type'] = body[pos]; pos += 1
    info['has_dwarven_craft'] = body[pos]; pos += 1

    info['pk_kills'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['pvp_kills'] = struct.unpack_from("<i", body, pos)[0]; pos += 4

    cubic_count = struct.unpack_from("<H", body, pos)[0]; pos += 2
    info['cubics'] = []
    for _ in range(cubic_count):
        info['cubics'].append(struct.unpack_from("<H", body, pos)[0]); pos += 2

    info['in_party_match_room'] = body[pos]; pos += 1
    info['abnormal_visual_effects'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['in_water'] = body[pos]; pos += 1
    info['clan_privileges'] = struct.unpack_from("<i", body, pos)[0]; pos += 4

    info['recom_left'] = struct.unpack_from("<H", body, pos)[0]; pos += 2
    info['recom_have'] = struct.unpack_from("<H", body, pos)[0]; pos += 2

    info['mount_npc_id'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['inventory_limit'] = struct.unpack_from("<H", body, pos)[0]; pos += 2
    info['class_id'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    pos += 4  # special effects

    info['max_cp'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['cur_cp'] = struct.unpack_from("<i", body, pos)[0]; pos += 4

    info['enchant_effect'] = body[pos]; pos += 1
    info['team'] = body[pos]; pos += 1
    info['clan_crest_large_id'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['is_noble'] = body[pos]; pos += 1
    info['is_hero'] = body[pos]; pos += 1

    info['is_fishing'] = body[pos]; pos += 1
    info['fish_x'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['fish_y'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['fish_z'] = struct.unpack_from("<i", body, pos)[0]; pos += 4

    info['name_color'] = struct.unpack_from("<i", body, pos)[0]; pos += 4

    info['is_running'] = body[pos]; pos += 1
    info['pledge_class'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['pledge_type'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['title_color'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    info['cursed_weapon_level'] = struct.unpack_from("<i", body, pos)[0]; pos += 4

    return info


def _parse_item(body: bytes, pos: int) -> tuple[dict, int]:
    """One item of ItemList / InventoryUpdate (32 bytes) at ``pos``; returns it and the position after it."""
    item = {}
    item['type1'] = struct.unpack_from("<H", body, pos)[0]; pos += 2
    item['object_id'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    item['item_id'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    item['count'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    item['type2'] = struct.unpack_from("<H", body, pos)[0]; pos += 2
    item['custom_type1'] = struct.unpack_from("<H", body, pos)[0]; pos += 2
    item['equipped'] = struct.unpack_from("<H", body, pos)[0]; pos += 2
    item['body_part'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    item['enchant'] = struct.unpack_from("<H", body, pos)[0]; pos += 2
    item['custom_type2'] = struct.unpack_from("<H", body, pos)[0]; pos += 2
    item['augmentation_bonus'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    item['mana'] = struct.unpack_from("<i", body, pos)[0]; pos += 4
    return item, pos


def parse_item_list(body: bytes) -> dict:
    """Parse ItemList (0x1B) -- inventory contents."""
    if len(body) < 5:
        return {"show_window": False, "items": []}
    pos = 1
    show_window = struct.unpack_from("<H", body, pos)[0]; pos += 2
    item_count = struct.unpack_from("<H", body, pos)[0]; pos += 2
    items = []
    for _ in range(item_count):
        if pos + 32 > len(body):
            break
        item, pos = _parse_item(body, pos)
        items.append(item)
    return {"show_window": show_window != 0, "items": items}


def parse_inventory_update(body: bytes) -> list[dict]:
    """Parse InventoryUpdate (0x27): the changed items, each with ``change`` 1 = added, 2 = modified, 3 = removed."""
    if len(body) < 3:
        return []
    pos = 1
    count = struct.unpack_from("<H", body, pos)[0]; pos += 2
    items = []
    for _ in range(count):
        if pos + 34 > len(body):
            break
        change = struct.unpack_from("<H", body, pos)[0]; pos += 2
        item, pos = _parse_item(body, pos)
        item['change'] = change
        items.append(item)
    return items


def parse_change_wait_type(body: bytes) -> dict:
    """Parse ChangeWaitType (0x2F): ``wait_type`` 0 = sitting, 1 = standing, 2 / 3 = fake death start / stop."""
    if len(body) < 9:
        return {}
    object_id, wait_type = struct.unpack_from("<ii", body, 1)
    return {"object_id": object_id, "wait_type": wait_type}


def parse_skill_list(body: bytes) -> dict:
    """Parse SkillList (0x58)."""
    if len(body) < 5:
        return {"skills": []}
    pos = 1
    count = struct.unpack_from("<i", body, pos)[0]; pos += 4
    skills = []
    for _ in range(count):
        if pos + 13 > len(body):
            break
        passive = struct.unpack_from("<i", body, pos)[0]; pos += 4
        level = struct.unpack_from("<i", body, pos)[0]; pos += 4
        sid = struct.unpack_from("<i", body, pos)[0]; pos += 4
        disabled = body[pos]; pos += 1
        skills.append({
            "id": sid,
            "level": level,
            "passive": passive != 0,
            "disabled": disabled != 0,
        })
    return {"skills": skills}


def parse_status_update(body: bytes) -> dict:
    """Parse StatusUpdate (0x0E)."""
    if len(body) < 9:
        return {}
    pos = 1
    object_id = struct.unpack_from("<i", body, pos)[0]; pos += 4
    count = struct.unpack_from("<i", body, pos)[0]; pos += 4
    attrs = {}
    for _ in range(count):
        if pos + 8 > len(body):
            break
        attr_id = struct.unpack_from("<i", body, pos)[0]; pos += 4
        value = struct.unpack_from("<i", body, pos)[0]; pos += 4
        attrs[attr_id] = value
    return {"object_id": object_id, "attributes": attrs}


def parse_skill_cool_time(body: bytes) -> dict:
    """
    Parse SkillCoolTime (0xC1).

    Times are whole seconds as sent by the server, i.e. already scaled by its speed settings;
    only skills that are still cooling down are listed.
    """
    if len(body) < 5:
        return {"cooldowns": []}
    pos = 1
    count = struct.unpack_from("<i", body, pos)[0]; pos += 4
    cooldowns = []
    for _ in range(count):
        if pos + 16 > len(body):
            break
        skill_id, level, reuse, remaining = struct.unpack_from("<iiii", body, pos); pos += 16
        cooldowns.append({"skill_id": skill_id, "level": level, "reuse": reuse, "remaining": remaining})
    return {"cooldowns": cooldowns}


def parse_etc_status_update(body: bytes) -> dict:
    """Parse EtcStatusUpdate (0xF3)."""
    if len(body) < 29:
        return {}
    pos = 1
    return {
        "charges": struct.unpack_from("<i", body, pos)[0],
        "weight_penalty": struct.unpack_from("<i", body, pos + 4)[0],
        "message_refusal": struct.unpack_from("<i", body, pos + 8)[0],
        "danger_area": struct.unpack_from("<i", body, pos + 12)[0],
        "weapon_armor_penalty": struct.unpack_from("<i", body, pos + 16)[0],
        "charm_of_courage": struct.unpack_from("<i", body, pos + 20)[0],
        "death_penalty_buff_level": struct.unpack_from("<i", body, pos + 24)[0],
    }


def parse_creature_say(body: bytes) -> tuple[str, str]:
    """Parse CreatureSay (0x4A), return (speaker_name, message)."""
    # Format: opcode(1) + objectId(4) + chatType(4) + name(UTF16LE\0) + msg(UTF16LE\0)
    name, pos = _read_utf16le_string(body, 9)
    msg, _ = _read_utf16le_string(body, pos)
    return name, msg


#: CreatureSay / Say2 chat types (``ChatType`` on the server)
CHAT_ALL, CHAT_SHOUT, CHAT_WHISPER, CHAT_PARTY, CHAT_CLAN, CHAT_TRADE, CHAT_ALLIANCE, CHAT_HERO = 0, 1, 2, 3, 4, 8, 9, 17


def parse_chat(body: bytes) -> dict:
    """CreatureSay (0x4A) in full: ``object_id`` of the speaker (0: the server), ``chat_type``, ``name``, ``text``."""
    if len(body) < 11:
        return {}
    object_id, chat_type = struct.unpack_from("<ii", body, 1)
    name, pos = _read_utf16le_string(body, 9)
    text, _ = _read_utf16le_string(body, pos) if pos + 2 <= len(body) else ("", pos)
    return {"object_id": object_id, "chat_type": chat_type, "name": name, "text": text}


def parse_target_selected(body: bytes) -> dict:
    """TargetSelected (0x29): another player chose a target (``object_id`` -> ``target_id``)."""
    if len(body) < 9:
        return {}
    object_id, target_id = struct.unpack_from("<ii", body, 1)
    return {"object_id": object_id, "target_id": target_id}


def parse_char_info_head(body: bytes) -> dict:
    """The start of CharInfo (0x03): where another player is, its ``object_id``, ``name``, race, sex, base class and the item in hand."""
    if len(body) < 23:
        return {}
    x, y, z, _vehicle, object_id = struct.unpack_from("<iiiii", body, 1)
    name, pos = _read_utf16le_string(body, 21)
    race = sex = base_class = weapon = None
    if pos + 12 <= len(body):
        race, sex, base_class = struct.unpack_from("<iii", body, pos)
    if pos + 24 <= len(body):  # under, head, right hand
        weapon = struct.unpack_from("<i", body, pos + 20)[0]
    return {"x": x, "y": y, "z": z, "object_id": object_id, "name": name, "race": race, "female": bool(sex),
            "base_class": base_class, "weapon": weapon}


def parse_spawn_item(body: bytes) -> dict:
    """Parse SpawnItem (0x0B) -- a dropped item appearing in the world."""
    if len(body) < 29:
        return {}
    return {
        "object_id": struct.unpack_from("<i", body, 1)[0],
        "item_id": struct.unpack_from("<i", body, 5)[0],
        "x": struct.unpack_from("<i", body, 9)[0],
        "y": struct.unpack_from("<i", body, 13)[0],
        "z": struct.unpack_from("<i", body, 17)[0],
        "stackable": struct.unpack_from("<i", body, 21)[0] != 0,
        "count": struct.unpack_from("<i", body, 25)[0],
    }


def parse_drop_item(body: bytes) -> dict:
    """Parse DropItem (0x0C) -- same format as SpawnItem but with dropper id first."""
    if len(body) < 33:
        return {}
    return {
        "dropper_id": struct.unpack_from("<i", body, 1)[0],
        "object_id": struct.unpack_from("<i", body, 5)[0],
        "item_id": struct.unpack_from("<i", body, 9)[0],
        "x": struct.unpack_from("<i", body, 13)[0],
        "y": struct.unpack_from("<i", body, 17)[0],
        "z": struct.unpack_from("<i", body, 21)[0],
        "stackable": struct.unpack_from("<i", body, 25)[0] != 0,
        "count": struct.unpack_from("<i", body, 29)[0],
    }


# NpcInfo binary layout -- offsets from packet opcode byte (index 0)
_NPCINFO_NAME_OFFSET = 122  # byte after opcode where the UTF-16-LE name starts


def parse_npc_info(body: bytes) -> dict:
    """Parse NpcInfo (0x16) -- extract objectId, position, heading, speeds, name, title."""
    if len(body) < _NPCINFO_NAME_OFFSET + 2:
        return {}
    obj_id = struct.unpack_from("<i", body, 1)[0]
    display_id = struct.unpack_from("<i", body, 5)[0]  # real = display_id + 1000000
    is_attackable = struct.unpack_from("<i", body, 9)[0]
    x = struct.unpack_from("<i", body, 13)[0]
    y = struct.unpack_from("<i", body, 17)[0]
    z = struct.unpack_from("<i", body, 21)[0]
    heading = struct.unpack_from("<i", body, 25)[0]  # radians * 182.044 = degrees
    run_spd, walk_spd = struct.unpack_from("<ii", body, 41)  # without the multiplier
    move_multiplier = struct.unpack_from("<d", body, 73)[0]
    is_alike_dead = body[120]  # 1 = dead or fake-dead
    is_in_combat = body[119]   # 1 = in combat

    name, pos = _read_utf16le_string(body, _NPCINFO_NAME_OFFSET)
    title, _ = _read_utf16le_string(body, pos)

    # Extract NPC level from title -- format like "Lv 18 [A] Orc Fighter"
    level = 0
    if title.startswith("Lv ") or " Lv " in title:
        match = re.search(r'Lv\s+(\d+)', title)
        if match:
            level = int(match.group(1))

    return {
        "object_id": obj_id,
        "display_id": display_id,
        "is_attackable": is_attackable != 0,
        "x": x, "y": y, "z": z,
        "heading": heading,
        "is_alike_dead": is_alike_dead != 0,
        "is_in_combat": is_in_combat != 0,
        "run_spd": run_spd, "walk_spd": walk_spd, "move_multiplier": move_multiplier,
        "is_running": body[118] != 0,
        "name": name,
        "title": title,
        "level": level,
    }


def parse_die(body: bytes) -> dict:
    """Parse Die (0x06) packet."""
    if len(body) < 9:
        return {}
    return {
        "object_id": struct.unpack_from("<i", body, 1)[0],
        "can_teleport": struct.unpack_from("<i", body, 5)[0] != 0,
    }


def parse_teleport_to_location(body: bytes) -> dict:
    """Parse TeleportToLocation (0x28): object id and destination."""
    if len(body) < 17:
        return {}
    object_id, x, y, z = struct.unpack_from("<iiii", body, 1)
    return {"object_id": object_id, "x": x, "y": y, "z": z}


def parse_pet_info(body: bytes) -> dict:
    """
    Parse PetInfo (0xB1): the character's summon appeared or changed.

    ``{summon_type (1 = servitor, 2 = pet), object_id, npc_id, x, y, z, in_combat, dead, cur_hp,
    max_hp, cur_mp, max_mp, level, left, lasts}``: ``left`` of ``lasts`` is the food of a pet, the life of a servitor
    in game milliseconds. Of a whole packet also ``name``, ``exp`` between ``exp_from`` and ``exp_to`` of its level,
    ``load`` of ``max_load`` (the weight of its bag) and ``mountable``.
    """
    try:
        pos = 1
        summon_type, object_id, display_id, _ = struct.unpack_from("<iiii", body, pos); pos += 16
        x, y, z, _heading, _ = struct.unpack_from("<iiiii", body, pos); pos += 20
        pos += 10 * 4 + 4 * 8 + 3 * 4  # speeds, multipliers and collision, weapon / armor
        _owner, _running, in_combat, dead, _value = struct.unpack_from("<BBBBB", body, pos); pos += 5
        name, pos = _read_utf16le_string(body, pos)
        _, pos = _read_utf16le_string(body, pos)  # owner name
        pos += 4 * 3  # 1, pvp flag, karma
        left, lasts, cur_hp, max_hp, cur_mp, max_mp, _sp, level = struct.unpack_from("<iiiiiiii", body, pos); pos += 32
    except struct.error:
        return {}
    info = {"summon_type": summon_type, "object_id": object_id, "npc_id": display_id - 1000000, "x": x, "y": y,
            "z": z, "in_combat": bool(in_combat), "dead": bool(dead), "cur_hp": cur_hp, "max_hp": max_hp,
            "cur_mp": cur_mp, "max_mp": max_mp, "level": level, "left": left, "lasts": lasts}
    try:
        exp, exp_from, exp_to, load, max_load = struct.unpack_from("<qqqii", body, pos); pos += 32
        pos += 11 * 4  # attack, defence, accuracy ... casting speed, visual effects
        info.update(name=name, exp=exp, exp_from=exp_from, exp_to=exp_to, load=load, max_load=max_load,
                    mountable=bool(struct.unpack_from("<H", body, pos)[0]))
    except struct.error:
        pass
    return info


def parse_pet_status_update(body: bytes) -> dict:
    """
    Parse PetStatusUpdate (0xB5): ``{summon_type, object_id, x, y, z, left, lasts, cur_hp, max_hp, cur_mp, max_mp, level}``
    and ``exp, exp_from, exp_to`` of a whole packet, see :func:`parse_pet_info`.
    """
    try:
        pos = 1
        summon_type, object_id, x, y, z = struct.unpack_from("<iiiii", body, pos); pos += 20
        _, pos = _read_utf16le_string(body, pos)  # owner name
        left, lasts, cur_hp, max_hp, cur_mp, max_mp, level = struct.unpack_from("<iiiiiii", body, pos); pos += 28
    except struct.error:
        return {}
    status = {"summon_type": summon_type, "object_id": object_id, "x": x, "y": y, "z": z, "left": left, "lasts": lasts,
              "cur_hp": cur_hp, "max_hp": max_hp, "cur_mp": cur_mp, "max_mp": max_mp, "level": level}
    if len(body) >= pos + 24:
        status["exp"], status["exp_from"], status["exp_to"] = struct.unpack_from("<qqq", body, pos)
    return status


def _parse_pet_item(body: bytes, pos: int) -> tuple[dict, int]:
    """One item of a pet's bag (28 bytes): as in the owner's, without augmentation and mana."""
    type1, object_id, item_id, count, type2, _, equipped, body_part, enchant, _ = struct.unpack_from("<HiiiHHHiHH", body, pos)
    return {"type1": type1, "object_id": object_id, "item_id": item_id, "count": count, "type2": type2, "equipped": equipped,
            "body_part": body_part, "enchant": enchant}, pos + 28


def parse_pet_item_list(body: bytes) -> list[dict]:
    """Parse PetItemList (0xB2): all there is in the pet's bag."""
    items, pos = [], 3
    for _ in range(struct.unpack_from("<H", body, 1)[0] if len(body) >= 3 else 0):
        if pos + 28 > len(body):
            break
        item, pos = _parse_pet_item(body, pos)
        items.append(item)
    return items


def parse_pet_inventory_update(body: bytes) -> list[dict]:
    """Parse PetInventoryUpdate (0xB3): the changed items, each with ``change`` 1 = added, 2 = modified, 3 = removed."""
    items, pos = [], 3
    for _ in range(struct.unpack_from("<H", body, 1)[0] if len(body) >= 3 else 0):
        if pos + 30 > len(body):
            break
        change = struct.unpack_from("<H", body, pos)[0]
        item, pos = _parse_pet_item(body, pos + 2)
        items.append({**item, "change": change})
    return items


def parse_ride(body: bytes) -> dict:
    """Parse Ride (0x86): ``{object_id, mounted, mount_type (1 = strider, 2 = wyvern), npc_id}`` of a player who got on or off."""
    if len(body) < 17:
        return {}
    object_id, mounted, mount_type, display_id = struct.unpack_from("<iiii", body, 1)
    return {"object_id": object_id, "mounted": bool(mounted), "mount_type": mount_type if mounted else 0,
            "npc_id": display_id - 1000000 if mounted else 0}


def parse_set_summon_remain_time(body: bytes) -> dict:
    """Parse SetSummonRemainTime (0xD1), sent every 5 s: ``{lasts, left}``, the servitor's life in game milliseconds."""
    if len(body) < 9:
        return {}
    lasts, left = struct.unpack_from("<ii", body, 1)
    return {"lasts": lasts, "left": left}


def parse_pet_delete(body: bytes) -> dict:
    """Parse PetDelete (0xB6): ``{summon_type, object_id}``."""
    if len(body) < 9:
        return {}
    summon_type, object_id = struct.unpack_from("<ii", body, 1)
    return {"summon_type": summon_type, "object_id": object_id}


def parse_attack(body: bytes) -> dict:
    """
    Parse Attack (0x05): ``{"attacker_id": int, "hits": [(target_id, damage, flags), ...]}``.

    Layout: attacker, first hit (target, damage, flags byte), attacker x/y/z, the number of further
    hits (short), the further hits, target x/y/z. A polearm or an area attack hits several targets.
    """
    if len(body) < 1 + 4 + 9 + 12 + 2:
        return {}
    attacker = struct.unpack_from("<i", body, 1)[0]
    pos = 5
    hits = [struct.unpack_from("<iiB", body, pos)]
    pos += 9 + 12
    count = struct.unpack_from("<H", body, pos)[0]
    pos += 2
    for _ in range(count):
        if pos + 9 > len(body):
            break
        hits.append(struct.unpack_from("<iiB", body, pos))
        pos += 9
    return {"attacker_id": attacker, "hits": hits}


def parse_magic_skill_use(body: bytes) -> dict:
    """
    Parse MagicSkillUse (0x48): a creature starts casting.

    ``hit_time`` and ``reuse`` are milliseconds of *game* time (divide by the server ``TimeScale``
    for real time).
    """
    if len(body) < 25:
        return {}
    caster_id, target_id, skill_id, skill_level, hit_time, reuse = struct.unpack_from("<iiiiii", body, 1)
    return {"caster_id": caster_id, "target_id": target_id, "skill_id": skill_id,
            "skill_level": skill_level, "hit_time": hit_time, "reuse": reuse}


# SystemMessage parameter types (SystemMessage.TYPE_* on the server).
_SM_TEXT, _SM_INT, _SM_SKILL, _SM_LONG, _SM_ZONE, _SM_PLAYER = 0, 1, 4, 6, 7, 12


def parse_system_message(body: bytes) -> dict:
    """
    Parse SystemMessage (0x64): ``{"msg_id": int, "params": [...]}``.

    Text and player names become ``str``, numbers ``int``, skill names ``(skill_id, level)`` and zone
    names ``(x, y, z)``; every other parameter type is a single ``int`` (item / NPC ids, ...).
    """
    if len(body) < 9:
        return {}
    msg_id, count = struct.unpack_from("<ii", body, 1)
    pos, params = 9, []
    for _ in range(count):
        if pos + 4 > len(body):
            break
        ptype = struct.unpack_from("<i", body, pos)[0]; pos += 4
        if ptype in (_SM_TEXT, _SM_PLAYER):
            value, pos = _read_utf16le_string(body, pos)
        elif ptype == _SM_LONG:
            if pos + 8 > len(body):
                break
            value = struct.unpack_from("<q", body, pos)[0]; pos += 8
        elif ptype in (_SM_SKILL, _SM_ZONE):
            n = 2 if ptype == _SM_SKILL else 3
            if pos + 4 * n > len(body):
                break
            value = struct.unpack_from(f"<{n}i", body, pos); pos += 4 * n
        else:
            if pos + 4 > len(body):
                break
            value = struct.unpack_from("<i", body, pos)[0]; pos += 4
        params.append(value)
    return {"msg_id": msg_id, "params": params}


def parse_get_item(body: bytes) -> dict:
    """Parse GetItem (0x0D): who picked up which ground item (object id)."""
    if len(body) < 9:
        return {}
    picker_id, object_id = struct.unpack_from("<ii", body, 1)
    return {"picker_id": picker_id, "object_id": object_id}


def parse_revive(body: bytes) -> dict:
    """Parse Revive (0x07)."""
    if len(body) < 5:
        return {}
    return {"object_id": struct.unpack_from("<i", body, 1)[0]}


def parse_delete_object(body: bytes) -> dict:
    """Parse DeleteObject (0x12) packet."""
    if len(body) < 5:
        return {}
    return {
        "object_id": struct.unpack_from("<i", body, 1)[0],
    }


def parse_abnormal_status_update(body: bytes) -> dict:
    """
    Parse AbnormalStatusUpdate (0x7F) -- buff/debuff list.

    Note: the ``count`` field written by the server may be larger than the
    number of *actually serialised* entries because inactive effects are
    skipped inside the loop.  We parse until the packet runs out of bytes.
    """
    if len(body) < 3:
        return {"buffs": []}
    pos = 3
    end = len(body)
    buffs = []
    while pos + 10 <= end:
        skill_id = struct.unpack_from("<i", body, pos)[0]; pos += 4
        skill_level = struct.unpack_from("<H", body, pos)[0]; pos += 2
        duration = struct.unpack_from("<i", body, pos)[0]; pos += 4
        buffs.append({
            "skill_id": skill_id,
            "skill_level": skill_level,
            "duration": duration,
        })
    return {"buffs": buffs}


def parse_npc_html_message(body: bytes) -> dict:
    """NpcHtmlMessage (0x0F): ``npc_object_id`` (0 = no NPC), ``html``, ``item_id`` (a book / item dialog)."""
    if len(body) < 5:
        return {}
    npc_object_id = struct.unpack_from("<i", body, 1)[0]
    html, pos = _read_utf16le_string(body, 5)
    item_id = struct.unpack_from("<i", body, pos)[0] if pos + 4 <= len(body) else 0
    return {"npc_object_id": npc_object_id, "html": html, "item_id": item_id}


def parse_tutorial_show_html(body: bytes) -> dict:
    """TutorialShowHtml (0xA0): ``html`` of a tutorial window."""
    return {"html": _read_utf16le_string(body, 1)[0]}


def parse_tutorial_int(body: bytes) -> dict:
    """TutorialShowQuestionMark (0xA1) / TutorialEnableClientEvent (0xA2): the mark or event id."""
    return {"id": struct.unpack_from("<i", body, 1)[0]} if len(body) >= 5 else {}


_TRADE_ITEM = struct.Struct("<HiiiHHiHHHi")  # type1, object id, item id, count, type2, -, body part, enchant, -, -, price


def _parse_trade_items(body: bytes, pos: int) -> list[dict]:
    items = []
    while pos + _TRADE_ITEM.size <= len(body):
        type1, object_id, item_id, count, type2, _, body_part, enchant, _, _, price = _TRADE_ITEM.unpack_from(body, pos)
        pos += _TRADE_ITEM.size
        items.append({"object_id": object_id, "item_id": item_id, "count": count, "type1": type1, "type2": type2,
                      "body_part": body_part, "enchant": enchant, "price": price})
    return items


def parse_buy_list(body: bytes) -> dict:
    """
    BuyList (0x11): ``adena``, ``list_id`` and the ``items`` on sale with their ``price`` (tax included); ``count``
    0 = unlimited. The written item count also counts sold-out items that are left out, so read until the end.
    """
    if len(body) < 11:
        return {}
    adena, list_id = struct.unpack_from("<ii", body, 1)
    return {"adena": adena, "list_id": list_id, "items": _parse_trade_items(body, 11)}


def parse_sell_list(body: bytes) -> dict:
    """SellList (0x10): ``adena`` and the inventory ``items`` the merchant buys, ``price`` = what it pays per piece."""
    if len(body) < 11:
        return {}
    adena = struct.unpack_from("<i", body, 1)[0]
    return {"adena": adena, "items": _parse_trade_items(body, 11)}


def parse_quest_list(body: bytes) -> dict:
    """QuestList (0x80): ``quests`` = {quest id: cond} of the started quests (cond 0 = no state yet)."""
    if len(body) < 3:
        return {"quests": {}}
    count = struct.unpack_from("<H", body, 1)[0]
    quests, pos = {}, 3
    for _ in range(count):
        if pos + 8 > len(body):
            break
        quest_id, cond = struct.unpack_from("<ii", body, pos)
        pos += 8
        # with the top bit set each bit is a step (some were skipped) and the highest one is the current
        quests[quest_id] = cond if cond >= 0 else (cond & 0x7FFFFFFF).bit_length()
    return {"quests": quests}


def parse_char_templates(body: bytes) -> list[dict]:
    """CharTemplates (0x17): the starting classes to choose from, {race, class_id, str, dex, con, int, wit, men}."""
    templates, pos = [], 5
    for _ in range(struct.unpack_from("<i", body, 1)[0]):
        if pos + 80 > len(body):
            break
        race, class_id, *stats = struct.unpack_from("<20i", body, pos)  # a stat: 0x46, its value, 0x0A
        templates.append({"race": race, "class_id": class_id,
                          **dict(zip(("str", "dex", "con", "int", "wit", "men"), stats[1::3]))})
        pos += 80
    return templates


def parse_char_create_fail(body: bytes) -> dict:
    """CharCreateFail (0x1A): ``reason`` (0 failed, 1 too many characters, 2 name exists, 3 16 chars, 4 bad name)."""
    return {"reason": struct.unpack_from("<i", body, 1)[0] if len(body) >= 5 else -1}


def parse_acquire_skill_list(body: bytes) -> dict:
    """AcquireSkillList (0x8A): ``skill_type`` and the learnable ``skills`` ({id, level, max_level, sp, requirements})."""
    if len(body) < 9:
        return {"skill_type": 0, "skills": []}
    skill_type, count = struct.unpack_from("<ii", body, 1)
    skills, pos = [], 9
    for _ in range(count):
        if pos + 20 > len(body):
            break
        skill_id, level, max_level, sp, requirements = struct.unpack_from("<iiiii", body, pos)
        pos += 20
        skills.append({"id": skill_id, "level": level, "max_level": max_level, "sp": sp, "requirements": requirements})
    return {"skill_type": skill_type, "skills": skills}


_WAREHOUSE_ITEM = struct.Struct("<HiiiHHiHHHiq")  # type1, object id, item id, count, type2, -, body part, enchant, -, -, object id, augment


def parse_warehouse_list(body: bytes) -> dict:
    """WareHouseDepositList (0x41) / WareHouseWithdrawalList (0x42): ``warehouse_type``, ``adena`` and the ``items``."""
    if len(body) < 9:
        return {}
    warehouse_type, adena, count = struct.unpack_from("<HiH", body, 1)
    items, pos = [], 9
    for _ in range(count):
        if pos + _WAREHOUSE_ITEM.size > len(body):
            break
        type1, object_id, item_id, item_count, type2, _, body_part, enchant, _, _, _, _ = _WAREHOUSE_ITEM.unpack_from(body, pos)
        pos += _WAREHOUSE_ITEM.size
        items.append({"object_id": object_id, "item_id": item_id, "count": item_count, "type1": type1, "type2": type2,
                      "body_part": body_part, "enchant": enchant})
    return {"warehouse_type": warehouse_type, "adena": adena, "items": items}


def parse_multisell_list(body: bytes) -> dict:
    """
    MultiSellList (0xD0): ``list_id``, ``page``, ``finished`` and the ``entries`` ({id, products, ingredients}; a
    product or ingredient is {item_id, count, enchant}). A long list comes in several packets, 40 entries each.
    """
    if len(body) < 21:
        return {}
    list_id, page, finished, _, count = struct.unpack_from("<iiiii", body, 1)
    entries, pos = [], 21
    for _ in range(count):
        entry_id, _, _, _, n_products, n_ingredients = struct.unpack_from("<iiiBHH", body, pos)
        pos += 17
        products, ingredients = [], []
        for _ in range(n_products):
            item_id, _body_part, _type2, amount, enchant, _, _ = struct.unpack_from("<HiHiHii", body, pos)
            pos += 22
            products.append({"item_id": item_id, "count": amount, "enchant": enchant})
        for _ in range(n_ingredients):
            item_id, _type2, amount, enchant, _, _ = struct.unpack_from("<HHiHii", body, pos)
            pos += 18
            ingredients.append({"item_id": item_id, "count": amount, "enchant": enchant})
        entries.append({"id": entry_id, "products": products, "ingredients": ingredients})
    return {"list_id": list_id, "page": page, "finished": bool(finished), "entries": entries}


def parse_ask_join_party(body: bytes) -> dict:
    """AskJoinParty (0x39): ``name`` invites the character to a party with the loot rule ``distribution``."""
    name, pos = _read_utf16le_string(body, 1)
    return {"name": name, "distribution": struct.unpack_from("<i", body, pos)[0]}


_PARTY_STATS = ("cur_cp", "max_cp", "cur_hp", "max_hp", "cur_mp", "max_mp", "level", "class_id")


def _parse_party_member(body: bytes, pos: int) -> tuple[dict, int]:
    object_id = struct.unpack_from("<i", body, pos)[0]
    name, pos = _read_utf16le_string(body, pos + 4)
    stats = struct.unpack_from("<8i", body, pos)
    return {"object_id": object_id, "name": name, **dict(zip(_PARTY_STATS, stats))}, pos + 32


def parse_party_all(body: bytes) -> dict:
    """PartySmallWindowAll (0x4E): ``leader_id``, ``distribution`` and the other ``members`` of the party."""
    leader_id, distribution, count = struct.unpack_from("<iii", body, 1)
    members, pos = [], 13
    for _ in range(count):
        member, pos = _parse_party_member(body, pos)
        pos += 8  # 0, race
        members.append(member)
    return {"leader_id": leader_id, "distribution": distribution, "members": members}


def parse_party_add(body: bytes) -> dict:
    """PartySmallWindowAdd (0x4F): ``leader_id``, ``distribution`` and the new ``member``."""
    leader_id, distribution = struct.unpack_from("<ii", body, 1)
    return {"leader_id": leader_id, "distribution": distribution, "member": _parse_party_member(body, 9)[0]}


def parse_party_update(body: bytes) -> dict:
    """PartySmallWindowUpdate (0x52): the state of one member."""
    return _parse_party_member(body, 1)[0]


def parse_party_positions(body: bytes) -> dict[int, tuple[int, int, int]]:
    """PartyMemberPosition (0xA7): object id -> (x, y, z) of the members."""
    count = struct.unpack_from("<i", body, 1)[0]
    rows = (struct.unpack_from("<iiii", body, 5 + 16 * i) for i in range(count))
    return {oid: (x, y, z) for oid, x, y, z in rows}


def parse_party_spelled(body: bytes) -> dict:
    """PartySpelled (0xEE): the ``effects`` ({skill_id, level, seconds}) on a member, its servitor or pet."""
    kind, object_id, count = struct.unpack_from("<iii", body, 1)
    effects = [struct.unpack_from("<iHi", body, 13 + 10 * i) for i in range(count) if 23 + 10 * i <= len(body)]
    return {"kind": kind, "object_id": object_id,
            "effects": [{"skill_id": i, "level": lvl, "seconds": t} for i, lvl, t in effects]}

# ---------------------------------------------------------------------------
# Clan (pledge) packets
# ---------------------------------------------------------------------------

_PLEDGE_HEAD = ("crest_id", "level", "castle_id", "hall_id", "rank", "reputation")


def _parse_pledge_tail(body: bytes, pos: int) -> tuple[dict, int]:
    """What PledgeShowMemberListAll and PledgeShowInfoUpdate share: from the crest to the war flag."""
    head = dict(zip(_PLEDGE_HEAD, struct.unpack_from("<6i", body, pos)))
    pos += 24 + 8  # two unused ints
    head["ally_id"] = struct.unpack_from("<i", body, pos)[0]
    head["ally_name"], pos = _read_utf16le_string(body, pos + 4)
    head["ally_crest_id"], at_war = struct.unpack_from("<ii", body, pos)
    head["at_war"] = bool(at_war)
    return head, pos + 8


def parse_pledge_member_list_all(body: bytes) -> dict:
    """
    PledgeShowMemberListAll (0x53): the clan (``clan_id``, ``name``, ``leader``, level, castle, clan hall,
    reputation, alliance, war) and the ``members`` of the unit ``pledge_type``: {name, level, class_id, female, race,
    object_id (0 when offline), online, has_sponsor, pledge_type}.
    """
    _main_or_sub, clan_id, pledge_type = struct.unpack_from("<iii", body, 1)
    name, pos = _read_utf16le_string(body, 13)
    leader, pos = _read_utf16le_string(body, pos)
    head, pos = _parse_pledge_tail(body, pos)
    count = struct.unpack_from("<i", body, pos)[0]
    pos += 4
    members = []
    for _ in range(count):
        member_name, pos = _read_utf16le_string(body, pos)
        level, class_id, female, race, object_id, has_sponsor = struct.unpack_from("<6i", body, pos)
        pos += 24
        members.append({"name": member_name, "level": level, "class_id": class_id, "female": bool(female),
                        "race": race, "object_id": object_id, "online": object_id != 0,
                        "has_sponsor": bool(has_sponsor), "pledge_type": pledge_type})
    return {"clan_id": clan_id, "pledge_type": pledge_type, "name": name, "leader": leader, **head, "members": members}


def parse_pledge_member_update(body: bytes) -> dict:
    """
    PledgeShowMemberListUpdate (0x54): a member's level, class or presence changed. An offline member comes with
    ``object_id`` 0, and then its ``pledge_type`` is not sent (None).
    """
    name, pos = _read_utf16le_string(body, 1)
    level, class_id, female, race, object_id, pledge_type, has_sponsor = struct.unpack_from("<7i", body, pos)
    return {"name": name, "level": level, "class_id": class_id, "female": bool(female), "race": race,
            "object_id": object_id, "online": object_id != 0, "pledge_type": pledge_type if object_id else None,
            "has_sponsor": bool(has_sponsor)}


def parse_pledge_member_add(body: bytes) -> dict:
    """PledgeShowMemberListAdd (0x55): a new member (or one of a sub-unit, sent after the main list)."""
    name, pos = _read_utf16le_string(body, 1)
    level, class_id, _zero, _one, online, pledge_type = struct.unpack_from("<6i", body, pos)
    return {"name": name, "level": level, "class_id": class_id, "online": bool(online), "pledge_type": pledge_type}


def parse_pledge_member_delete(body: bytes) -> str:
    """PledgeShowMemberListDelete (0x56): the name of the member that left or was expelled."""
    return _read_utf16le_string(body, 1)[0]


def parse_pledge_info_update(body: bytes) -> dict:
    """PledgeShowInfoUpdate (0x88): the clan's level, castle, clan hall, reputation, alliance and war flag."""
    clan_id = struct.unpack_from("<i", body, 1)[0]
    return {"clan_id": clan_id, **_parse_pledge_tail(body, 5)[0]}


def parse_pledge_status_changed(body: bytes) -> dict:
    """PledgeStatusChanged (0xCD): who leads the clan, its crest and alliance."""
    leader_id, clan_id, crest_id, ally_id, ally_crest_id = struct.unpack_from("<5i", body, 1)
    return {"leader_id": leader_id, "clan_id": clan_id, "crest_id": crest_id, "ally_id": ally_id,
            "ally_crest_id": ally_crest_id}


def parse_pledge_info(body: bytes) -> dict:
    """PledgeInfo (0x83): the name of a clan and of its alliance (the answer to RequestPledgeInfo)."""
    clan_id = struct.unpack_from("<i", body, 1)[0]
    name, pos = _read_utf16le_string(body, 5)
    return {"clan_id": clan_id, "name": name, "ally_name": _read_utf16le_string(body, pos)[0]}


def parse_ask_join_ally(body: bytes) -> dict:
    """AskJoinAlly (0xA8): the player ``requester_id`` invites the character's clan into the alliance ``ally``."""
    return {"requester_id": struct.unpack_from("<i", body, 1)[0], "ally": _read_utf16le_string(body, 5)[0]}


def parse_ask_join_pledge(body: bytes) -> dict:
    """
    AskJoinPledge (0x32): the player ``requester_id`` invites the character into the clan ``clan``. An invitation
    into a sub-unit carries the unit too (``pledge_type``, and ``unit`` for a guard or an order of knights).
    """
    requester_id = struct.unpack_from("<i", body, 1)[0]
    first, pos = _read_utf16le_string(body, 5)
    if pos + 4 > len(body):  # the main clan: only its name follows
        return {"requester_id": requester_id, "clan": first, "pledge_type": PLEDGE_MAIN, "unit": ""}
    pledge_type = struct.unpack_from("<i", body, pos)[0]
    clan = _read_utf16le_string(body, pos + 4)[0]
    return {"requester_id": requester_id, "clan": clan, "pledge_type": pledge_type,
            "unit": first if pledge_type > 0 else ""}


def parse_pledge_skill_list(body: bytes) -> dict[int, int]:
    """PledgeSkillList (ex 0x39): the clan's skills, skill id -> level."""
    count = struct.unpack_from("<i", body, 3)[0]
    return dict(struct.unpack_from("<ii", body, 7 + 8 * i) for i in range(count))


def parse_pledge_skill_add(body: bytes) -> tuple[int, int]:
    """PledgeSkillListAdd (ex 0x3A): (skill id, level) the clan has learned."""
    return struct.unpack_from("<ii", body, 3)


def parse_pledge_power_grades(body: bytes) -> dict[int, int]:
    """PledgePowerGradeList (ex 0x3B): rank -> how many members hold it."""
    count = struct.unpack_from("<i", body, 3)[0]
    return dict(struct.unpack_from("<ii", body, 7 + 8 * i) for i in range(count))


def parse_pledge_power_info(body: bytes) -> dict:
    """PledgeReceivePowerInfo (ex 0x3C): the rank of a member and the privileges of that rank (a bit mask)."""
    grade = struct.unpack_from("<i", body, 3)[0]
    name, pos = _read_utf16le_string(body, 7)
    return {"name": name, "grade": grade, "privileges": struct.unpack_from("<I", body, pos)[0]}


def parse_pledge_member_info(body: bytes) -> dict:
    """PledgeReceiveMemberInfo (ex 0x3D): a member's unit, title, rank and its apprentice or sponsor."""
    pledge_type = struct.unpack_from("<i", body, 3)[0]
    name, pos = _read_utf16le_string(body, 7)
    title, pos = _read_utf16le_string(body, pos)
    grade = struct.unpack_from("<i", body, pos)[0]
    unit, pos = _read_utf16le_string(body, pos + 4)
    return {"name": name, "pledge_type": pledge_type, "title": title, "grade": grade, "unit": unit,
            "partner": _read_utf16le_string(body, pos)[0]}


def parse_pledge_war_list(body: bytes) -> dict:
    """PledgeReceiveWarList (ex 0x3E): ``attackers`` False = clans war is declared on, True = clans that declared."""
    tab, _page, count = struct.unpack_from("<iii", body, 3)
    pos, clans = 15, []
    for _ in range(count):
        if pos + 2 > len(body):  # the server counts clans that no longer exist and skips them
            break
        name, pos = _read_utf16le_string(body, pos)
        pos += 8
        clans.append(name)
    return {"attackers": bool(tab), "clans": clans}


def parse_sub_pledge_created(body: bytes) -> dict:
    """PledgeReceiveSubPledgeCreated (ex 0x3F): a sub-unit of the clan: its ``pledge_type``, name and leader."""
    pledge_type = struct.unpack_from("<i", body, 7)[0]
    name, pos = _read_utf16le_string(body, 11)
    return {"pledge_type": pledge_type, "name": name, "leader": _read_utf16le_string(body, pos)[0]}


def parse_radar_control(body: bytes) -> dict:
    """RadarControl (0xEB): an arrow on the map, as quests set it (``show`` 0 adds, 1 removes one, 2 removes all)."""
    show, kind, x, y, z = struct.unpack_from("<iiiii", body, 1)
    return {"show": show, "kind": kind, "x": x, "y": y, "z": z}


def parse_storage_max(body: bytes) -> dict:
    """ExStorageMaxCount (0xFE 0x2E): how many slots the inventory, the warehouse and the private shops have."""
    names = ("inventory", "warehouse", "clan_warehouse", "sell_shop", "buy_shop", "dwarf_recipes", "recipes")
    return dict(zip(names, struct.unpack_from("<7i", body, 3)))


def parse_int(body: bytes) -> int:
    """The single number of JoinParty (0x3A: 1 accepted), SendTradeRequest (0x5E: who asks), TradeDone (0x22: 1 done)."""
    return struct.unpack_from("<i", body, 1)[0]


def parse_trade_add(body: bytes) -> dict:
    """TradeOwnAdd (0x20) / TradeOtherAdd (0x21): an item put into the trade window."""
    object_id, item_id, count = struct.unpack_from("<iii", body, 5)
    return {"object_id": object_id, "item_id": item_id, "count": count}



# -- private stores ------------------------------------------------------------

_STORE_SELL_ITEM = struct.Struct("<iiiiHHHiii")  # type2, object id, item id, count, -, enchant, -, body part, price, reference
_STORE_BUY_ITEM = struct.Struct("<iiHiiHiHii")  # object id, item id, enchant, count, reference, -, body part, type2, price, wanted
_MANAGE_SELL_ITEM = struct.Struct("<iiiiHHHii")  # type2, object id, item id, count, -, enchant, -, body part, price
_MANAGE_BUY_ITEM = struct.Struct("<iHiiHiH")  # item id, enchant, count, reference, -, body part, type2
_MANAGE_BUY_SET = struct.Struct("<iHiiHiHii")  # item id, -, count, reference, -, body part, type2, price, reference


def _store_sell_items(body: bytes, pos: int, row: struct.Struct, with_reference: bool) -> tuple[list[dict], int]:
    count = struct.unpack_from("<i", body, pos)[0]
    pos += 4
    items = []
    for _ in range(count):
        if pos + row.size > len(body):
            break
        v = row.unpack_from(body, pos)
        pos += row.size
        item = {"type2": v[0], "object_id": v[1], "item_id": v[2], "count": v[3], "enchant": v[5], "price": v[8]}
        if with_reference:
            item["reference"] = v[9]
        items.append(item)
    return items, pos


def parse_private_store_list_sell(body: bytes) -> dict:
    """PrivateStoreListSell (0x9B): the sell store of ``store_id``: ``items`` with their ``price``; ``adena`` = mine."""
    store_id, package, adena = struct.unpack_from("<iii", body, 1)
    items, _ = _store_sell_items(body, 13, _STORE_SELL_ITEM, True)
    return {"store_id": store_id, "package": bool(package), "adena": adena, "items": items}


def parse_private_store_list_buy(body: bytes) -> dict:
    """
    PrivateStoreListBuy (0xB8): the buy store of ``store_id``: per item the ``price`` it pays and how many it still
    takes (``wanted``); ``object_id`` / ``count`` are my own stack of it (object id 0: I have none).
    """
    store_id, adena, count = struct.unpack_from("<iii", body, 1)
    pos, items = 13, []
    for _ in range(count):
        if pos + _STORE_BUY_ITEM.size > len(body):
            break
        oid, item_id, enchant, mine, reference, _, _, _, price, wanted = _STORE_BUY_ITEM.unpack_from(body, pos)
        pos += _STORE_BUY_ITEM.size
        items.append({"object_id": oid, "item_id": item_id, "enchant": enchant, "count": mine, "reference": reference,
                      "price": price, "wanted": wanted})
    return {"store_id": store_id, "adena": adena, "items": items}


def parse_private_store_manage_list_sell(body: bytes) -> dict:
    """PrivateStoreManageListSell (0x9A): my own sell window: what I could put up (``items``) and what is up (``listed``)."""
    owner_id, package, adena = struct.unpack_from("<iii", body, 1)
    items, pos = _store_sell_items(body, 13, _MANAGE_SELL_ITEM, False)
    listed, _ = _store_sell_items(body, pos, _STORE_SELL_ITEM, True) if pos + 4 <= len(body) else ([], pos)
    return {"owner_id": owner_id, "package": bool(package), "adena": adena, "items": items, "listed": listed}


def parse_private_store_manage_list_buy(body: bytes) -> dict:
    """PrivateStoreManageListBuy (0xB7): my own buy window: my inventory (``items``) and what I buy (``listed``)."""
    owner_id, adena, count = struct.unpack_from("<iii", body, 1)
    pos, items, listed = 13, [], []
    for _ in range(count):
        if pos + _MANAGE_BUY_ITEM.size > len(body):
            break
        item_id, enchant, n, reference, _, _, _ = _MANAGE_BUY_ITEM.unpack_from(body, pos)
        pos += _MANAGE_BUY_ITEM.size
        items.append({"item_id": item_id, "enchant": enchant, "count": n, "reference": reference})
    if pos + 4 <= len(body):
        count = struct.unpack_from("<i", body, pos)[0]
        pos += 4
        for _ in range(count):
            if pos + _MANAGE_BUY_SET.size > len(body):
                break
            item_id, _, n, reference, _, _, _, price, _ = _MANAGE_BUY_SET.unpack_from(body, pos)
            pos += _MANAGE_BUY_SET.size
            listed.append({"item_id": item_id, "count": n, "reference": reference, "price": price})
    return {"owner_id": owner_id, "adena": adena, "items": items, "listed": listed}


def parse_private_store_msg(body: bytes) -> dict:
    """PrivateStoreMsgSell (0x9C) / PrivateStoreMsgBuy (0xB9): the title over the store of ``object_id``."""
    object_id = struct.unpack_from("<i", body, 1)[0]
    text, _ = _read_utf16le_string(body, 5)
    return {"object_id": object_id, "text": text}


#: CharInfo between the base class and the title: 12 paperdoll ids, the C6 block of shorts with two augmentation ids
#: (48 bytes), 14 ints of flags and speeds, 4 doubles, hair style / colour and face
_CHAR_INFO_TO_FLAGS = 12 * 4 + 48  # the PvP flag, then the karma
_CHAR_INFO_TO_TITLE = 12 * 4 + 48 + 14 * 4 + 4 * 8 + 3 * 4
#: after the title: clan, crest, ally, ally crest, relation, then the bytes sitting, running, combat, dead, invisible,
#: mount and the private store
_CHAR_INFO_TITLE_TO_STORE = 5 * 4 + 6


def parse_char_info_store(body: bytes) -> dict:
    """
    CharInfo (0x03): the player's ``title``, clan and alliance, whether it ``sits``, its private store (``store``),
    whether it is flagged for PvP (``pvp``), its ``karma`` and how many recommendations it has (``rec_have``, 0-255).
    """
    name_end = _read_utf16le_string(body, 21)[1]
    flags = name_end + 12 + _CHAR_INFO_TO_FLAGS
    pvp, karma = struct.unpack_from("<ii", body, flags) if flags + 8 <= len(body) else (0, 0)
    pos = name_end + 12 + _CHAR_INFO_TO_TITLE
    title, pos = _read_utf16le_string(body, pos)
    clan_id, _crest, ally_id = struct.unpack_from("<iii", body, pos) if pos + 12 <= len(body) else (0, 0, 0)
    pos += _CHAR_INFO_TITLE_TO_STORE
    if pos >= len(body):
        return {}
    have = pos + 1  # the cubics, in the party room, the effects, the recommendations left, then those it has
    if have + 2 <= len(body):
        have += 2 + 2 * struct.unpack_from("<H", body, have)[0] + 1 + 4 + 1
    return {"title": title, "sits": body[pos - 6] == 0, "store": body[pos], "clan_id": clan_id, "ally_id": ally_id,
            "pvp": bool(pvp), "karma": karma,
            "rec_have": struct.unpack_from("<H", body, have)[0] if have + 2 <= len(body) else 0}

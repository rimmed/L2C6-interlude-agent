"""
One logged-in character: the connection, the combat world state (``l2_actor.world.WorldState``) and what the
non-combat parts of the agent need on top of it: every NPC in sight (the combat radar keeps monsters only), the
character's own movement, the last dialog, trade lists and the quest list.

Everything runs in one thread: :meth:`Session.pump` reads the packets, the agent's skills call it while they wait.
"""

from __future__ import annotations

import logging
import math
import os
import struct
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from l2_actor.executor import ActionExecutor, ExecutorConfig
from l2_actor.world import WorldState
from l2_client import packets
from l2_client.connection import (
    AGENT_LOGIN_PORT,
    HUMAN_LOGIN_PORT,
    ConnectionFailed,
    GameConnection,
    LoginTicket,
    login,
)
from l2_client.constants import BASE_MYSTIC_EXCLUDED_SKILLS, BASE_MYSTICS, NUKERS
from l2_client.packets import GameServerPacket as G
from l2_client.policy import CombatPolicy
from l2_client.tools.data import item_data, npc_data, skill_data

from .clan.state import EX_PACKETS as CLAN_EX_PACKETS
from .clan.state import PACKETS as CLAN_PACKETS
from .clan.state import ClanState
from .journal import Journal
from .knowledge import Knowledge, Point
from .place_report import PlaceReport
from .selection import PACKETS as SELECTION_PACKETS
from .selection import Selection
from .tracking import PACKETS, Track, Tracker

if TYPE_CHECKING:
    from .newcomer import Newcomer

log = logging.getLogger(__name__)

#: logins into an account still in the game (an offline store the login kicks), and the wait between them
LOGIN_TRIES, LOGIN_AGAIN_S = 4, 5.0
#: below this share of HP the character sits down before it begins another fight; monsters on it are fought back anyway
FIT_HP = 0.8
#: after LeaveWorld the server closes the connection itself (in a second): wait for it at most this long
LEAVE_WAIT_S = 4.0

#: The combat model's encoder still reads its features from the datapack XML (the same code as in training);
#: the agent's own knowledge comes from Parquet.
DATAPACK = Path(__file__).resolve().parents[2] / "L2J_Mobius" / "L2J_Mobius_CT_0_Interlude" / "dist" / "game" / "data" / "stats"
#: the server drops a transaction within FloodProtectorTransactionInterval (1 s) of the last one
TRANSACTION_INTERVAL_S = 1.2
#: how long the server's word on where the character stands is waited for
STAND_S = 1.5
#: the private store packets the session reads
STORE_PACKETS = (G.PRIVATE_STORE_MSG_SELL, G.PRIVATE_STORE_MSG_BUY, G.PRIVATE_STORE_LIST_SELL, G.PRIVATE_STORE_LIST_BUY,
                 G.PRIVATE_STORE_MANAGE_LIST_SELL, G.PRIVATE_STORE_MANAGE_LIST_BUY, G.RECIPE_SHOP_MSG, G.RECIPE_SHOP_SELL_LIST)
#: a cast was broken off (MagicSkillCanceled)
MAGIC_SKILL_CANCELED = 0x49
#: a bar with a colour (SetupGauge), and the colour of the breath: it starts under water and is taken away outside
SETUP_GAUGE, BREATH_BAR = 0x6D, 2
#: the party window's packets: from PartySmallWindowAll to PartySmallWindowUpdate
PARTY_PACKETS = (0x4E, 0x52)
#: ExPackets the session reads
EX_COMPASS_ZONE, EX_STORAGE_MAX_COUNT = 0x32, 0x2E
#: names of the chat channels (CreatureSay / Say2 chat types)
CHANNELS = {packets.CHAT_ALL: "all", packets.CHAT_SHOUT: "shout", packets.CHAT_WHISPER: "whisper",
            packets.CHAT_PARTY: "party", packets.CHAT_CLAN: "clan", packets.CHAT_TRADE: "trade",
            packets.CHAT_ALLIANCE: "alliance", packets.CHAT_HERO: "hero",
            10: "announce", 18: "announce", 19: "announce"}  # server announcements: no speaker, empty name
#: chat lines kept
CHAT_KEPT = 200
#: incoming packets the session or the world state (l2_actor.world) reads
HANDLED = {int(p) for p in G} - {int(G.ACQUIRE_SKILL_INFO), int(G.ACQUIRE_SKILL_DONE),
                                 int(G.EX_PACKET)} | PACKETS | SELECTION_PACKETS | {SETUP_GAUGE, 0xFE00 | EX_COMPASS_ZONE, 0xFE00 | EX_STORAGE_MAX_COUNT} | {
                                     0xFE00 | sub for sub in CLAN_EX_PACKETS}


#: seconds after goods were given away until the bag is asked for: one purchase takes several stacks
BAG_AFTER_S = 0.5
#: SystemMessages of a private store deal, from the side that gets them: "$s1 purchased ..." = I sold to $s1,
#: "You have purchased ... from $s1" = I bought from $s1 (stackable items carry the count as $s3)
SOLD_TO = (378, 380)
BOUGHT_FROM = (559, 561)
#: ... and those of a craft store: what it made for a customer (one piece, several, a failure) and, in the same order, what
#: was made for the character in somebody else's
MADE_FOR, MADE_BY = (1145, 1147, 1149), (1146, 1148, 1150)
#: a private store deal kept this long
STORE_DEALS_KEPT = 200


#: ConfirmDlg "$s1 is making an attempt at resurrection. Do you want to continue with this resurrection?"
RESURRECTION_ASKED = 1510
#: a creature that comes back into sight sooner than this is not noticed anew
REMEMBERED_S = 30.0


@dataclass
class Npc:
    """An NPC or monster in sight (NpcInfo)."""

    object_id: int
    npc_id: int
    x: int
    y: int
    z: int
    attackable: bool
    dead: bool
    seen_at: float


@dataclass
class Dialog:
    """The last NpcHtmlMessage."""

    npc_object_id: int
    html: str
    received: float
    links: list["Link"] = field(default_factory=list)
    #: the buttons of a form (``<button action=...>``) and its input fields (``<edit var=...>``): a button's command
    #: carries ``$var`` for what is typed (:meth:`dialog.Talker.submit`)
    buttons: list["Link"] = field(default_factory=list)
    fields: list[str] = field(default_factory=list)


@dataclass
class Party:
    """The party the character is in: the other members by object id (``packets.parse_party_*`` entries)."""

    leader_id: int
    distribution: int
    members: dict[int, dict] = field(default_factory=dict)


@dataclass
class Trade:
    """An open trade window with the player ``partner_id``: what each side put in, who pressed OK."""

    partner_id: int
    own: list[dict] = field(default_factory=list)
    other: list[dict] = field(default_factory=list)
    own_ok: bool = False
    other_ok: bool = False


@dataclass(frozen=True)
class Link:
    """A link of a dialog: ``kind`` is ``bypass`` (RequestBypassToServer) or ``link`` (RequestLinkHtml)."""

    kind: str
    command: str
    text: str


@dataclass
class SessionConfig:
    """Server, account and model of a session."""

    server_ip: str = "192.168.1.200"
    #: the login server's port, 0: that of the agents, or that of the people on a server without one
    login_port: int = field(default_factory=lambda: int(os.environ.get("L2_LOGIN_PORT") or 0))
    #: the key of everything the character keeps in our files; its login too, unless a newcomer thought up another
    account: str = "aiagent01"
    password: str = "aiagent01pw"
    char_slot: int = 0
    #: the character created when the account has none (``packets.build_character_create`` arguments)
    create: dict | None = None
    #: makes the account and the character by itself and knows the login (:mod:`l2_agent.newcomer`)
    newcomer: Newcomer | None = None
    model: str = ""
    server_speed: float = 1.0
    device: str = "cpu"
    threads: int = 1
    #: count the movements between the server's packets (``tracking.py``); off: as before it, to compare
    tracking: bool = True
    #: where the action journal goes (``<account>.jsonl``); ``None``: no journal
    journal_dir: Path | None = None


class Session:
    """A character in the world."""

    def __init__(self, cfg: SessionConfig, knowledge: Knowledge | None = None):
        self.cfg = cfg
        self.knowledge = knowledge or Knowledge.shared()
        self.encoder: CombatPolicy | None = None
        self.conn: GameConnection | None = None
        self.world: WorldState | None = None
        self.executor: ActionExecutor | None = None
        self.npcs: dict[int, Npc] = {}
        #: the servitors and pets among them -> the name of the owner (the title the server gives them)
        self.servitors: dict[int, str] = {}
        #: the other players in sight: object id -> (x, y), where they stand or walk to (CharInfo, moves)
        self.players: dict[int, tuple[int, int]] = {}
        #: who they are (CharInfo): object id -> {name, race, female, base_class}; kept after they leave the sight
        self.player_info: dict[int, dict] = {}
        #: the target each of them chose last (TargetSelected): object id -> (target id, when)
        self.player_targets: dict[int, tuple[int, float]] = {}
        #: the other players that sit (ChangeWaitType)
        self.players_sitting: set[int] = set()
        #: those the CharInfo showed sitting: also who sat down before it came into sight, but for a moment longer
        #: than it sits (the server says so 2.5 s after it began to stand up)
        self.players_seated: set[int] = set()
        #: when a cast of the character was broken off last
        self.cast_broken_at = 0.0
        #: when the character sat down or stood up last (``navigation.STANCE_S``)
        self.stance_at = 0.0
        #: the chat as the character sees it, its own lines too: {time, channel, object_id, name, text, own}
        self.chat: deque[dict] = deque(maxlen=CHAT_KEPT)
        #: where everybody in sight is now, the character too (:attr:`position`, :attr:`motion`)
        self.tracker = Tracker(self, cfg.tracking)
        #: keeps ``world.target_id`` to what the server has selected
        self.selection = Selection(self)
        #: tells the server where the character is, as the game client does
        self.place_report = PlaceReport(self.send, cfg.server_speed)
        #: when the packets were read last: one that comes now has waited since then at most
        self._read_at = 0.0
        #: ground height at (x, y) nearest to z, set by the navigator that has the geodata
        self.ground: Callable[[float, float, float], int | None] | None = None
        self.dialog: Dialog | None = None
        self.buy_list: dict | None = None
        self.sell_list: dict | None = None
        self.quests: dict[int, int] = {}
        #: the last AcquireSkillList of a trainer and the last warehouse list, with their "received" time
        self.skill_list: dict | None = None
        self.warehouse: dict | None = None
        #: the recipe books the server showed (RecipeBookItemList): dwarven or common -> the numbers of the recipes
        self.recipe_books: dict[bool, set[int]] = {}
        #: the last MultiSellList, its pages joined
        self.multisell: dict | None = None
        self.party: Party | None = None
        #: the effects on the own servitor or pet, by its object id: [{skill_id, level, seconds}]
        self.servitor_effects: dict[int, list[dict]] = {}
        #: an open invitation to a party ({name, distribution, received}) and the server's answer to one sent
        self.party_invite: dict | None = None
        #: the clan window: the character's clan, an invitation into one, the names of clans asked about
        self.clan = ClanState()
        #: its pet (``pets.keeper.PetKeeper``), ``None``: it keeps none
        self.pet_keeper = None
        #: the last confirmation dialog (ConfirmDlg): message id, who asks, when
        self.confirm: dict | None = None
        #: how long the player takes to answer a dialog (the character sets its persona's); when a raise is answered
        self.answers_in: Callable[[], float] = lambda: 0.0
        #: how long until the player turns to a creature that came into sight: is it behind, does it hit one of us
        self.notices_in: Callable[[bool, bool], float] = lambda behind, fights: 0.0
        #: creature -> when the player has noticed it; those out of sight -> since when
        self._noticed: dict[int, float] = {}
        #: creature -> when it came into sight (the journal tells how soon it was made a target)
        self.sighted: dict[int, float] = {}
        self._unseen: dict[int, float] = {}
        self._hits_us: set[int] = set()
        self.raise_due = 0.0
        #: the server shows the bar of the breath: by its count the character is under water
        self.short_of_breath = False
        #: it is under water on purpose (``signs.dungeon``)
        self.diving = False
        self.party_answer: tuple[int, float] | None = None
        #: who asks for a trade (object id, time), the open trade and how the last one ended (1 done, 0 cancelled)
        self.trade_request: tuple[int, float] | None = None
        self.trade: Trade | None = None
        self.trade_result: tuple[int, float] | None = None
        #: the private stores in sight: object id -> {store (packets.STORE_*), title, name, x, y, seen}
        self.shops: dict[int, dict] = {}
        #: the last store list opened (PrivateStoreListSell / Buy, with ``kind`` sell or buy) and the last window of
        #: the character's own store (PrivateStoreManageList, ``kind`` too), each with its "received" time
        self.store_list: dict | None = None
        self.store_manage: dict | None = None
        #: the title of the character's own store, as the server showed it
        self.own_store_title = ""
        #: private store deals of the character: {time, side (sold|bought), with, item_id, count}
        self.store_deals: deque[dict] = deque(maxlen=STORE_DEALS_KEPT)
        #: the work of craft stores: its own for others (``side`` "for") and that of others for it ("by")
        self.craft_jobs: deque[dict] = deque(maxlen=STORE_DEALS_KEPT)
        #: where the quest arrow on the map points
        self.radar_mark: tuple[int, int, int] | None = None
        #: slots of the inventory and the warehouses (ExStorageMaxCount)
        self.storage: dict[str, int] = {}
        #: the zone of the compass (ExSetCompassZoneCode): 0x0C peace, 0x0E PvP, 0x0B siege, 0x0F none of them
        self.compass_zone = 0x0F
        self.quests_at = 0.0
        self._transaction_at = 0.0
        self.system_messages: list[tuple[float, int]] = []
        #: callbacks (packet body, now) run for every packet, e.g. the tutorial handler
        self.listeners: list[Callable[[bytes, float], None]] = []
        #: callbacks (now) run on every pump, packets or not (the mind's port)
        self.tickers: list[Callable[[float], None]] = []
        #: the names (lower case) of the characters in the other windows of the process (``l2_agent.pilot``): its own
        #: buffers, not players to make friends with
        self.own_windows: set[str] = set()
        self.journal = Journal(cfg.journal_dir / f"{cfg.account}.jsonl" if cfg.journal_dir else None)

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------

    def connect(self, ready_timeout: float = 30.0) -> None:
        cfg = self.cfg
        npc_data.load_npc_names(str(DATAPACK / "npcs"))
        item_data.load_item_data(str(DATAPACK / "items"))
        skill_data.load_skill_data(str(DATAPACK / "skills"))
        # The same rules for base mystics as in the RL fleet: nukes, no support spells, no staff melee; the last one for
        # the nukers of the later classes too.
        self.encoder = CombatPolicy(cfg.model, server_speed=cfg.server_speed, device=cfg.device, threads=cfg.threads,
                                    class_excluded_skills=BASE_MYSTIC_EXCLUDED_SKILLS,
                                    caster_classes=BASE_MYSTICS | NUKERS,
                                    share_session=True)  # the windows of one process: one model
        for attempt in range(LOGIN_TRIES):
            try:
                self.conn = GameConnection(self._log_in(), char_slot=cfg.char_slot, create=cfg.newcomer or cfg.create)
                self.conn.enter_world()
                break
            except ConnectionFailed as e:
                # the account is still in the game (an offline store): the login server has the game server kick
                # it and refuses this time; the next try gets in
                if attempt + 1 == LOGIN_TRIES or not ("reason 7" in str(e) or "still logged in" in str(e)):
                    raise
                log.info("The account is still in the game (%s): again in %.0f s", e, LOGIN_AGAIN_S)
                time.sleep(LOGIN_AGAIN_S)
        self.world = WorldState(self.encoder, self.send, cfg.server_speed)
        self.journal.context = self._journal_context
        # No .heal: the agent plays by the rules and regenerates sitting.
        self.executor = ActionExecutor(self.send, self.world, self.encoder,
                                       ExecutorConfig(rest_heal=False, caster_classes=BASE_MYSTICS,
                                                      rest_hp=FIT_HP, rest_hp_dagger=FIT_HP))
        if not self.wait_until(lambda: self.world.ready, ready_timeout):
            raise TimeoutError("no UserInfo / SkillList from the server")
        self.encoder.bind_character(self.world.char)
        self.world.home = self.world.pos
        self.send(packets.build_request_quest_list())
        char = self.world.char
        log.info("In the world as '%s': level %d, class %d, at %s", self.conn.character_name, char.level,
                 char.class_id, self.world.pos)

    def _log_in(self) -> LoginTicket:
        """Through the port of the agents, or that of the people when the server has no other."""
        cfg = self.cfg
        for port in (cfg.login_port,) if cfg.login_port else (AGENT_LOGIN_PORT, HUMAN_LOGIN_PORT):
            def enter(account: str, password: str) -> LoginTicket:
                return login(cfg.server_ip, account, password, port=port)

            try:
                if cfg.newcomer is not None:
                    return cfg.newcomer.log_in(enter, as_human=port == HUMAN_LOGIN_PORT)
                return enter(cfg.account, cfg.password)
            except ConnectionRefusedError:
                if cfg.login_port or port == HUMAN_LOGIN_PORT:
                    raise
                log.warning("The login server has no port for agents (%d): in as a human", port)

    def _journal_context(self) -> dict:
        char = self.world.char
        return {"account": self.cfg.account, "class_id": char.class_id, "level": char.level, "at": list(self.world.pos)}

    def send(self, packet: bytes) -> None:
        self.journal.note_sent(packet)
        self.selection.sent(packet, time.time())
        self.conn.send(packet)

    def transact(self, packet: bytes) -> None:
        """Send a purchase, sale, trade or the like: the server drops one too soon after the last."""
        wait = self._transaction_at + TRANSACTION_INTERVAL_S - time.time()
        if wait > 0:
            self.idle(wait)
        self.send(packet)
        self._transaction_at = time.time()

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()

    def leave(self, timeout: float = 5.0) -> bool:
        """
        Leave the game as the Logout button does: the server closes the connection; a character sitting in a store
        stays in the world as an offline store. ``False`` when the server would not let it go (in a fight).
        """
        self.send(packets.build_logout())
        deadline, refused, left = time.time() + timeout, False, False
        try:
            while time.time() < deadline:
                for body in self.conn.poll(0.2):
                    if body[0] == G.LEAVE_WORLD and not left:
                        # the server closes the connection itself a second later: closing it first races with its
                        # switch to the offline store (the disconnect then deletes the character from the world)
                        left, deadline = True, time.time() + LEAVE_WAIT_S
                    refused |= body[0] == G.ACTION_FAILED
        except (ConnectionError, OSError, ValueError):
            left = True  # closed by the server: left
        if refused and not left:
            return False
        self.close()
        return True

    # ------------------------------------------------------------------
    # Packets
    # ------------------------------------------------------------------

    def pump(self, timeout: float = 0.05) -> None:
        unread_since = self._read_at
        bodies = self.conn.poll(timeout)
        self._read_at = time.time()
        for body in bodies:
            now = time.time()  # after the wait: an answer must not look older than the request it answers
            self.journal.note_received(body, now, HANDLED)
            self.world.handle(body, now)
            self.tracker.handle(body, now)
            self.selection.handle(body, now)
            self.place_report.handle(body, self.world.char.object_id, now, unread_since)
            self._handle(body, now)
            for listener in self.listeners:
                listener(body, now)
        self._take_raise(time.time())
        self._count_bag(time.time())
        self.tracker.sync(time.time())
        for ticker in self.tickers:
            ticker(time.time())

    #: when to ask for the bag anew, 0: not needed, and when its whole list came last
    _bag_due = bag_at = 0.0

    def goods_gone(self, now: float) -> None:
        """
        It gave goods to a player. The server then tells it of the partner's new stack as if it were its own
        (``PlayerInventory.addItem`` writes to the giver): a dwarf that had sold all believed in 2742 soulshots
        (2026-12-27). Only the whole list of the bag puts that right.
        """
        self._bag_due = now + BAG_AFTER_S

    def _count_bag(self, now: float) -> None:
        if self._bag_due and now >= self._bag_due:
            self._bag_due = 0.0
            self.send(packets.build_request_item_list())

    def settle_bag(self, timeout: float = 3.0) -> None:
        """Wait for the true bag after goods were given away."""
        since = time.time()
        if self._bag_due:
            self.wait_until(lambda: not self._bag_due and self.bag_at >= since, timeout)

    def wait_until(self, predicate: Callable[[], bool], timeout: float, step: float = 0.1) -> bool:
        deadline = time.time() + timeout
        while not predicate():
            if time.time() >= deadline:
                return False
            self.pump(step)
        return True

    def idle(self, seconds: float) -> None:
        self.wait_until(lambda: False, seconds)

    def players_near(self, x: float, y: float, radius: float) -> int:
        """How many other players are within ``radius`` of the spot (those the server shows the character)."""
        return sum(1 for px, py in self.players.values() if math.hypot(px - x, py - y) <= radius)

    def _comes_into_sight(self, oid: int, x: float, y: float, now: float) -> None:
        known = self.npcs.get(oid)
        if known is not None and not known.dead:
            return
        if known is None and oid in self._noticed and now - self._unseen.pop(oid, 0.0) < REMEMBERED_S:
            return  # round the corner and back
        behind = False
        if self.motion is not None:  # it looks where it went last
            (ax, ay, _), (bx, by, _), (mx, my, _) = self.motion.origin, self.motion.destination, self.position
            behind = (bx - ax) * (x - mx) + (by - ay) * (y - my) < 0
        self._noticed[oid] = now + self.notices_in(behind, False)
        self.sighted[oid] = now
        self._hits_us.discard(oid)

    def _goes_out_of_sight(self, npc: Npc | None, now: float) -> None:
        if npc is None:
            return
        if npc.dead:
            self._noticed.pop(npc.object_id, None)  # born again under the same id: a new one
        else:
            self._unseen[npc.object_id] = now
        if len(self._unseen) > 500:
            for oid in [o for o, at in self._unseen.items() if now - at > REMEMBERED_S]:
                del self._unseen[oid]
                self._noticed.pop(oid, None)
                self.sighted.pop(oid, None)

    def noticed(self, oid: int, now: float, fights: bool = False) -> bool:
        """
        Whether the player behind the character has seen a creature and may turn to it. The packets tell of it before
        any client has drawn it. ``fights``: it hits one of us, that is noticed sooner. For the choice of a target
        only: what keeps the character alive counts every monster at once.
        """
        due = self._noticed.get(oid, 0.0)
        if fights and due > now and oid not in self._hits_us:
            self._hits_us.add(oid)
            due = self._noticed[oid] = min(due, now + self.notices_in(False, True))
        return due <= now

    @property
    def _raisable(self) -> bool:
        """The character or its own pet lies dead: a raise is always taken, as a player does."""
        return self.world.dead or bool((getattr(self.world.char, "pet", None) or {}).get("dead"))

    def _take_raise(self, now: float) -> None:
        """Click on the dialog of a raise after a moment."""
        if not self.raise_due or now < self.raise_due:
            return
        self.raise_due = 0.0
        if self.confirm and self.confirm["message_id"] == RESURRECTION_ASKED and self._raisable:
            self.send(packets.build_dlg_answer(RESURRECTION_ASKED, 1, self.confirm["requester"]))
            self.journal.write({"kind": "raise_accepted", "status": "note", "by": self.confirm["requester"]})

    def _handle(self, body: bytes, now: float) -> None:
        pid = body[0]
        char = self.world.char
        if pid == G.CONFIRM_DLG and len(body) >= 13:
            message = struct.unpack_from("<i", body, 1)[0]
            requester = struct.unpack_from("<i", body, len(body) - 4)[0]
            self.confirm = {"message_id": message, "requester": requester, "received": now}
            if message == RESURRECTION_ASKED and self._raisable:
                self.raise_due = now + self.answers_in()
                self._take_raise(now)
            return
        if pid == G.NPC_INFO:
            npc = packets.parse_npc_info(body)
            if npc:
                did = npc["display_id"]
                self._comes_into_sight(npc["object_id"], npc["x"], npc["y"], now)
                self.npcs[npc["object_id"]] = Npc(npc["object_id"], did - 1000000 if did > 1000000 else did, npc["x"],
                                                  npc["y"], npc["z"], npc["is_attackable"], bool(npc.get("is_alike_dead")), now)
                if npc_data.is_summon(self.npcs[npc["object_id"]].npc_id) and npc["title"]:
                    self.servitors[npc["object_id"]] = npc["title"]
        elif pid == G.CHAR_INFO and len(body) >= 21:
            x, y, z, _vehicle, oid = struct.unpack_from("<iiiii", body, 1)
            if oid != char.object_id:
                self.tracker.heights[oid] = z
                self.players[oid] = (x, y)
                try:
                    info = packets.parse_char_info_head(body)
                    self.player_info[oid] = {k: info[k] for k in ("name", "race", "female", "base_class", "weapon")}
                    more = packets.parse_char_info_store(body)
                    self.player_info[oid].update({k: more.get(k, 0) for k in ("clan_id", "pvp", "karma", "rec_have")})
                    self._note_store(oid, info["name"], x, y, more, now)
                except (struct.error, KeyError, IndexError):
                    pass
        elif pid == G.CREATURE_SAY:
            said = packets.parse_chat(body)
            # other types (11: the boat's lines at login) carry an NpcString id, not text: no chat line of a player
            if said and said["chat_type"] in CHANNELS:
                self.chat.append({"time": now, "channel": CHANNELS.get(said["chat_type"], str(said["chat_type"])),
                                  "object_id": said["object_id"], "name": said["name"], "text": said["text"],
                                  "own": said["object_id"] == char.object_id, "at": self._place_of(said["object_id"])})
        elif pid == G.TARGET_SELECTED:
            chosen = packets.parse_target_selected(body)
            if chosen:
                self.player_targets[chosen["object_id"]] = (chosen["target_id"], now)
        elif pid == MAGIC_SKILL_CANCELED and len(body) >= 5:
            if struct.unpack_from("<i", body, 1)[0] == char.object_id:
                self.cast_broken_at = now
                self.world.cast_until = min(self.world.cast_until, now)  # free to fight at once
        elif pid == SETUP_GAUGE and len(body) >= 9:
            colour, left = struct.unpack_from("<ii", body, 1)
            if colour == BREATH_BAR:
                self.short_of_breath = left > 0
        elif pid == G.CHANGE_WAIT_TYPE and len(body) >= 9:
            oid, wait_type = struct.unpack_from("<ii", body, 1)
            if oid == char.object_id:
                self.stance_at = now
                if len(body) >= 21:
                    # sitting down ends a walk where the server has the character: 2026-12-28 one thought it stood beside
                    # its leader, was a thousand away, and its trade was refused as out of range
                    x, y, z = struct.unpack_from("<iii", body, 9)
                    self.tracker.tracks.pop(oid, None)
                    self.world.pos = (x, y, z)
                    self.char.x, self.char.y, self.char.z = x, y, z
            elif wait_type in (0, 1):
                (self.players_sitting.add if wait_type == 0 else self.players_sitting.discard)(oid)
                if wait_type == 1:
                    self.players_seated.discard(oid)
        elif pid == G.DELETE_OBJECT:
            gone = packets.parse_delete_object(body)
            if gone:
                self._goes_out_of_sight(self.npcs.pop(gone["object_id"], None), now)
                self.servitors.pop(gone["object_id"], None)
                self.players.pop(gone["object_id"], None)
                self.players_sitting.discard(gone["object_id"])
                self.players_seated.discard(gone["object_id"])
                self.shops.pop(gone["object_id"], None)
        elif pid == G.DIE:
            die = packets.parse_die(body)
            if die and die["object_id"] in self.npcs:
                self.npcs[die["object_id"]].dead = True
        elif pid == G.TELEPORT_TO_LOCATION:
            tp = packets.parse_teleport_to_location(body)
            if tp and tp["object_id"] == char.object_id:  # the character itself: a new place, new surroundings
                self.npcs.clear()
                self.servitors.clear()
                self._noticed.clear()
                self.sighted.clear()
                self._unseen.clear()
                self.players.clear()
            elif tp:  # another player (a respawn in the village, a gatekeeper): only it is gone from here
                self.players.pop(tp["object_id"], None)
        elif pid == G.NPC_HTML_MESSAGE:
            msg = packets.parse_npc_html_message(body)
            self.dialog = Dialog(msg["npc_object_id"], msg["html"], now, parse_links(msg["html"]),
                                 parse_buttons(msg["html"]), parse_fields(msg["html"]))
        elif pid == G.BUY_LIST:
            self.buy_list = {**packets.parse_buy_list(body), "received": now}
        elif pid == G.SELL_LIST:
            self.sell_list = {**packets.parse_sell_list(body), "received": now}
        elif pid == G.ACQUIRE_SKILL_LIST:
            self.skill_list = {**packets.parse_acquire_skill_list(body), "received": now}
        elif pid in (G.WAREHOUSE_DEPOSIT_LIST, G.WAREHOUSE_WITHDRAW_LIST):
            kind = "deposit" if pid == G.WAREHOUSE_DEPOSIT_LIST else "withdraw"
            self.warehouse = {**packets.parse_warehouse_list(body), "kind": kind, "received": now}
        elif pid == G.RECIPE_BOOK_ITEM_LIST:
            book = packets.parse_recipe_book(body)
            self.recipe_books[book["dwarven"]] = set(book["recipes"])
        elif pid == G.ETC_STATUS_UPDATE:
            char.apply_etc_status_update(packets.parse_etc_status_update(body))
        elif pid == G.QUEST_LIST:
            known, self.quests = self.quests if self.quests_at else None, packets.parse_quest_list(body)["quests"]
            self.quests_at = now
            self.journal.quests(known, self.quests)
        elif pid == G.MULTI_SELL_LIST:
            page = packets.parse_multisell_list(body)
            if page.get("page", 1) > 1 and self.multisell and self.multisell["list_id"] == page["list_id"]:
                page["entries"] = self.multisell["entries"] + page["entries"]
            self.multisell = {**page, "received": now}
        elif pid == G.RADAR_CONTROL:
            mark = packets.parse_radar_control(body)
            self.radar_mark = (mark["x"], mark["y"], mark["z"]) if mark["show"] == 0 else None
        elif pid == G.EX_PACKET and len(body) >= 3:
            sub = struct.unpack_from("<H", body, 1)[0]
            if sub == EX_STORAGE_MAX_COUNT:
                self.storage = packets.parse_storage_max(body)
            elif sub == EX_COMPASS_ZONE:
                self.compass_zone = struct.unpack_from("<i", body, 3)[0]
            elif sub in CLAN_EX_PACKETS:
                self.clan.handle_ex(sub, body, now)
        elif pid in CLAN_PACKETS:
            self.clan.handle(pid, body, now)
        elif pid in STORE_PACKETS:
            self._handle_store(pid, body, now)
        elif PARTY_PACKETS[0] <= pid <= PARTY_PACKETS[1] or pid in (G.ASK_JOIN_PARTY, G.JOIN_PARTY,
                                                                    G.PARTY_MEMBER_POSITION, G.PARTY_SPELLED):
            self._handle_party(pid, body, now)
        elif pid in (G.SEND_TRADE_REQUEST, G.TRADE_START, G.TRADE_OWN_ADD, G.TRADE_OTHER_ADD, G.TRADE_PRESS_OWN_OK,
                     G.TRADE_PRESS_OTHER_OK, G.TRADE_DONE):
            self._handle_trade(pid, body, now)
        elif pid == G.ITEM_LIST:
            self.bag_at = now
        elif pid == G.SYSTEM_MESSAGE:
            msg = packets.parse_system_message(body)
            if msg:
                self.system_messages.append((now, msg.get("msg_id", 0)))
                del self.system_messages[:-50]
                self._note_deal(msg, now)
                self._note_job(msg, now)

    def _note_store(self, oid: int, name: str, x: int, y: int, info: dict, now: float) -> None:
        """A player in sight with or without a private store (CharInfo)."""
        store = info.get("store", 0)
        (self.players_seated.add if info.get("sits") else self.players_seated.discard)(oid)
        if store in (packets.STORE_SELL, packets.STORE_BUY, packets.STORE_PACKAGE_SELL, packets.STORE_MANUFACTURE):
            shop = self.shops.setdefault(oid, {"title": ""})
            shop.update({"store": store, "name": name, "x": x, "y": y, "seen": now})
        else:
            self.shops.pop(oid, None)

    def _handle_store(self, pid: int, body: bytes, now: float) -> None:
        if pid in (G.PRIVATE_STORE_MSG_SELL, G.PRIVATE_STORE_MSG_BUY, G.RECIPE_SHOP_MSG):
            msg = packets.parse_private_store_msg(body)
            if msg["object_id"] == self.char.object_id:
                self.own_store_title = msg["text"]
            elif msg["object_id"] in self.shops:
                self.shops[msg["object_id"]]["title"] = msg["text"]
            else:  # the title may come before the CharInfo
                self.shops[msg["object_id"]] = {"title": msg["text"], "store": 0, "seen": now}
        elif pid == G.PRIVATE_STORE_LIST_SELL:
            self.store_list = {**packets.parse_private_store_list_sell(body), "kind": "sell", "received": now}
        elif pid == G.PRIVATE_STORE_LIST_BUY:
            self.store_list = {**packets.parse_private_store_list_buy(body), "kind": "buy", "received": now}
        elif pid == G.RECIPE_SHOP_SELL_LIST:
            self.store_list = {**packets.parse_recipe_shop_sell_list(body), "kind": "craft", "received": now}
        elif pid == G.PRIVATE_STORE_MANAGE_LIST_SELL:
            self.store_manage = {**packets.parse_private_store_manage_list_sell(body), "kind": "sell", "received": now}
        elif pid == G.PRIVATE_STORE_MANAGE_LIST_BUY:
            self.store_manage = {**packets.parse_private_store_manage_list_buy(body), "kind": "buy", "received": now}

    def _note_deal(self, msg: dict, now: float) -> None:
        """A private store deal of the character, from its SystemMessage."""
        msg_id, params = msg.get("msg_id"), msg.get("params") or []
        if msg_id not in SOLD_TO + BOUGHT_FROM or len(params) < 2:
            return
        count = params[2] if len(params) > 2 and isinstance(params[2], int) else 1
        self.store_deals.append({"time": now, "side": "sold" if msg_id in SOLD_TO else "bought", "with": params[0],
                                 "item_id": params[1], "count": count})
        if msg_id in SOLD_TO:
            self.goods_gone(now)

    def _note_job(self, msg: dict, now: float) -> None:
        """One run in a craft store, from its SystemMessage: with whom, what, how many (0: it failed) and the fee."""
        msg_id, params = msg.get("msg_id"), msg.get("params") or []
        if msg_id not in MADE_FOR + MADE_BY:
            return
        side = MADE_FOR if msg_id in MADE_FOR else MADE_BY
        several = msg_id == side[1]
        if len(params) != (4 if several else 3):
            return
        self.craft_jobs.append({"time": now, "side": "for" if side is MADE_FOR else "by", "with": params[0],
                                "item_id": params[-2], "count": params[1] if several else int(msg_id == side[0]),
                                "fee": params[-1]})

    def _handle_party(self, pid: int, body: bytes, now: float) -> None:
        if pid == G.ASK_JOIN_PARTY:
            self.party_invite = {**packets.parse_ask_join_party(body), "received": now}
        elif pid == G.JOIN_PARTY:
            self.party_answer = (packets.parse_int(body), now)
        elif pid == G.PARTY_SMALL_WINDOW_ALL:
            all_ = packets.parse_party_all(body)
            self.party = Party(all_["leader_id"], all_["distribution"], {m["object_id"]: m for m in all_["members"]})
        elif pid == G.PARTY_SMALL_WINDOW_DELETE_ALL:
            self.party = None
        elif pid == G.PARTY_SMALL_WINDOW_ADD:
            added = packets.parse_party_add(body)
            if self.party is None:  # the one who invited gets no PartySmallWindowAll
                self.party = Party(added["leader_id"], added["distribution"])
            self.party.leader_id = added["leader_id"]
            self.party.members[added["member"]["object_id"]] = added["member"]
        elif pid == G.PARTY_SPELLED and (spelled := packets.parse_party_spelled(body))["kind"]:
            # the own servitor or pet, in a party or not: nobody else's is told
            self.servitor_effects = {spelled["object_id"]: spelled["effects"]}
        elif self.party is None:
            return
        elif pid == G.PARTY_SMALL_WINDOW_DELETE:
            self.party.members.pop(packets.parse_int(body), None)
        elif pid == G.PARTY_SMALL_WINDOW_UPDATE:
            member = packets.parse_party_update(body)
            self.party.members.setdefault(member["object_id"], {}).update(member)
        elif pid == G.PARTY_MEMBER_POSITION:
            for oid, pos in packets.parse_party_positions(body).items():
                if oid in self.party.members:
                    self.party.members[oid]["pos"] = pos
        elif pid == G.PARTY_SPELLED:
            spelled = packets.parse_party_spelled(body)
            if spelled["object_id"] in self.party.members:
                self.party.members[spelled["object_id"]]["effects"] = spelled["effects"]

    def _handle_trade(self, pid: int, body: bytes, now: float) -> None:
        if pid == G.SEND_TRADE_REQUEST:
            self.trade_request = (packets.parse_int(body), now)
        elif pid == G.TRADE_START:
            self.trade = Trade(packets.parse_int(body))
        elif pid == G.TRADE_DONE:
            if self.trade is not None and self.trade.own:
                self.goods_gone(now)
            self.trade, self.trade_result = None, (packets.parse_int(body), now)
        elif self.trade is None:
            return
        elif pid == G.TRADE_OWN_ADD:
            self.trade.own.append(packets.parse_trade_add(body))
        elif pid == G.TRADE_OTHER_ADD:
            self.trade.other.append(packets.parse_trade_add(body))
        elif pid == G.TRADE_PRESS_OWN_OK:
            self.trade.own_ok = True
        elif pid == G.TRADE_PRESS_OTHER_OK:
            self.trade.other_ok = True

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    @property
    def char(self):
        return self.world.char

    @property
    def motion(self) -> Track | None:
        """The character's last move, ``None`` when it was seen to stop."""
        return self.tracker.tracks.get(self.char.object_id)

    def _place_of(self, object_id: int) -> tuple[int, int] | None:
        """Where a player is at this moment: in sight, or on the map of the party."""
        if object_id == self.char.object_id:
            return self.position[:2]
        members = self.party.members if self.party is not None else {}
        pos = self.players.get(object_id) or (members.get(object_id, {}).get("pos") or ())[:2]
        return tuple(pos) if len(pos) == 2 else None

    @property
    def position(self) -> tuple[int, int, int]:
        """Where the character is now: along its last move, else the last known spot."""
        motion = self.motion
        if motion is not None:
            x, y, z = motion.position(time.time())
            if self.ground is not None:  # the height comes from the ground, the move knows only its ends
                z = self.ground(x, y, z) or z
            self.world.pos = (x, y, z)
            # the model leaves out monsters far above or below: after a long walk an old height hid all of them
            self.char.x, self.char.y, self.char.z = x, y, z
            return self.world.pos
        return self.world.pos

    def player_at(self, object_id: int) -> tuple[int, int] | None:
        """Where another player in sight is at this moment: ``players`` has the end of its walk."""
        if object_id not in self.players:
            return None
        track = self.tracker.tracks.get(object_id)
        return tuple((track.position(time.time()) if track is not None else self.players[object_id])[:2])

    def height_of(self, object_id: int) -> int:
        """The height another player was last seen at (where its walk ends), else the character's own."""
        return self.tracker.heights.get(object_id, self.position[2])

    def stand(self) -> float:
        """
        Stop, and learn from the server where the character stands; how far that is from where it was thought to be. A walk
        ordered at the moment the last one ended is told to all and never made there: 2026-12-31 two "stood" on one spot
        for two minutes, and each trade between them was refused as out of range.
        """
        self.wait_until(lambda: self.motion is None or self.motion.arrived(time.time()), 3.0)
        x, y, z = thought = self.position
        self.tracker.stopped_at = 0.0
        self.send(packets.build_move_to_location(x, y, z, x, y, z))
        if not self.wait_until(lambda: self.tracker.stopped_at > 0.0, STAND_S):
            return 0.0
        off = math.dist(thought[:2], self.position[:2])
        if off > 50.0:
            log.info("The server has the character at %s, not at %s", self.position, thought)
        return off

    def distance(self, x: float, y: float) -> float:
        px, py, _ = self.position
        return math.hypot(px - x, py - y)

    def find_npc(self, npc_id: int, near: Point | None = None) -> Npc | None:
        """The nearest living NPC of template ``npc_id`` in sight."""
        found = [n for n in self.npcs.values() if n.npc_id == npc_id and not n.dead]
        if not found:
            return None
        x, y = (near.x, near.y) if near else self.position[:2]
        return min(found, key=lambda n: math.hypot(n.x - x, n.y - y))

    def item_count(self, item_id: int) -> int:
        return sum(int(i.get("count", 0)) for i in self.char.items if i.get("item_id") == item_id)

    def items_of(self, item_id: int) -> list[dict]:
        return [i for i in self.char.items if i.get("item_id") == item_id]

    @property
    def adena(self) -> int:
        return self.item_count(57)


def parse_links(html: str) -> list[Link]:
    """The links of a dialog in their order: ``<a action="bypass -h X">text</a>`` and ``<a action="link X">``. One the server
    forgot to close ends where the next begins, as in the game client."""
    import re

    links = []
    for action, text in re.findall(r'<a\s+[^>]*action="([^"]+)"[^>]*>(.*?)(?:</a>|(?=<a\b))', html, re.S | re.I):
        text = re.sub(r"<[^>]+>", "", text).strip()
        if action.startswith("bypass"):
            command = re.sub(r"^bypass\s+(-h\s+)?", "", action)
            links.append(Link("bypass", command, text))
        elif action.startswith("link"):
            links.append(Link("link", action[4:].strip(), text))
    return links


def parse_buttons(html: str) -> list[Link]:
    """The buttons of a dialog in their order: ``<button value="text" action="bypass -h X">`` (a form's submit)."""
    import re

    buttons = []
    for tag in re.findall(r"<button\s[^>]*>", html, re.I):
        action = re.search(r'action="([^"]+)"', tag, re.I)
        if action is None or not action.group(1).startswith("bypass"):
            continue
        value = re.search(r'value="([^"]*)"', tag, re.I)
        buttons.append(Link("bypass", re.sub(r"^bypass\s+(-h\s+)?", "", action.group(1)), value.group(1) if value else ""))
    return buttons


def parse_fields(html: str) -> list[str]:
    """The input fields of a dialog (``<edit var="amount">``), by their variable names."""
    import re

    return re.findall(r'<edit\s[^>]*var="?(\w+)', html, re.I)

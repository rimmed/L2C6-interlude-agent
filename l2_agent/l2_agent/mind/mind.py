"""
The agent's side of the mind: events out, commands in, the directives carried out by the character.

:class:`Mind` hangs on the session's tickers, so the events, the status file and the commands are looked after on
every pump, whatever step the character is in. What takes time (a walk, a trade) is done by the character between
steps (:meth:`Mind.run_actions`); a step of a mode breaks off when a new command waits
(:meth:`directives.DirectiveBook.interrupt`).
"""

from __future__ import annotations

import importlib
import json
import logging
import math
import random
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING

from l2_client import packets
from l2_client.packets import GameServerPacket as G

from ..clan.leader import RANK_PRIVILEGES
from ..clan.state import Privilege
from ..density import entries_of, place_for, spots_for
from ..equipment import shots_in_bag, shots_left
from ..huntcheck import HUNT_MIN
from ..knowledge import NO_WAY, Point, find_place
from ..market.deal import OFF, OK_RANGE, TRADE_RANGE
from ..market.places import Landmark, landmark_in, nearest_market
from ..navigation import Frozen
from ..raid.book import boss as raid_boss
from ..raid.road import RaidRoad
from ..raid.scout import RaidScout
from ..regions import is_mage
from ..roles import role_of
from ..rooms.table import dungeon_at
from ..social import TOO_FAR, TRADE_REFUSALS, Social
from ..store import CharacterStore, open_store
from ..talk.chooser import ReplyChooser
from . import healer as _healer
from . import party_play as _party_play
from .chat import Chatter, Line
from .directives import GESTURES, CommandError, Directive, DirectiveBook, parse_command
from .errand import PartyErrand
from .events import EventFeed
from .fares import FareGift, FareNeed
from .favour import BuffFavour
from .hot import HotReload
from .party_play import PartyPlay
from .port import MindPort
from .recommend import Evaluation, HelpWatch
from .rally import AHEAD, AT_EXIT, NOBODY, WITH, Rally
from .tuning import Tuning

if TYPE_CHECKING:
    from ..character import Character

log = logging.getLogger(__name__)

#: a mode step runs this long at most before the character looks at its options again
MODE_STEP_S = 120.0
#: the market block of the status (goods, wants at the agent's own prices) is computed this often
MARKET_VIEW_S = 30.0
#: a trade window untouched for so long is closed
WINDOW_LEFT_S = 120.0
#: ... and what the bag lacks for a hunt
SUPPLIES_VIEW_S = 15.0
#: a command name the mind may use for another
ALIASES = {"stop": "hold", "follow": "party_play"}
#: actions done at once, from the ticker, without waiting for the step to end (each sends one packet)
FAST = ("raid_news", "invite", "attack", "accept_invite", "decline_invite", "trade_answer", "trade_confirm", "trade_cancel", "sit", "stand", "rest",
        "gesture", "choose_room", "clan_invite", "clan_answer", "clan_expel", "clan_rank", "ally_invite", "ally_answer",
        "clan_steer", "clan_call", "clan_put", "clan_errand")
#: what a dead character cannot do: refused, not put off until it is raised
LIVING = ("go_to", "travel", "scout", "prepare", "to_market", "sit", "stand", "rest", "attack", "trade_open", "use_item", "buff_player", "recommend", "give_fare")
#: an Attack's hit flag: the hit carried a soulshot
HIT_SOULSHOT = 0x10
#: this many of the character's own hits without a shot within SHOTS_WINDOW_S (with shots in the bag) turn the
#: automatic shots on again, at most every SHOTS_AGAIN_S
SHOTS_UNSHOT_HITS, SHOTS_WINDOW_S, SHOTS_AGAIN_S = 3, 10.0, 30.0
#: what the hungriest weapon (a bow) takes for one hit: with fewer there is nothing to turn on. 2027-01-01 74 agents with a
#: single shot in the bag turned them on 3516 times in three hours
SHOTS_A_HIT = 6
#: tuning.json is looked at this often
TUNING_EVERY_S = 2.0
#: a whisper the mind leaves this long without an answer, in a talk that has gone back and forth, gets a goodbye (once in
#: a talk); any other unanswered line stays without a word, as most players leave it
STAND_IN_S = 60.0
#: so many own whispers to one player within TALK_S are a talk
TALKED, TALK_S = 2, 900.0
#: read by the others as an end (:data:`CLOSES`): nobody answers them
GOODBYES = ("добре, мушу бігти, бувай", "ок, потім ще поговоримо", "давай, бувай", "ок, мені час, бб", "добре, ще спишемось")
#: ... but not a whisper that ends a talk ("сорі, вже в паті", "+, кидаю інвайт")
CLOSES = re.compile(r"(\+|(ок|окей|добре|давай|го|так|ні|нє|сорі|дяк|дякую|бб|сек)\b)(?!.*\?)")
#: actions that take the character elsewhere: the mode starts again from there
MOVES = ("go_to", "travel", "scout", "prepare", "to_market", "town", "resupply")
#: how near one comes who is called: beside the player, not across the room (a tank 145 away did not move)
BESIDE = 70
#: a member behind the clan's party goes after its leader until it is so near, for so long at most, looking again where
#: the leader is every CATCH_STEP_S
CAUGHT_UP, CATCH_UP_S, CATCH_STEP_S = 2000.0, 1500.0, 30.0
#: ... and by itself when the leader is no farther than this: the monsters on the way have just been killed
ALONE_UP_TO = 7000.0
#: whoever hunts at the party's place is no farther than this from the ground of that name for its own level
SAME_PLACE = 15000.0
#: a spot where it saw another party hunt is left to it for so long, and all so near to it
TAKEN_S, TAKEN_NEAR = 1800.0, 1500.0
#: an invitation without an answer this long is over (the server's own wait is 15 s)
INVITE_ANSWER_S = 20.0
#: a friend in sight without a party is invited again at most this often
AUTO_INVITE_S = 120.0
#: the stand-in goes for shots below this many, at most this often
SELF_SUPPLY_BELOW, SELF_SUPPLY_AGAIN_S = 50, 1800.0
#: below this height are the catacombs and necropolises: the way in is a Ziggurat gatekeeper of the Seven Signs, which
#: the agent cannot pass yet, so a scroll to town is a way out without a way back (Borvik went for shots and stayed)
NO_WAY_BACK_Z = -7000
#: the steps of the directive ``rift`` -> what the gate does (``enter`` takes the tier)
RIFT_STEPS = {"go": "to_waiting_room", "change": "change_room", "give_up": "give_up", "home": "home"}
#: the potions the status counts one by one: haste (attack speed, then run speed), healing, mana
POTIONS_SHOWN = (1375, 735, 1374, 734, 1539, 1061, 1060, 728, 726)
SCROLL_OF_ESCAPE = 736
#: the mode is kept (``CharacterStore.mode``); after a new login within this long the character goes on with it
MODE_KEEP_S = 1800.0
#: walks to a player it wants to trade with, who may walk on meanwhile
TRADE_WALKS = 4
#: how long the other's walk up to this one is waited for, each time
COMES_S = 4.0


#: the modules of the party play loaded again when their file changes, in this order (healer builds on party_play)
_PLAY_MODULES = {"party_play": _party_play, "healer": _healer}


def _entry(place: dict) -> tuple:
    """What tells the entries of one place apart (:func:`..density.entries_of`)."""
    return place["place"], place["level"], place["x"], place["y"]


def _reload_party_play() -> bool:
    """
    Load ``party_play.py`` and ``healer.py`` again when a file changed since it was loaded (between two steps of a
    mode), so a change of the party play needs no new login. Whether one was reloaded; a file that does not load keeps
    the old code.
    """
    global _party_play, _healer
    fresh = False
    for name, module in list(_PLAY_MODULES.items()):
        try:
            mtime = Path(module.__file__).stat().st_mtime
        except OSError:
            continue
        # kept on the module object: a hot reload of this file must not take a changed file for a loaded one
        known = module.__dict__.setdefault("_mind_loaded_mtime", mtime)
        if mtime == known and not (fresh and name == "healer"):
            continue
        try:
            _PLAY_MODULES[name] = importlib.reload(module)
            _PLAY_MODULES[name]._mind_loaded_mtime = mtime
        except Exception:
            log.exception("%s.py does not load: the old code plays on", name)
            continue
        log.info("%s.py reloaded", name)
        fresh = True
    _party_play, _healer = _PLAY_MODULES["party_play"], _PLAY_MODULES["healer"]
    return fresh


class Mind:
    """The link between one character and its mind."""

    # class defaults: the objects of before a hot reload get them as well
    _shots_listening = False
    _unshot_hits: list[float] = []  # noqa: RUF012 (replaced per object before the first change)
    _shots_on_at = 0.0
    #: the hunting place of the last journey: (name, x, y). Its middle is another one at another level
    _went: tuple[str, float, float] | None = None
    #: the spots it left to other parties, or found too poor: (x, y, until when)
    _taken: tuple[tuple[float, float, float], ...] = ()
    #: whom it whispered to: name -> when, the last few
    _whispered: dict[str, list[float]] = {}  # noqa: RUF012 (replaced per object before the first change)
    _closed_at: dict[str, float] = {}  # noqa: RUF012 (the same)

    def __init__(self, character: "Character"):
        self.character = character
        s = self.session = character.session
        self.port = MindPort(character.home)
        self.store = CharacterStore(open_store(mind=self.port.dir.parent), character.home)
        self.port.log.store = character.store  # of the character it plays, whoever the mind is known by
        self.book = DirectiveBook()
        self.feed = EventFeed(s)
        self.chatter = Chatter(s, character.persona, random.Random(), on_said=self._said)
        self.talk = ReplyChooser(s.conn.character_name or "", character.persona)
        self.talk.listen(self.port.past_chat(), time.time())  # what it said before a new login is not said again
        self.social = Social(s)
        self.favour = BuffFavour(character)
        self.evaluation = Evaluation(character)
        self.help_watch = HelpWatch(s, self.feed.emit)
        self.fare_gift = FareGift(character, lambda to, text: self.chatter.say("whisper", text, to=to),
                                  lambda to, amount: self.feed.emit("fare_promised", player=to, amount=amount))
        self.fare_need = FareNeed(s, character.traveller, lambda: getattr(self, "_doing", "") in ("travel", "go_to"))
        if character.traveller is not None:
            character.traveller.fare_need = self.fare_need
        self.play: PartyPlay | None = None
        #: shots for the others of the party, brought from the players' market
        self.errand = PartyErrand(s)
        #: the windows beside the character (``Pilot.companions``), set when it has some; the run to its buffers
        #: (``l2_agent.buffrun.BuffRun``): its party play stops for it when the buffs are due
        self.companions = None
        self.buff_run = None
        self.logout = False
        self._market_at, self._market_cache = 0.0, None
        self._supplies_at, self._supplies_cache = 0.0, {}
        self._places_of: tuple[int, list[dict]] = (0, [])  # the level the places were looked up for
        self._ways: dict[tuple, dict | None] = {}  # _entry(place) -> it at the spot feet reach, None: at none
        if character.market is not None and character.market.offline.returned:
            self.feed.emit("offline_back", **character.market.offline.returned)  # what the offline store did
        self.options: list = []
        self.tuning = Tuning(self.store.tuning)
        self.tuning.reload()
        self._tuning_at = 0.0
        self._mind_at = time.time()  # when the mind last sent a command
        self._invited: tuple[str, float, str] | None = None  # (name, when, directive id) of the last invitation
        self._auto_invited_at = 0.0
        self._declined: set[str] = set()
        self._supplied_at = 0.0
        self._stood_in = 0.0  # when the stand-in last answered
        #: players the character was in a party with: their invitations are taken without asking the mind
        self.friends: set[str] = set()
        self._journal_context = s.journal.context
        s.journal.context = lambda: {**self._journal_context(), "directive": self.book.current_id()}
        s.tickers.append(self.tick)
        self._mode_saved = ("", 0.0)
        self._restore_mode()
        self.hot = HotReload()
        self.feed.emit("agent_started", account=character.account, name=s.conn.character_name)

    # ------------------------------------------------------------------
    # On every pump
    # ------------------------------------------------------------------

    def tick(self, now: float) -> None:
        try:
            self.feed.poll(now)
            for command in self.port.read_commands():
                self._take(command)
            for gone in self.book.expire(now):
                self.feed.emit("directive_failed", id=gone.id, what=gone.kind, why="expired")
            self.chatter.cyrillic = bool(self.tuning.get("chat_cyrillic", 1.0))
            self.chatter.tick(now)
            self._watch_shots(now)
            if now - self._tuning_at >= TUNING_EVERY_S:
                self._tuning_at = now
                if self.tuning.reload():
                    self.feed.emit("tuned", values=dict(self.tuning))
            self._friends()
            self._gift(now)
            self._invite_answer(now)
            self._auto_invite(now)
            self._self_supply(now)
            self._stand_in(now)
            self._save_mode(now)
            self.port.write_events([e.line() for e in self.feed.take()])
            if self.port.status_due(now):
                self.port.write_status(self.status())
        except Frozen:  # of a wait in here: the character has to log in again, or swim ashore
            raise
        except Exception:  # the mind must never stop the game
            log.exception("Mind tick")

    def _restore_mode(self) -> None:
        """A new login soon after the last one (a crash, a restart): go on with the mode the mind had set."""
        try:
            saved = self.store.mode.load()
        except (OSError, ValueError):
            return
        if saved is None:
            return
        if time.time() - float(saved.get("time", 0)) > MODE_KEEP_S or saved.get("kind") in (None, "hold"):
            return
        if saved.get("account", self.character.home) != self.character.account:
            return  # of another character of the player: a young one went to hunt with the party of the main one
        try:
            directive = parse_command({"kind": saved["kind"], "args": saved.get("args") or {},
                                       "why": f"after a new login: {saved.get('why', '')}"[:300]})
        except CommandError as exc:
            log.warning("The mode of before: %s", exc)
            return
        self.book.add(directive)
        self.feed.emit("mode_restored", what=directive.kind, args=directive.args)
        log.info("Goes on with %s %s", directive.kind, directive.args)

    def _save_mode(self, now: float) -> None:
        """The mode in force, written when it changes and once a minute (its time says it is recent)."""
        mode = self.book.mode
        if self._mode_saved[0] == mode.id and now - self._mode_saved[1] < 60.0:
            return
        self._mode_saved = (mode.id, now)
        self.store.mode.save({"kind": mode.kind, "args": json.loads(json.dumps(mode.args, default=str)), "why": mode.why, "time": now,
                              "account": self.character.account})

    def _tell(self, text: str, directive: str = "", holds=None, now: float | None = None) -> None:
        """A plain line of the play for the party, in words not said lately, or left out (:mod:`..talk.phrases`)."""
        now = time.time() if now is None else now
        self.talk.listen(self.session.chat, now)
        words = self.talk.line(text, now)
        if words is None:
            return

        def still() -> bool:
            self.talk.listen(self.session.chat, time.time())
            return (holds is None or holds()) and self.talk.still(words, time.time())

        self.talk.said(words, now)
        self.chatter.say("party", words, directive=directive, holds=still, now=now)

    def _stand_in(self, now: float) -> None:
        """
        A whisper the mind has not answered for a minute, for the talk has run out: a goodbye, once in a talk, or nothing.
        A party's question left open and a stranger's first word are left so, too.
        """
        if now - self._mind_at < STAND_IN_S or self.talk.is_away(now):
            return
        for line in reversed(self.session.chat):
            if line["own"] or now - line["time"] > TALK_S:
                return  # the character has spoken since
            if line["channel"] != "whisper" or now - line["time"] < STAND_IN_S or line["time"] <= self._stood_in \
                    or not self._asks(line):
                continue
            self._stood_in = now
            name = str(line["name"]).lower()
            talked = sum(1 for at in self._whispered.get(name, ()) if now - at < TALK_S)
            if talked >= TALKED and now - self._closed_at.get(name, float("-inf")) >= TALK_S:
                self._closed_at = {**self._closed_at, name: now}
                self.chatter.say("whisper", random.choice(GOODBYES), to=line["name"], directive="", now=now)
            return

    @staticmethod
    def _asks(line: dict) -> bool:
        """A whisper that does not end the talk itself."""
        return not CLOSES.match(str(line.get("text", "")).lower())

    def _invite_answer(self, now: float) -> None:
        """The answer to the character's last invitation, as an event."""
        if self._invited is None:
            return
        name, asked, did = self._invited
        answer = self.session.party_answer
        if answer is not None and answer[1] >= asked:
            self.feed.emit("invite_answer", name=name, accepted=answer[0] == 1, directive=did)
            if answer[0] != 1 and did == "auto":
                self._declined.add(name.lower())  # asked again only after a word of the mind
            self._invited = None
        elif now - asked > INVITE_ANSWER_S:
            self.feed.emit("invite_answer", name=name, accepted=False, why="no answer", directive=did)
            if did == "auto":
                self._declined.add(name.lower())  # in a party of its own or away: not asked every 2 min again
            self._invited = None

    def _auto_invite(self, now: float) -> None:
        """
        Without a party, invite a friend (a player of an earlier party, or the mode's leader / healer) who is in sight,
        as a player does after the other came back: at most every ``AUTO_INVITE_S``, and not when the other declined.
        """
        s = self.session
        if not self.tuning.get("auto_invite", 1.0) or s.party or self._invited is not None \
                or now - self._auto_invited_at < AUTO_INVITE_S:
            return
        mode = self.book.mode.args
        known = (self.friends | {str(mode.get(k, "")).lower() for k in ("leader", "healer")}) - {""} - s.own_windows
        for oid, info in s.player_info.items():
            name = info.get("name") or ""
            if oid in s.players and name.lower() in known and name.lower() not in self._declined:
                self._auto_invited_at = now
                s.send(packets.build_request_join_party(name, int(self.tuning["loot_distribution"])))
                self._invited = (name, now, "auto")
                self.feed.emit("auto_invited", name=name)
                log.info("Invites %s again (a friend without a party)", name)
                return

    def _self_supply(self, now: float) -> None:
        """
        Out of shots and no word of the mind for ``self_supply_s``: tell the party and go for them (town, shop, back
        to this spot), as a player would.
        """
        after = self.tuning["self_supply_s"]
        if not after or now - self._mind_at < after or now - self._supplied_at < SELF_SUPPLY_AGAIN_S:
            return
        if self.book.actions or self.book.mode.kind == "free" or self.session.world.dead:
            return
        c = self.character
        if c.market is not None and (c.market.shop.kind is not None or c.market.craft_shop.is_open):
            return  # sits in its store: no hunt, no shots needed
        shot = c.equipment._shot_item()
        if not shot or shots_left(self.session, shot) >= SELF_SUPPLY_BELOW or self.session.adena < 10000:
            return
        self._supplied_at = now
        if not c.equipment.has_merchant(shot):
            self.feed.emit("self_supply", id="", note="no merchant has shots: plays on without")
            return
        if self.session.position[2] < NO_WAY_BACK_Z:
            if self.session.party:
                self.chatter.say("party", "СС закінчились, а назад у кати сам не пройду. б'ю без шотів", now=now)
            self.feed.emit("self_supply", id="", note="no way back from here: stays without shots")
            return
        if self.session.party:
            self.chatter.say("party", "СС закінчились, збігаю в місто і назад, чекай тут", now=now)
        directive = parse_command({"kind": "resupply", "why": "stand-in: no shots and no word of the mind"})
        self.book.add(directive)
        self.feed.emit("self_supply", id=directive.id)

    def _buffs(self, now: float) -> list[dict]:
        """
        The effects on the character and the seconds left of each: AbnormalStatusUpdate says how long at the moment
        it came, and every one brings a new list (a rebuff may bring the very same durations).
        """
        effects = getattr(self.session.char, "buffs", None) or []
        packet, at = self.__dict__.get("_buffs_packet", (None, now))
        if packet is not effects:
            at = now
            self.__dict__["_buffs_packet"] = (effects, now)
        out = []
        for b in effects:
            duration = int(b.get("duration", -1))
            out.append({"id": int(b.get("skill_id", 0)),
                        "left": None if duration < 0 else max(0, round(duration - (now - at)))})
        return out

    def _misses(self, skills: dict[int, float], now: float) -> bool:
        """Whether one of the effects is off the character, or has no more than its seconds left (not given again)."""
        left = {b["id"]: 1e9 if b["left"] is None else b["left"] for b in self._buffs(now)}
        return any(left.get(i, 0.0) <= most for i, most in skills.items())

    #: the invitation (its time) it is about to take, and when
    _answer_at = (0.0, 0.0)

    def _friends(self) -> None:
        """
        Remember the party's players; take an invitation of one of them (or of the mode's leader / healer) after the
        moment a player needs to see it and click.
        """
        s = self.session
        if s.party:
            self.friends |= {(m.get("name") or "").lower() for m in s.party.members.values()} - s.own_windows
            return
        invite = s.party_invite
        if not invite or time.time() - invite["received"] > 12.0:
            return
        mode = self.book.mode.args
        known = self.friends | {str(mode.get(k, "")).lower() for k in ("leader", "healer")}
        if (invite.get("name") or "").lower() in known - {""}:
            if self._answer_at[0] != invite["received"]:
                self._answer_at = (invite["received"], invite["received"] + s.answers_in())
            if time.time() < self._answer_at[1]:
                return
            s.send(packets.build_answer_join_party(True))
            s.party_invite = None
            self.feed.emit("auto_accepted", name=invite.get("name"))
            log.info("Took the invitation of %s", invite.get("name"))

    #: the trade request (its time) it is about to take, and when; the partner of the trade it took; when it presses OK
    _gift_at, _gift_from, _gift_ok_at = (0.0, 0.0), 0, 0.0
    #: a deal agreed on runs: that one answers and looks into the window (:mod:`..market.deal`)
    _dealing = False

    def _gift(self, now: float) -> None:
        """
        A trade a player of the party opens is taken, and OK pressed after theirs, each after the moment a player needs:
        with no mind that answers, nobody did (2026-12-25: four times a player held out potions in vain). Nothing of
        ours goes in; who wants something for it agrees on a deal. OK is pressed beside the giver only: the server cancels a
        trade when one of the two presses it farther than 150 away, and in a fight they walk on.
        """
        s = self.session
        if s.trade is None:
            self._gift_ok_at = 0.0
        self._left_window(now)
        request = s.trade_request
        if self._dealing:
            self._gift_from = 0
            return
        if s.trade is None and request and self.social.trade_asked_by is not None:
            if self._ours(request[0]):
                if self._gift_at[0] != request[1]:
                    self._gift_at = (request[1], request[1] + s.answers_in())
                if now >= self._gift_at[1]:
                    s.send(packets.build_answer_trade_request(True))
                    s.trade_request, self._gift_from = None, request[0]
                    log.info("Takes the trade of %s", self.feed.name_of(request[0]))
        elif s.trade is not None and s.trade.other_ok and not s.trade.own_ok and not s.trade.own and (
                s.trade.partner_id == self._gift_from or s.trade.other and self._ours(s.trade.partner_id)):
            # the second: the mind's own word took the trade (trade_answer), and nobody pressed OK
            self._gift_ok_at = self._gift_ok_at or now + s.answers_in()
            if now >= self._gift_ok_at and self._beside(s.trade.partner_id):
                s.send(packets.build_trade_done(True))
                s.trade.own_ok, self._gift_from = True, 0

    def _ours(self, oid: int) -> bool:
        """Whether the player is of the party or a friend, or may bring the fare the character lacks."""
        s = self.session
        name = (self.feed.name_of(oid) or "").lower()
        clan = getattr(s, "clan", None)  # a clanmate hands over what the clan's quest needs
        return bool(name) and bool(s.party and oid in s.party.members or name in self.friends
                                   or self.fare_need is not None and self.fare_need.wish() is not None
                                   or clan is not None and clan.in_clan and clan.member(name) is not None)

    def _beside(self, oid: int) -> bool:
        at = getattr(self.session, "players", {}).get(oid)
        return at is None or math.hypot(at[0] - self.session.position[0], at[1] - self.session.position[1]) <= OK_RANGE

    #: the fare it lacks (:class:`.fares.FareNeed`)
    fare_need: FareNeed | None = None
    #: the trade window as it was (its partner, both sides), since when
    _window: tuple = (None, 0.0)

    def _left_window(self, now: float) -> None:
        """
        A trade window nobody touches any more is closed. 2026-12-25 22:09: the model opened one right after a deal; it
        stayed for 18 minutes, and the adena of the next deal went into it.
        """
        t = self.session.trade
        looks = None if t is None or self._dealing else (
            t.partner_id, t.own_ok, t.other_ok, *((i["object_id"], i["count"]) for i in (*t.own, *t.other)))
        if looks != self._window[0]:
            self._window = (looks, now)
        elif looks is not None and now - self._window[1] > WINDOW_LEFT_S:
            self._window = (looks, now)
            self.session.send(packets.build_trade_done(False))
            log.info("Closes the trade window nobody touched for %.0f s", WINDOW_LEFT_S)

    def _fast(self, d: Directive) -> tuple[bool, str]:
        """An action of one packet, done at once (no waiting: this runs inside the session's pump)."""
        s, a, k = self.session, d.args, d.kind
        if k in ("accept_invite", "decline_invite"):
            if self.social.invited_by is None:
                return False, "no invitation"
            s.send(packets.build_answer_join_party(k == "accept_invite"))
            s.party_invite = None
            return True, ""
        if k == "trade_answer":
            if self.social.trade_asked_by is None:
                return False, "no trade request"
            s.send(packets.build_answer_trade_request(a["accept"]))
            s.trade_request = None
            return True, ""
        if k in ("trade_confirm", "trade_cancel"):
            if s.trade is None:
                return False, "no trade open"
            s.send(packets.build_trade_done(k == "trade_confirm"))
            return True, ""
        if k in ("sit", "stand", "rest"):
            self.character.fighter.rooms.asked_rest = time.time() if k == "rest" else 0.0
            if s.world.sitting != (k != "stand"):
                s.send(packets.build_request_action_use(0))
            return True, ""
        if k == "gesture":
            self.social.gesture(GESTURES[a["name"]])
            return True, ""
        if k == "invite":  # asked at once, also in a fight; the answer comes as an "invite_answer" event
            if s.party and s.party.leader_id != s.char.object_id:
                return False, "only the party leader invites"  # the server says so only in a system message
            s.send(packets.build_request_join_party(a["player"], int(a.get("distribution",
                                                                            self.tuning["loot_distribution"]))))
            self._invited = (a["player"], time.time(), d.id)
            return True, "asked"
        if k == "attack":
            if self.play is None:
                return False, "no party play running"
            return (True, "") if self.play.focus(a["target_id"]) else (False, "not a known monster")
        if k == "choose_room":
            rooms = self.character.fighter.rooms
            return (True, "") if rooms.wish(a["room"]) else (False, "not a room to choose now")
        if k.startswith(("clan_", "ally_")):
            return self._clan_fast(k, a)
        return False, f"not a fast action: {k}"

    def _clan_status(self) -> dict:
        """The clan for the status; while its member list is sent anew, as it was: the character has not left."""
        clan, desk = self.session.clan, self.character.clan_desk
        shown = getattr(self, "_clan_shown", None)
        if shown is None or not clan.settling(time.time()):
            shown = self._clan_shown = {
                "clan": clan.summary() or None, "clan_self": desk.brief() if desk is not None else None}
        return shown

    def _clan_fast(self, k: str, a: dict) -> tuple[bool, str]:
        """The clan's actions of one packet: invite, answer, expel, give a rank, the leader's wishes."""
        s, desk = self.session, self.character.clan_desk
        clan = s.clan
        if desk is None:
            return False, "clans are off for this character"
        if k == "clan_answer":
            if clan.invite is None:
                return False, "no invitation into a clan"
            s.send(packets.build_answer_join_pledge(a["accept"]))
            clan.invite = None
            return True, ""
        if k == "ally_answer":
            if clan.ally_invite is None:
                return False, "no invitation into an alliance"
            s.send(packets.build_answer_join_ally(a["accept"]))
            clan.ally_invite = None
            return True, ""
        if k == "clan_call":  # the leader's call for a need, heard in the clan's chat
            return (True, "") if desk.called(a) else (False, "no call a member of a clan takes")
        if k == "clan_put":  # a member says that it put something into the clan's warehouse
            return (True, "") if desk.told_of_gift() else (False, "not the leader of a clan")
        if k == "clan_errand":  # a part of the clan's quest, agreed in the clan's chat
            return (True, "") if desk.sent(a) else (False, "no part of a clan's quest for this character")
        if k == "clan_steer":
            if not desk.is_leader:
                return False, "not the leader of a clan"
            desk.steer(**a)
            return True, ""
        if not clan.in_clan:
            return False, "in no clan"
        if k in ("clan_invite", "ally_invite"):
            oid = self._player(a["player"])
            if oid is None:
                return False, "player not in sight"  # the server takes an invitation only of a targeted player
            if k == "ally_invite":
                if not desk.is_leader or not clan.ally_id:
                    return False, "only the leader of an alliance invites a clan"
                s.send(packets.build_request_join_ally(oid))
                return True, "asked"
            unit = int(a.get("unit", packets.PLEDGE_MAIN))
            if not desk.may(Privilege.INVITE_MEMBER):
                return False, "no right to invite"
            if clan.room(unit) <= 0:
                return False, "no room in the unit"
            s.send(packets.build_request_join_pledge(oid, unit))
            return True, "asked"
        member = clan.member(a["player"])
        if member is None:
            return False, "not a member of the clan"
        if k == "clan_expel":
            if not desk.may(Privilege.REMOVE_MEMBER):
                return False, "no right to expel"
            s.send(packets.build_oust_pledge_member(member.name))
            return True, ""
        if k == "clan_rank":
            if not desk.is_leader or not 1 <= int(a["grade"]) <= 9:
                return False, "only the leader gives ranks (1-9)"
            s.send(packets.build_pledge_set_member_power_grade(member.name, int(a["grade"])))
            if int(a["grade"]) in RANK_PRIVILEGES:
                # the server gives an online member the rights of its new rank only when they are set again
                s.send(packets.build_pledge_power(int(a["grade"]), int(RANK_PRIVILEGES[int(a["grade"])])))
            member.grade = int(a["grade"])
            return True, ""
        return False, f"not a clan action: {k}"

    def _take(self, command) -> None:
        self._mind_at = time.time()
        self._declined.clear()
        if isinstance(command, dict) and command.get("kind") in ALIASES:
            command = {**command, "kind": ALIASES[command["kind"]]}
        cid = command.get("id") if isinstance(command, dict) else None
        if isinstance(command, dict) and command.get("kind") == "tune":
            try:
                if not str(command.get("why") or "").strip():
                    raise ValueError("every command needs 'why'")
                self.tuning.save(dict(command.get("args") or {}))
            except (ValueError, OSError) as exc:
                self.feed.emit("ack", command_id=cid, ok=False, error=str(exc))
                return
            self.feed.emit("ack", command_id=cid, ok=True, what="tune", values=dict(self.tuning))
            return
        try:
            directive = parse_command(command)
        except CommandError as exc:
            self.feed.emit("ack", command_id=cid, ok=False, error=str(exc))
            return
        if self.session.world.dead and directive.kind in LIVING:
            self.book.finish(directive, False, "dead")
            self.feed.emit("ack", command_id=directive.id, ok=False, error="dead")
            return
        if directive.kind == "say":
            a = directive.args
            missing = {int(i): float(left) for i, left in (a.get("missing") or {}).items()}
            self.chatter.say(a["channel"], a["text"], a.get("to", ""), directive.id,
                             holds=(lambda: self._misses(missing, time.time())) if missing else None)
            self.book.finish(directive, True)
        elif directive.kind in FAST and not self._behind_a_thing(directive):
            ok, note = self._fast(directive)
            self.book.finish(directive, ok, note)
            self.feed.emit("ack", command_id=directive.id, ok=True, what=directive.kind)
            self.feed.emit("directive_done" if ok else "directive_failed", id=directive.id, what=directive.kind,
                           note=note)
            log.info("Mind (at once): %s %s -> %s %s", directive.kind, directive.args, ok, note)
            return
        elif directive.kind == "leave_party" and self.chatter.after("party", lambda: self._books(directive)):
            pass  # the goodbye is typed first: out of the party nobody hears it
        else:
            self._books(directive)
        self.feed.emit("ack", command_id=directive.id, ok=True, what=directive.kind)
        log.info("Mind: %s %s (%s)", directive.kind, directive.args, directive.why)

    def _books(self, directive: Directive) -> None:
        for gone in self.book.add(directive):
            self.feed.emit("directive_done" if gone.state == "cancelled" else "directive_replaced", id=gone.id, what=gone.kind)

    def _behind_a_thing(self, directive: Directive) -> bool:
        """OK for a trade a thing still goes into waits for it: pressed at once, it closed the trade empty."""
        return directive.kind == "trade_confirm" and (
            getattr(self, "_doing", "") == "trade_add" or any(d.kind == "trade_add" for d in self.book.actions))

    def _said(self, line: Line) -> None:
        self.feed.emit("said", channel=line.channel, text=line.text, to=line.to, directive=line.directive)
        if line.channel == "whisper":
            name = line.to.lower()
            self._whispered = {**self._whispered, name: [*self._whispered.get(name, ()), time.time()][-5:]}

    # ------------------------------------------------------------------
    # The character's options and steps
    # ------------------------------------------------------------------

    def choose_options(self, normal) -> list:
        """
        The options in mind mode: the mode's step, or in ``free`` mode the utility AI's options with the biases.

        Who cannot hunt on without a shop goes there first, whatever was wished: its hunts end at once. 2026-12-29: with
        "prefer hunt" 93 of 250 agents without potions began one hunt after another and stood there, up to 39 minutes.
        """
        from ..character import Option  # noqa: PLC0415 (the character imports this module)

        mode = self.book.mode
        if mode.kind == "free":
            options = normal()
            return options if self.character._must_shop() else self.book.bias(options)
        return [Option(("mind", mode.kind), 1.0)]

    def run_mode(self, kind: str) -> bool:
        """The step of a mode: play that way until the mode changes, an action waits or a while is over."""
        c, s, mode = self.character, self.session, self.book.mode
        if mode.kind != kind:
            return True
        generation = self.book.generation
        a = mode.args
        anchor = Point(int(a["x"]), int(a["y"]), int(a.get("z", s.position[2]))) if "x" in a else None
        way = {"hold": "hold", "party_play": "follow", "lead": "lead"}[kind]
        self.hot_reload()
        fresh = _reload_party_play()
        new_mode = getattr(self, "_play_for", None) != mode.id
        if fresh or self.play is None or self.play.asked != way or new_mode:
            # told only to stop, the character stays what it was: a damage dealer must not begin to taunt
            role = a.get("role") or (getattr(self.play, "role", None) if kind == "hold" else None) \
                or role_of(s.char.class_id)
            healer = a.get("healer") or (getattr(self.play, "healer", None) if kind == "hold" else None) or ""
            kind_of_play = _healer.HealerPlay if role == "healer" else _party_play.PartyPlay
            self.play = kind_of_play(s, c.fighter, c.fighter.nav, way, leader=a.get("leader", ""),
                                  role=role, healer=healer, anchor=anchor,
                                  radius=float(a["radius"]) if "radius" in a else None, tuning=self.tuning,
                                  auto=mode.id == "default", persona=c.persona, raid=a.get("raid"), rift=a.get("rift"))
            self.play.gate = getattr(c, "rift", None)
            if new_mode:
                c.fighter.rooms.asked_rest = 0.0  # another word since
            self._play_for = mode.id
            self.play.say = lambda text, holds=None: self._tell(text, mode.id, holds)
            self.play.in_a_town = self.character.traveller.in_a_town
            self.play.supplies.deal = lambda player, give, take: self._take(
                {"kind": "deal", "why": "shots within the party", "ttl": 60, "args": {
                    "player": player, "wait_s": 40, **{k: [{"item_id": i, "count": n} for i, n in items.items()]
                                                       for k, items in (("give", give), ("take", take)) if items}}})
            self.play.supplies.errand = self.errand
            self.play.supplies.shot = c.equipment._shot_item
            # to the anchor only for a new directive: a hot reload of the play (fresh) must not send it back there
            if new_mode and anchor is not None and s.distance(anchor.x, anchor.y) > 300:
                c.traveller.walk(anchor, arrive=150, interrupt=self._listening(lambda: self.book.interrupt(generation)))
        buffs = self.buff_run
        if buffs is not None and not c.in_fight and not s.world.dead:
            buffs.between(time.time())  # a party of others too: its leader takes the buffers in, all near get the dances

        def stop() -> bool:
            return self.book.interrupt(generation) or self.hot.pending() or (
                buffs is not None and not c.in_fight and buffs.wanted_now(time.time()))

        why = self.play.run(stop=stop, timeout=MODE_STEP_S)
        return why != "dead"

    def _listening(self, stop=lambda: False):
        """``stop`` for a long walk: asked all the time, so the character hears what the party says on the way too."""
        def asked() -> bool:
            self.character.fighter.rooms.tick(time.time())
            return stop()
        return asked

    def hot_reload(self) -> list[str]:
        """Load the mind's changed modules again (:mod:`hot`), between two steps; the names reloaded."""
        s = self.session
        done = self.hot.reload([self, self.book, self.feed, self.chatter, self.tuning], [s.listeners, s.tickers])
        if done:
            self.feed.emit("reloaded", modules=done)
        return done

    def interrupt(self) -> bool:
        """For the utility AI's long steps in ``free`` mode: stop for a new command."""
        return bool(self.book.actions) or self.book.mode.kind != "free"

    def owed(self) -> dict[int, int]:
        """What it has agreed to give in the deals that wait for their turn (item id -> count)."""
        out: dict[int, int] = {}
        for d in self.book.actions:
            for i in (d.args.get("give") or []) if d.kind == "deal" else ():
                out[int(i["item_id"])] = out.get(int(i["item_id"]), 0) + int(i["count"])
        return out

    def look_at_market(self) -> None:
        """What the society knows of its trade is old: told anew with the next status."""
        self._market_at = 0.0

    def deal_waits(self) -> bool:
        """A deal agreed on in the chat is to be done: the partner is on its way or waits."""
        return any(d.kind == "deal" for d in self.book.actions)

    def _stands_at_trade(self) -> bool:
        """
        A player that plays by itself stays where it is while a trade window is open; whether something waits then.
        2026-12-28: one pressed OK and went to open a store: the other was 137 away, and the server let neither end it.
        """
        s = self.session
        if self.book.mode.kind != "free" or self._dealing or getattr(s, "trade", None) is None:
            return False
        fights = lambda: self.character.in_fight  # noqa: E731
        s.wait_until(lambda: s.trade is None or bool(self.book.actions) or fights(), WINDOW_LEFT_S + 5.0)
        return bool(self.book.actions)

    def run_actions(self) -> None:
        """Do the actions that wait, in their order."""
        self.hot_reload()
        while not self.logout:
            directive = self.book.next_action()
            if directive is None:
                if self._stands_at_trade():
                    continue
                return
            self._doing = directive.kind
            try:
                ok, note = self._act(directive)
            except Frozen as why:
                # told like every end: 2027-01-02 one swam out of the water on the way to its party, the society waited 25
                # minutes for the end of that way, and it stood in town
                self.book.finish(directive, False, str(why))
                self.feed.emit("directive_failed", id=directive.id, what=directive.kind, note=str(why))
                raise
            except Exception as exc:  # noqa: BLE001 - reported to the mind, the game goes on
                log.exception("Mind action %s", directive.kind)
                ok, note = False, f"{type(exc).__name__}: {exc}"
            finally:
                self._doing = ""
            self.book.finish(directive, ok, note)
            self.feed.emit("directive_done" if ok else "directive_failed", id=directive.id, what=directive.kind,
                           note=note)

    def _player(self, name: str) -> int | None:
        s = self.session
        for oid, info in s.player_info.items():
            if (info.get("name") or "").lower() == name.lower() and oid in s.players:
                return oid
        if s.party:
            for oid, m in s.party.members.items():
                if (m.get("name") or "").lower() == name.lower():
                    return oid
        return None

    def _walk_up(self, oid: int) -> bool:
        """Beside the player, within the reach of a trade; it may walk on meanwhile."""
        s = self.session

        def near() -> bool:
            x, y = s.player_at(oid) or s.position[:2]
            return s.distance(x, y) <= TRADE_RANGE

        for _ in range(TRADE_WALKS):
            if near():
                return True
            x, y = s.players.get(oid, s.position[:2])
            if s.distance(x, y) > 100:
                self.character.traveller.walk(Point(int(x), int(y), s.height_of(oid)), arrive=100)
            s.wait_until(near, COMES_S)  # it is on its way here
        return near()

    def _act(self, d: Directive) -> tuple[bool, str]:
        c, s, social, a = self.character, self.session, self.social, d.args
        k = d.kind
        if s.world.dead and k in LIVING:
            return False, "dead"
        if k in MOVES:
            c.fighter.rooms.asked_rest = 0.0
            self.play = None  # the mode plays on from where the character is now (hold: its new spot)
        if k == "go_to":
            if a.get("town"):
                return self._to_town()
            if a.get("player"):
                oid = self._player(a["player"])
                spot = PartyPlay(s, c.fighter, c.fighter.nav).where(oid)
                if spot is None:
                    return False, "player not in sight"
                target, arrive = Point(int(spot[0]), int(spot[1]), int(spot[2])), BESIDE
            else:
                target, arrive = Point(a["x"], a["y"], a.get("z", s.position[2])), 150
            if s.distance(target.x, target.y) > 3000 or abs(target.z - s.position[2]) > 500:
                ok = c.traveller.reach(target, arrive=300)  # by gatekeeper when it pays, as a player goes
            else:
                ok = c.traveller.walk(target, arrive=arrive, interrupt=self._listening())
            return bool(ok), f"at {s.position}"
        if k == "invite":
            if self.character.watch is not None:
                self.character.watch.invited()
            return social.invite(a["player"], int(a.get("distribution", self.tuning["loot_distribution"]))), ""
        if k in ("accept_invite", "decline_invite"):
            if social.invited_by is None:
                return False, "no invitation"
            return social.answer_invite(k == "accept_invite"), ""
        if k == "leave_party":
            return social.leave_party(), ""
        if k == "trade_open":
            oid = self._player(a["player"])
            if oid is None:
                return False, "player not in sight"
            if not self._walk_up(oid):
                return False, "did not get to the player"
            if social.open_trade(oid):
                return True, ""
            # the server had this one elsewhere: it knows now, and goes there
            again = social.trade_refused == TOO_FAR and self._walk_up(oid) and social.open_trade(oid)
            return again, "" if again else TRADE_REFUSALS.get(social.trade_refused, "no answer")
        if k == "trade_answer":
            return social.answer_trade(a["accept"]), ""
        if k == "trade_add":
            items = s.items_of(a["item_id"])
            if not items:
                return False, "no such item"
            count = int(a.get("count", items[0].get("count", 1)))
            return social.put_in_trade(items[0]["object_id"], count), ""
        if k in ("trade_confirm", "trade_cancel"):
            if s.trade is None:
                return False, "no trade open"
            if k == "trade_confirm" and not s.trade.own and not s.trade.other:
                return False, "nothing in the trade"
            s.transact(packets.build_trade_done(k == "trade_confirm"))
            return True, "pressed; trade_done follows when the other side is ready"
        if k in ("sit", "stand"):
            if s.world.sitting != (k == "sit"):
                s.send(packets.build_request_action_use(0))
                s.wait_until(lambda: s.world.sitting == (k == "sit"), 3.0)
            return s.world.sitting == (k == "sit"), ""
        if k == "gesture":
            social.gesture(GESTURES[a["name"]])
            return True, ""
        if k == "take_break":
            behind = {d.id for d in self.book.actions}  # what was to come after the break; a new word ends it
            c.pause(float(a["min"]) * 60.0, until=lambda: any(d.id not in behind for d in self.book.actions))
            return True, ""
        if k == "use_item":
            return self._use(a["item_id"])
        if k == "buff_player":
            return self.favour.give(a["player"], self._player(a["player"]), bool(a.get("volunteer")))
        if k == "recommend":
            return self.evaluation.give(a["player"], self._player(a["player"]), str(a.get("reason") or ""))
        if k == "give_fare":
            return self._give_fare(a["player"], int(a["amount"]), str(a.get("town") or ""), d.created)
        if k == "auto_shots":
            c.equipment.auto_shots()
            self._shots_on_at = time.time()
            shot = c.equipment._shot_item()
            return True, f"shot {shot}, {s.item_count(shot) if shot else 0} in the bag"
        if k == "town":
            return self._to_town()
        if k == "resupply":  # to a town and back to this spot: scroll, shop, the way back over the gatekeepers
            spot = Point(*map(int, s.position))
            # no merchant has them: to the players' market, as the step alone does
            if town := c.shots_sold_in() or c.shots_looked_for_in():
                ok = c._do_shots()
                if c.in_town:  # and what a merchant does have
                    c.equipment.supply(1.0, gear=False, **c.supply_market())
                    c.equipment.stock(c.hunt_check.order(party=bool(s.party)))
                back = c.traveller.reach(spot, arrive=300)
                return ok and bool(back), f"shots of players in {town}: {shots_in_bag(s)}, back {'ok' if back else 'failed'}"
            ok, note = self._to_town()
            if not ok:
                return False, note
            c.hunt_check.shots_of_players(time.time(), party=bool(s.party))  # before the merchant's
            done = c.equipment.supply(1.0, gear=False, **c.supply_market())  # the merchant does not get what waits for players
            c.equipment.stock(c.hunt_check.order(party=bool(s.party)))
            shots = self._stock_shots()
            back = c.traveller.reach(spot, arrive=300)
            return bool(back), f"shop {'ok' if done else 'partly'}, shots {shots}, back {'ok' if back else 'failed'}"
        if k == "prepare":
            return self._prepare(bool(a.get("dungeon", False)), float(a.get("minutes", HUNT_MIN)),
                                 bool(a.get("trip", False)))
        if k == "travel":
            if a.get("part"):
                return self._to_clan_hunt(a["place"], str(a["part"]), str(a.get("leader") or ""))
            if a.get("rift"):
                return self._rift({"step": "go"})
            if a.get("raid"):
                return self._to_raid(int(a["raid"]), str(a.get("leader") or ""), bool(a.get("alone", True)))
            return self._travel(a["place"], a.get("level"), str(a.get("leader") or ""), bool(a.get("alone", True)),
                                bool(a.get("elsewhere")))
        if k == "scout":
            ok, note = RaidScout(s, c.traveller, raid_boss(a["raid"]), c.raids.memory if c.raids is not None else None).go()
            return ok, "dead" if not ok and s.world.dead else note
        if k == "raid_news":
            return c.raids is not None and c.raids.heard(a["raid"], a["state"], str(a.get("who") or "")), ""
        if k == "shop":  # in a town: sell the loot, buy potions, shots and scrolls, as the shop step does
            before = s.adena
            if not c.has_shopping(party=bool(s.party)):  # 48 potions in the bag, and it went to the grocer all the same
                return False, "nothing to sell and nothing to buy"
            c.hunt_check.shots_of_players(time.time(), party=bool(s.party))
            done = c.equipment.supply(1.0, gear=False, **c.supply_market())
            return done, f"adena {before} -> {s.adena}, shots {self._stock_shots()}"
        if k == "log_out":
            c.leave_for_the_night()
            self.logout = True
            return True, ""
        if k == "to_market":
            if c.market is None:
                return False, "the market is off for this character"
            ok = c.market.go_to(a.get("town", ""))
            return ok, f"{'at' if ok else 'did not get to'} the market of {a.get('town') or c.market.town or 'a town'}"
        if k == "offline_shop":  # a store left in the game, and out: the end of the session
            if c.market is None:
                return False, "the market is off for this character"
            items = [(i["item_id"], i["count"], i["price"]) for i in a["items"]] if a.get("items") else None
            if not c.leave_offline(a.get("kind", "sell"), items, a.get("title")):
                return False, c.market.shop.refusal or "nothing worth an offline store / not let out"
            self.logout = True
            return True, f"offline {a.get('kind', 'sell')} store: {c.market.shop.listed}"
        if k.startswith("shop_") or k in ("deposit", "dispose_loot", "deal"):
            return self._market(k, a, d.created)
        if k == "signs":
            return self._signs(a)
        if k == "rift":
            return self._rift(a)
        if k in ("clan", "clan_leave"):
            desk = c.clan_desk
            if desk is None:
                return False, "clans are off for this character"
            if k == "clan_leave":
                ok = desk.run("leave", why=str(a.get("reason") or "own"))
            else:
                step, more = a["step"], {}
                if step in ("create", "ally") and a.get("name"):
                    more["name"] = a["name"]
                if step in ("give", "bid", "handed") and a.get("adena"):
                    more["amount" if step == "bid" else "adena"] = int(a["adena"])
                ok = desk.run(step, **more)
            return ok, "" if ok else desk.refusal
        return False, f"unknown action {k}"

    def _prepare(self, dungeon: bool, minutes: float, trip: bool) -> tuple[bool, str]:
        """The bag looked over before the hunt (``trip``: in a town, if it lacks); the note names what is still short."""
        c = self.character
        place = {"dungeon": dungeon, "party": bool(self.session.party), "minutes": minutes}
        if not c.in_town:
            if c.hunt_check.ready(**place):
                return True, "ready"
            if not trip:
                return False, "not in a town"
            ok, note = self._to_town()
            if not ok:
                return False, note
        c.hunt_check.prepare(time.time(), **place, **c.supply_market())
        self._supplies_at = 0.0  # the status shows it at once
        brief = c.hunt_check.brief(**place)
        short = ", ".join(f"{lack['what']} {lack['have']}/{lack['need']}" for lack in brief["lacks"])
        return brief["ready"], "ready" if not short else f"short of {short}"

    def _travel(self, name: str, level: int | None, leader: str = "", alone: bool = True,
                elsewhere: bool = False) -> tuple[bool, str]:
        """
        To the hunting place of that name, by gatekeeper and on foot; past many monsters together with the party
        (:class:`Rally`), behind ``leader`` when that one is there. A place has several spots: each party has its own
        favourite (:func:`..density.spots_for`), ``elsewhere``: another one than here, where others hunt.
        """
        if elsewhere:
            self._leave_the_spot()
        level = level or self.session.char.level
        known = entries_of(self.session.knowledge.hunting_places, level)
        place = find_place(name, known)
        if place is None:
            return False, f"no place {name!r} for this level"
        named = place["place"]
        party, place = self.session.party, None
        members, entries = 1 + (len(party.members) if party is not None else 0), [p for p in known if p["place"] == named]
        while entries and place is None:  # the spot for so many, if feet reach it
            best = place_for(entries, members, level)
            spots = spots_for(best, members, level, leader or str(self.session.conn.character_name)) if members > 1 else [best]
            free = [p for p in spots if not self._is_taken(p)]
            place = next((way for p in free or ([] if elsewhere else spots) if (way := self._with_way(p)) is not None), None)
            entries.remove(best)
        if place is None and elsewhere:
            return False, f"no other spot at {named}"
        if place is None:
            return False, f"{NO_WAY} to {named}"
        return self._together(self._where_it_hunts(leader, place) or place, leader, alone, members)

    def _to_raid(self, npc_id: int, leader: str = "", alone: bool = True) -> tuple[bool, str]:
        """To the spot before a raid boss where the party meets, as to a hunting place."""
        s, boss = self.session, raid_boss(npc_id)
        place = RaidRoad(boss, self.character.traveller.nav.geomap).place(s.char.level)
        if place is None:
            return False, f"{NO_WAY} to {boss.name}"
        return self._together(place, leader, alone, 1 + (len(s.party.members) if s.party is not None else 0))

    def _together(self, place: dict, leader: str, alone: bool, members: int) -> tuple[bool, str]:
        """To ``place``, past many monsters with the others."""
        spot = Point(place["x"], place["y"], place["z"])
        self._went = (place["place"], place["x"], place["y"])
        c = self.character
        rally = Rally(self.session, c.traveller, lambda oid: PartyPlay(self.session, c.fighter, c.fighter.nav).where(oid))
        if leader and rally.beside(leader):  # from one ground to the next on foot, each by itself, they died in sight of each other
            return True, f"{WITH} {leader}"
        rally.from_the_field(place)
        if rally.needed(place):
            met = rally.meet(place, leader, alone)
            if met in ("", NOBODY, AHEAD):
                return False, met or f"did not get to {place['place']}"
            if met == WITH:
                return True, f"{WITH} {leader}"
        ok = self._go_first(rally, place, spot) if members > 1 and not leader else self.character.traveller.reach(spot, arrive=600)
        return bool(ok), f"{'at' if ok else 'did not get to'} {place['place']}"

    def _go_first(self, rally: Rally, place: dict, spot: Point) -> bool:
        """The party's first: by the gatekeeper to the exit, from there on foot no faster than the others come along."""
        exit_ = Point(*map(int, place["exit"])) if place.get("exit") else None
        if exit_ is None:
            return self.character.traveller.reach(spot, arrive=600)
        if self.session.distance(spot.x, spot.y) > exit_.distance(spot.x, spot.y) + AT_EXIT \
                and not self.character.traveller.reach(exit_, arrive=AT_EXIT):
            return False
        return rally.march(spot, healer=False)

    def _leave_the_spot(self) -> None:
        """Remember that where it stands is no spot for its party now."""
        now, (x, y) = time.time(), self.session.position[:2]
        self._taken = (*(t for t in self._taken if t[2] > now), (x, y, now + TAKEN_S))

    def _is_taken(self, spot: dict) -> bool:
        now = time.time()
        return any(until > now and math.hypot(spot["x"] - x, spot["y"] - y) <= TAKEN_NEAR for x, y, until in self._taken)

    def _where_it_hunts(self, leader: str, place: dict) -> dict | None:
        """
        ``place`` with the spot where ``leader`` hunts there already; ``None``: it does not yet, or feet do not reach it.
        2026-12-30: each went to the ground of that name for its own level and the party's size at that moment: who came
        later stood farther than 4000 from the leader in four cases of ten, with another level in six.
        """
        s, c = self.session, self.character
        oid = self._player(leader) if leader and s.party is not None else None
        at = PartyPlay(s, c.fighter, c.fighter.nav).where(oid) if oid is not None else None
        if at is None or c.traveller.in_a_town(at[0], at[1]) or math.hypot(at[0] - place["x"], at[1] - place["y"]) > SAME_PLACE:
            return None
        spot, exit_ = Point(*map(int, at)), place.get("exit")
        if exit_ and math.hypot(at[0] - exit_[0], at[1] - exit_[1]) <= 2 * AT_EXIT:
            return None  # still at the gatekeeper's exit: it waits for the others there
        geomap = getattr(getattr(c.traveller, "nav", None), "geomap", None)
        if geomap is not None and exit_ and geomap.find_path(Point(*map(int, exit_)), spot) is None:
            return None
        return {**place, "x": spot.x, "y": spot.y, "z": spot.z}

    def _to_clan_hunt(self, name: str, part: str, leader: str = "") -> tuple[bool, str]:
        """
        With the clan's party to its hunt: all meet at the gatekeeper's exit, one goes first and waits for who falls behind
        (:meth:`Rally.march`), the others follow it.
        """
        from ..clan.ambition import GROUNDS  # noqa: PLC0415

        c, s = self.character, self.session
        ambition = c.clan_desk.ambition if c.clan_desk is not None else None
        spot = ambition.camp(part) if ambition is not None and part in GROUNDS else None
        if spot is None:
            return False, f"no hunt {part!r} of the clan known"
        self._went = (name, spot.x, spot.y)
        out = GROUNDS[part].exit
        rally = Rally(s, c.traveller, lambda oid: PartyPlay(s, c.fighter, c.fighter.nav).where(oid))
        ahead = s.distance(spot.x, spot.y) + AT_EXIT < out.distance(spot.x, spot.y)
        if leader and (caught := self._catch_up(rally, leader, spot, out)) is not None:
            return caught, f"{WITH} {leader}" if caught else NOBODY
        if not ahead:
            place = {"place": name, "x": spot.x, "y": spot.y, "z": spot.z, "exit": [out.x, out.y, out.z], "way_pack": math.inf}
            met = rally.meet(place, leader, alone=False, half=True)
            if met in ("", NOBODY):
                return False, met or f"did not get to {name}"
            if met == AHEAD or leader and met != WITH:
                return False, NOBODY  # who goes first is not here
        if leader:
            return True, f"{WITH} {leader}"
        ok = rally.march(spot)
        return ok, f"{'at' if ok else 'did not get to'} {name}"

    def _catch_up(self, rally, leader: str, spot: Point, out: Point) -> bool | None:
        """
        After ``leader``, who is on the way from the exit ``out`` to ``spot`` already, farther off than a party is waited
        for; alone only when it is not far. ``None``: it is not on the way, or near enough to be followed.
        2026-12-28: four of eight still stood at the exit when the others were ten thousand ahead.
        """
        s, t, until = self.session, self.character.traveller, time.time() + CATCH_UP_S
        followed = False
        while s.party is not None and s.party.members and not s.world.dead and time.time() < until:
            spots = {(m.get("name") or "").lower(): rally.where(oid) for oid, m in list(s.party.members.items())}
            at = spots.pop(leader.lower(), None)
            far = s.distance(at[0], at[1]) if at else 0.0
            if at is None or far <= CAUGHT_UP or spot.distance(at[0], at[1]) + AT_EXIT >= out.distance(spot.x, spot.y):
                return True if followed else None
            if s.distance(spot.x, spot.y) > out.distance(spot.x, spot.y) + CAUGHT_UP:
                return None  # still in a town: by the gatekeeper first
            if far > ALONE_UP_TO and not any(p and s.distance(p[0], p[1]) <= CAUGHT_UP for p in spots.values()):
                return False if followed else None
            followed = True
            if not t.walk(Point(*map(int, at)), arrive=CAUGHT_UP / 2, timeout=CATCH_STEP_S) and not s.world.dead:
                s.idle(1.0)
        return False if followed else None

    def _with_way(self, place: dict) -> dict | None:
        """
        ``place`` at its first spot that feet reach from the gatekeeper's exit, ``None``: at none. 2026-12-27: two of
        level 40 jumped to the Enchanted Valley five times in nine minutes, its spot lay behind rocks.
        """
        geomap = getattr(getattr(self.character.traveller, "nav", None), "geomap", None)
        if geomap is None or not place.get("exit"):
            return place
        key = _entry(place)
        if key not in self._ways:
            spots = [place, *({**place, **other} for other in place.get("others") or ())]
            self._ways[key] = next((p for p in spots if geomap.find_path(
                Point(*map(int, place["exit"])), Point(p["x"], p["y"], p["z"])) is not None), None)
        return self._ways[key]

    def _places(self) -> list[dict]:
        """
        The hunting places of the character's level and easier ones, for the status (looked up once a level). The ways to them are
        looked for one at a call: that takes up to a second each.
        """
        level = self.session.char.level
        if self._places_of[0] != level or not self._places_of[1]:
            self._places_of = (level, entries_of(self.session.knowledge.hunting_places, level))
            self._ways = {}
        found = self._places_of[1]
        unknown = next((p for p in found if _entry(p) not in self._ways), None)
        if unknown is not None:
            self._with_way(unknown)
        found = [way for p in found if (way := self._ways.get(_entry(p), p)) is not None]
        x, y, _ = self.session.position
        deadly, now = self.character.fighter.deadly, time.time()
        gather = getattr(self.character, "hunter", None) and self.character.hunter.gather

        def ordered(place: dict) -> dict:
            liking = gather.place_liking({int(i): n for i, n in place.get("npcs", {}).items()}) if gather else 1.0
            return {"ordered": round(liking, 2)} if liking > 1.0 else {}

        return [{"place": p["place"], "count": p["count"], "crowd": p.get("crowd", 0), "fierce": p.get("fierce", 0),
                 "way": p.get("way", 0), "pack": p.get("pack", 0), "tough": p.get("tough", 0), "under": p["under"],
                 "distance": round(math.hypot(p["x"] - x, p["y"] - y)),
                 **({"deadly": True} if deadly.avoids(p["x"], p["y"], level, now) else {}),
                 **({"taken": True} if all(map(self._is_taken, (p, *(p.get("spots") or ())))) else {}), **ordered(p)} for p in found]

    def activity(self) -> str:
        """The mode, where and with whom: a player that goes on to another place or another party has something new."""
        mode, went = self.book.mode, self._went
        return f"{mode.kind} {went[0] if went is not None else ''} {(mode.args or {}).get('leader') or ''}".strip()

    def _raid_trip(self) -> dict:
        """The trip to a raid boss under way or just over, for the status."""
        trip = getattr(self.session, "raid", None)
        if trip is None:
            return {}
        return {"raid": {"boss": trip.boss.npc_id, "phase": trip.phase, "why": trip.why, "began": round(trip._began, 1)}}

    def _went_to(self) -> dict | None:
        """The place of the last journey and how far its middle is, for the status."""
        if self._went is None:
            return None
        (name, px, py), (x, y, _) = self._went, self.session.position
        return {"place": name, "distance": round(math.hypot(px - x, py - y))}

    def _supplies(self, now: float) -> dict:
        """What the bag lacks for the hunt, for the status (in a dungeon: by the dungeon's norm)."""
        if now - self._supplies_at >= SUPPLIES_VIEW_S:
            c, town = self.character, self.character.in_town
            supplies = getattr(self.play, "supplies", None)  # the shots a minute as the party's play counted them
            used = supplies.used() if supplies is not None else None
            if used:
                c.hunt_check.rate = supplies.rate(used)
            self._supplies_at, self._supplies_cache = now, {
                "in_town": town, "sold_in": c.shots_sold_in(), "look_in": c.shots_looked_for_in(),
                "asks_for": c.shot_of_players(), **c.hunt_check.brief(
                dungeon=dungeon_at(*self.session.position) is not None, party=bool(self.session.party), in_town=town)}
        return self._supplies_cache

    def _signs(self, a: dict) -> tuple[bool, str]:
        """A step of the Seven Signs (:class:`signs.desk.SignsDesk`); ``join`` with the side and seal asked for."""
        d = self.character.signs
        if d is None:
            return False, "the Seven Signs are off for this character"
        step = a["step"]
        if step == "join" and a.get("cabal"):
            from ..signs.catalog import CABALS

            cabal = {v: k for k, v in CABALS.items()}.get(str(a["cabal"]).lower())
            if cabal is None:
                return False, f"no side {a['cabal']}"
            ok = d.priest.join(cabal, int(a.get("seal") or d.side()[1]))
        elif step in ("look", "join", "contribute", "exchange", "reward", "aa", "hunt", "mammon"):
            ok = d.run(step, until=self._new_command, timeout=60.0 * float(a.get("minutes", 10)))
        else:
            return False, f"no Seven Signs step {step}"
        return ok, d.cycle.describe() + ("" if ok else f"; {d.refusal or d.priest.refusal or d.dungeons.refusal}")

    def _rift(self, a: dict) -> tuple[bool, str]:
        """One step of the way to the Dimensional Rift, through it or back (:class:`rift.gate.RiftGate`)."""
        gate, step = self.character.rift, a["step"]
        if gate is None:
            return False, "the Rift is off for this character"
        if step == "enter":
            tier = a.get("tier") or getattr(gate.book.tier(self.session.char.level), "number", None)
            if tier is None:
                return False, "no part of the Rift suits this level"
            ok = gate.enter(int(tier))
        elif step in RIFT_STEPS:
            ok = getattr(gate, RIFT_STEPS[step])()
        else:
            return False, f"no step {step} of the Rift"
        return ok, f"at {self.session.position}" if ok else gate.refusal

    def _market(self, k: str, a: dict, created: float = 0.0) -> tuple[bool, str]:
        """The market's actions: the own store, someone's store, the warehouse."""
        m, s = self.character.market, self.session
        if m is None:
            return False, "the market is off for this character"
        if k == "shop_open":
            before = s.adena
            stop = self._new_command
            if a["kind"] == "buy":
                wanted = [(i["item_id"], i["count"], i["price"]) for i in a["items"]]
                ok = m.market_buy(wanted, float(a.get("minutes", 20)), stop, a.get("title"))
            else:
                items = [(i["item_id"], i["count"], i["price"]) for i in a["items"]] if a.get("items") else None
                if items is None:
                    m.plan(write=True)
                ok = m.market_sell(float(a.get("minutes", 20)), stop, items, a.get("title"))
            deals = m.shop.sales(m.shop.opened_at) if ok else []
            return ok, (f"{len(deals)} deals, adena {before} -> {s.adena}" if ok else m.shop.refusal or "no store")
        if k == "shop_craft":
            if m.service is None:
                return False, "it is no crafter"
            if a.get("item_id") and a.get("fee"):
                m.service.promise(a["item_id"], a["fee"])
            m.close_stores()
            ok = m.serve(self._new_command, float(a.get("minutes", 15)))
            return ok, f"{len(m.craft_shop.jobs(created))} jobs" if ok else m.craft_shop.refusal or "nothing to offer"
        if k == "shop_close":
            return m.close_stores(), ""
        if k == "shop_browse":
            looked = m.browse(a.get("kind"))
            return True, f"{looked} stores looked into"
        if k == "shop_buy":
            got = m.buy_from(a["seller"], a["item_id"], int(a.get("count", 1)), a.get("max_price"))
            return got > 0, f"bought {got}"
        if k == "shop_sell_to":
            count = int(a.get("count", s.item_count(a["item_id"])))
            sold = m.sell_to(a["buyer"], a["item_id"], count, a.get("min_price"))
            return sold > 0, f"sold {sold}"
        if k == "dispose_loot":
            return self._dispose_loot(m, a)
        if k == "deal":  # agreed in the chat: window to window, its side looked into before OK
            player = a["player"]
            give = {int(i["item_id"]): int(i["count"]) for i in a.get("give") or []}
            take = {int(i["item_id"]): int(i["count"]) for i in a.get("take") or []}

            def say(to: str, text: str) -> None:
                self.chatter.say("whisper", text, to=to)

            def spoke(since: float) -> bool:
                return any(line["name"] == player and line["time"] >= since and not line["own"] for line in s.chat)

            agreed = created - 60.0  # the word may have come while its own was still typed

            def off() -> bool:
                return any(line["name"] == player and line["channel"] == "whisper" and not line["own"]
                           and line["time"] >= agreed and OFF.search(str(line["text"])) for line in list(s.chat))

            town = str(a.get("town") or "")

            def heard() -> Landmark | None:
                """The place the partner has named last."""
                lines = [line["text"] for line in list(s.chat) if line["name"] == player and line["channel"] == "whisper"
                         and not line["own"] and line["time"] >= agreed]
                return next((m for text in reversed(lines)
                             if (m := landmark_in(str(text), town or nearest_market(*s.position[:2])[0]))), None)

            self._dealing = True
            try:
                result = m.deal(self.social, player, give, take, say, spoke, float(a.get("wait_s", 120)), off,
                                landmark_in(str(a.get("place") or ""), town), town, heard)
            finally:
                self._dealing = False
            self.feed.emit("deal_done", player=player, give=a.get("give") or [], take=a.get("take") or [],
                           **result.line())
            return result.status == "done", result.status + (f" ({result.note})" if result.note else "")
        if k == "deposit":
            if "item_ids" not in a:
                m.plan(write=True)
            stored = m.deposit(set(a["item_ids"]) if "item_ids" in a else None)
            return bool(stored), f"stored {stored}"
        return False, f"unknown action {k}"

    def _stock_shots(self) -> int:
        """Buy shots up to ``ss_buy_target`` (keeping ``adena_reserve``) at the town's grocer; how many there are."""
        from ..equipment import LESSER_HEALING_POTION

        s, eq, t = self.session, self.character.equipment, self.tuning
        shot = eq._shot_item()
        if not shot:
            return 0
        price = max(int(s.knowledge.item_price(shot) * 1.2), 1)  # with the tax
        count = min(int(t["ss_buy_target"]) - s.item_count(shot), int(max(s.adena - t["adena_reserve"], 0) // price))
        if self.character.market is not None and count >= 50:
            count -= self.character._shots_of_players(shot, count)
        grocer = eq.traveller.merchant(LESSER_HEALING_POTION) if eq.has_merchant(shot) else None
        if count >= 50 and grocer is not None:
            eq.trader.buy(grocer, {shot: count})
        return s.item_count(shot)

    def _shots_packet(self, body: bytes, now: float) -> None:
        """Note the character's own hits that carried no soulshot."""
        if body[0] != G.ATTACK:
            return
        attack = packets.parse_attack(body)
        if attack and attack["attacker_id"] == self.session.char.object_id:
            if any(not flags & HIT_SOULSHOT for _, _, flags in attack["hits"]):
                self._unshot_hits.append(now)

    def _watch_shots(self, now: float) -> None:
        """Hits without a soulshot while the bag has them: the server stopped the automatic shots; turn them on."""
        if not self._shots_listening:
            self._shots_listening, self._unshot_hits = True, []
            self.session.listeners.append(self._shots_packet)
        self._unshot_hits[:] = [t for t in self._unshot_hits if now - t < SHOTS_WINDOW_S]
        if len(self._unshot_hits) < SHOTS_UNSHOT_HITS or now - self._shots_on_at < SHOTS_AGAIN_S:
            return
        shot = self.character.equipment._shot_item()
        # a mage's hits never carry a soulshot: 2027-01-01 105 of them turned the shots on 1508 times in three hours
        if not shot or is_mage(self.session.char.class_id) or self.session.item_count(shot) < SHOTS_A_HIT:
            return
        self._shots_on_at = now
        self._unshot_hits.clear()
        self.character.equipment.auto_shots()
        self.feed.emit("shots_on", item_id=shot, left=self.session.item_count(shot))
        log.info("Hits without soulshots, %d in the bag: automatic shots on again", self.session.item_count(shot))

    def _give_fare(self, player: str, amount: int, town: str, created: float) -> tuple[bool, str]:
        """Adena for a teleport to a player near, to one of the party, or to one who waits by the gatekeeper of ``town``."""
        c, s = self.character, self.session
        party = s.party.members if s.party else {}
        oid = next((o for o, m in party.items() if (m.get("name") or "").lower() == player.lower()), None)
        self._dealing = True
        try:
            return self.fare_gift.give(self.social, player, amount, PartyPlay(s, c.fighter, c.fighter.nav).where(oid), town,
                                       since=created)
        finally:
            self._dealing = False

    def _to_town(self) -> tuple[bool, str]:
        """
        To the nearest town with a Scroll of Escape, without one on foot; who is in one stays there. It waits for the
        20 s cast: the server lets nobody walk meanwhile, and the next step (a store to look at, the way to the hunt)
        stood still through it and then found itself somewhere else.
        """
        c = self.character
        if c.in_town:
            return True, "in the town already"
        if not self.session.items_of(SCROLL_OF_ESCAPE) and self.session.position[2] < NO_WAY_BACK_Z:
            return False, "no scroll, and no way back into the dungeon"
        ok = c.traveller.go_home()
        return ok, f"at {self.session.position}" if ok else "did not get to a town"

    def _use(self, item_id: int) -> tuple[bool, str]:
        s = self.session
        items = s.items_of(item_id)
        if not items:
            return False, "no such item"
        s.send(packets.build_use_item(items[0]["object_id"]))
        s.idle(1.0)
        return True, ""

    # ------------------------------------------------------------------
    # The status
    # ------------------------------------------------------------------

    def status(self) -> dict:
        c, s = self.character, self.session
        char, now = s.char, time.time()
        x, y, z = s.position
        party = []
        own = s.own_windows
        if s.party:
            for oid, m in s.party.members.items():
                if (m.get("name") or "").lower() in own:
                    continue  # its own windows: not people (``companions``)
                spot = PartyPlay(s, c.fighter, c.fighter.nav).where(oid)
                target = s.player_targets.get(oid)
                party.append({"name": m.get("name"), "class_id": m.get("class_id"), "level": m.get("level"),
                              "hp": _pct(m.get("cur_hp"), m.get("max_hp")), "mp": _pct(m.get("cur_mp"), m.get("max_mp")),
                              "distance": round(math.hypot(spot[0] - x, spot[1] - y)) if spot else None,
                              "in_town": bool(spot) and c.traveller.in_a_town(spot[0], spot[1]),
                              "leader": oid == s.party.leader_id, "sits": oid in s.players_sitting,
                              "target": self._describe(target[0]) if target and now - target[1] < 60 else None})
        players = []
        for oid, (px, py) in s.players.items():
            info = s.player_info.get(oid) or {}
            if (info.get("name") or "").lower() in own:
                continue
            players.append({"name": info.get("name"), "base_class": info.get("base_class"),
                            "clan": bool(info.get("clan_id")),
                            "distance": round(math.hypot(px - x, py - y))})
        monsters = sorted(({"name": e.get("name"), "level": e.get("level"), "distance": round(math.hypot(e["x"] - x, e["y"] - y)),
                            "hp": _pct(e.get("cur_hp"), e.get("max_hp")) if e.get("max_hp") else None,
                            "attacks_me": e.get("attacking_me_until", 0) > now}
                           for e in list(s.char.radar.entries.values()) + list(s.world._ignored_entries.values())
                           if abs(e.get("z", z) - z) <= 250),
                          key=lambda m: m["distance"])[:8]
        items = {"healing_potions": sum(s.item_count(i) for i in (1060, 1061, 1539)),
                 "soulshot_d": s.item_count(1463), "spiritshot_d": s.item_count(2510),
                 "blessed_spiritshot_d": s.item_count(3948), "mana_potions": s.item_count(728),
                 "shots": shots_in_bag(s),  # what the weapon in hand can use, of any grade and kind
                 "scroll_of_escape": s.item_count(SCROLL_OF_ESCAPE),
                 # by id, for a request in the chat ("випий банку на хасту"): the society picks the one to drink
                 "potions": {str(i): n for i in POTIONS_SHOWN if (n := s.item_count(i))}}
        persona, mood = c.persona, c.mood
        return {
            "buffs": self._buffs(now), "recs": self.evaluation.status(),
            "time": now, "account": c.account, "agent": c.agent, "name": s.conn.character_name, "class_id": char.class_id,
            "level": char.level, "hp": [int(char.cur_hp), int(char.max_hp)], "mp": [int(char.cur_mp), int(char.max_mp)],
            "cp": [int(getattr(char, "cur_cp", 0)), int(getattr(char, "max_cp", 0))], "adena": s.adena, "items": items,
            **({"raids": raids} if c.raids is not None and (raids := c.raids.status()) else {}),
            **self._raid_trip(),
            **({"rift": rift} if getattr(c, "rift_wish", None) is not None and (rift := c.rift_wish.status()) else {}),
            "supplies": self._supplies(now), "places": self._places(),
            "went": self._went_to(),
            # another party was here first: whoever leads the fight takes its own elsewhere
            "spot_held": self.play is not None and self.play.way == "lead" and not self.play.in_rooms
            and self.play.strangers.hold_the_spot(now),
            "position": [x, y, z], "area": c.traveller.here.name, "dead": s.world.dead, "sitting": s.world.sitting,
            "target": self._describe(s.world.target_id), "party": party,
            "companions": self.companions() if self.companions is not None else [],
            "party_leader": None if not s.party or not party else ("me" if s.party.leader_id == char.object_id else next(
                (m["name"] for m in party if m["leader"]), None)),
            **self._clan_status(),
            "invited_by": self.social.invited_by, "trade": None if s.trade is None else {
                "partner": (s.player_info.get(s.trade.partner_id) or {}).get("name"), "own": s.trade.own,
                "other": s.trade.other, "own_ok": s.trade.own_ok, "other_ok": s.trade.other_ok},
            "players": sorted(players, key=lambda p: p["distance"])[:8], "monsters": monsters,
            "store": self._store(), "offline_back": c.market.offline.returned if c.market else None,
            "market": self._market_view(now),
            "shops": [{"name": shop.get("name"), "kind": shop["kind"], "title": shop.get("title"),
                       "distance": shop["distance"]} for shop in (c.market.browser.shops_near()[:8] if c.market else [])],
            "class_quest": c.class_quest_calls(),
            "step": list(c._step), "play": self.play.note if self.play else "",
            "rooms": c.fighter.rooms.brief(),
            "options": [[list(o.step), round(o.score, 2)] for o in self.options[:5]],
            "directives": [d.brief() for d in self.book.active()],
            "closed": [d.brief() for d in self.book.closed[-5:]],
            "chat": [{"t": round(line["time"]), "ch": line["channel"], "name": line["name"], "text": line["text"],
                      "own": line["own"]} for line in list(s.chat)[-10:]],
            **({"aims": aims} if (aims := c.leanings()) else {}),
            **({"needs_fare": fare} if (fare := self.fare_need.brief(now)) else {}),
            "persona": {**persona.traits, **persona.motives},
            **({"pet": pet} if (pet := c.pet_brief()) else {}),
            "mood": {"tilt": round(mood.tilt, 2), "boredom": round(mood.boredom, 2), "fatigue": round(mood.fatigue, 2)},
        }

    def _new_command(self) -> bool:
        """A command of the mind waits (the stand-in's own actions, ids ``d...``, do not end a store's sitting)."""
        return any(not d.id.startswith("d") for d in self.book.actions)

    def _dispose_loot(self, m, a: dict) -> tuple[bool, str]:
        """Every batch of the bag its own way, as the character decides (LootDisposition)."""
        from ..equipment import KEEP

        s, before = self.session, self.session.adena
        if m.browser.shops_near("buy"):
            m.browse("buy")
        decisions = m.plan(write=True)
        paths = {}
        for d in decisions:
            paths[d.path] = paths.get(d.path, 0) + 1
        notes = [f"plan {paths}"]
        if m.chosen("sell_to_buyshop"):
            notes.append(f"buy stores paid {m.sell_to_buyshops()}")
        if m.chosen("keep"):
            notes.append(f"stored {m.deposit()}")
        if m.chosen("npc_sell"):
            notes.append(f"merchant paid {m.npc_sell(KEEP | self.character.equipment.not_for_sale())}")
        if a.get("store") and m.chosen("market_sell"):
            stop = self._new_command
            notes.append(f"store {'sat' if m.market_sell(float(a.get('minutes', 20)), stop) else m.shop.refusal}")
        return bool(decisions), "; ".join(notes) + f"; adena {before} -> {s.adena}"

    #: the adena at the last look (of the class: a mind reloaded in place has it as well)
    _market_adena: int | None = None

    def _market_view(self, now: float) -> dict | None:
        """
        What it would sell and buy at its own prices (the society's trade talk reads it), every 30 s; on a market
        after every purchase and sale too: what the merchant took must not be haggled over any more.
        """
        c = self.character
        if c.market is None:
            return None
        adena = self.session.adena
        if now - self._market_at >= MARKET_VIEW_S or c.market.on_market and adena != self._market_adena:
            self._market_adena = adena
            shot = c.equipment._shot_item()
            lacks = c.hunt_check.from_players(party=bool(self.session.party))
            self._market_at, self._market_cache = now, {
                "town": c.market.town, "on_market": c.market.on_market,
                "goods": c.market.goods(), "wares": round(c.market.craft.wares(), 2) if c.market.craft is not None else 0.0,
                "crafts": c.market.crafts() if c.cfg.craft_service else [], "craft_open": c.market.craft_shop.is_open,
                "seeks": c.market.seeks(), "missed": c.market.missed,
                "work": c.market.craft is not None and c.market.craft.busy(c.market.on_market),
                "sought": c.workday is not None and c.workday.calls(),
                "wants": c.market.wants(shot, int(self.tuning["ss_buy_target"]), c.persona.economy, lacks)}
        return self._market_cache

    def _store(self) -> dict | None:
        """The character's own store while it is open."""
        m = self.character.market
        if m is not None and m.craft_shop.is_open:
            return {"kind": "craft", "title": self.session.own_store_title, "items": m.craft_shop.listed,
                    "deals": m.craft_shop.jobs(m.craft_shop.opened_at)}
        if m is None or m.shop.kind is None:
            return None
        return {"kind": m.shop.kind, "title": self.session.own_store_title, "items": m.shop.listed,
                "deals": m.shop.sales(m.shop.opened_at)}

    def _describe(self, object_id: int | None) -> str | None:
        if not object_id:
            return None
        s = self.session
        e = s.char.radar.entries.get(object_id) or s.world._ignored_entries.get(object_id)
        if e:
            return f"{e.get('name')} L{e.get('level')}"
        if object_id == s.char.object_id:
            return "me"
        info = s.player_info.get(object_id) or {}
        npc = s.npcs.get(object_id)
        return info.get("name") or (f"npc {npc.npc_id}" if npc else str(object_id))

    def close(self) -> None:
        self.feed.emit("agent_stopped")
        self.port.write_events([e.line() for e in self.feed.take()])
        self.port.close()


def _pct(cur, top) -> int | None:
    return None if not top else round(100 * float(cur or 0) / float(top))

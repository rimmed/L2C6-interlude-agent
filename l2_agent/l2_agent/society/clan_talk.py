"""
How one agent talks about clans (:class:`ClanTalk`), as a player does: it reads the clans' ads in the open chat,
asks to be taken, answers an invitation by its nature and by what it thinks of the clan and of the one who invites;
in a clan it says hello, welcomes the new ones and says goodbye when it has had enough; with the right to invite it
writes the clan's ad, answers the requests, calls its friends and invites whoever it promised a place as soon as it
sees them; as the leader it gives the ranks and lets go who is gone for long.

It knows of the others only what they wrote and what the game shows it. Real players are answered, invited and asked
exactly as agents are. :meth:`ClanTalk.step` gives the lines (:class:`~.party_finder.Say`) and the mind's commands;
the society sends them.
"""

from __future__ import annotations

import itertools
import math
import os
import random
import re
from dataclasses import dataclass

from l2_client import packets

from ..clan.charter import ClanCharter
from ..clan.choice import FRIEND_FROM, ClanChoice
from ..clan.growth import ADENA, WAREHOUSE_LEVEL, ClanDuty
from ..clan.growth import CALL_EVERY_S as NEED_EVERY_S
from ..clan.leader import ACADEMY, MEMBER, REFUSES_BELOW, ClanLeader
from ..clan.leaning import SEEKER, SOLO, ClanLeaning
from ..clan.memory import ClanMemory
from ..clan.muster import LATER, MUSTER
from ..clan.ambition import GIANTS_PART, GROUNDS, HUNTER_LEVEL, PART_MONSTERS, still_needed
from ..clan.ambition import QUEST as AMBITION_QUEST
from ..clan.proof import (ANEW, BLOOD, BOXES_PART, DELIVER, HELPER_LEVEL, HERB_LEVELS, HERBS, KALIS_FIRST, POISONED, SHAMAN_LEVELS, SHAMAN_NAMES,
                          START, SYMBOL, SYMBOL_PART, WAIT_SYMBOLS)
from ..clan.proof import QUEST as PROOF_QUEST
from ..clan.recruit import AD, ASK, EGGS_OF, NO, OFFER, SEEK, YES, Recruiter, amount_words, read, put_words, read_hand, read_level, read_need, read_put, read_quest
from ..clan.state import ClanMember, ClanState
from ..market.places import nearest_market, town_in
from ..roles import party_role
from .party_contract import ROLE_WORDS
from .party_finder import Say
from .router import skeleton

#: the clan's ad at most this often (a keen recruiter), up to three times as rarely (a lazy one)
AD_EVERY_S = 1500.0
#: "шукаю клан" at most this often
SEEK_EVERY_S = 2400.0
#: an answer to a request or a call is waited for so long
ANSWER_S = 180.0
#: a place promised is kept for so long; an invitation is sent again after this, at most so many times
PROMISE_S, INVITE_EVERY_S, INVITES = 2 * 86400.0, 45.0, 3
#: the server has one invitation open at a time, for 15 s: the next player is invited after it
INVITE_GAP_S = 17.0
#: the words of the promise go out before the invitation (a player types them first)
PROMISE_SAID_S = 10.0
#: the server lets an invitation lie for about 15 s: the answer is given before
ANSWER_WITHIN_S = (2.5, 8.0)
#: the same player is not called into the clan again for so long
CALL_AGAIN_S = 3 * 86400.0
#: one call of a friend, one rank, one expulsion at most this often
CALL_EVERY_S, RANK_EVERY_S, EXPEL_EVERY_S = 900.0, 600.0, 3600.0
#: a recruiter in a town speaks to a stranger without a clan at most this often (a keen one), three times rarer a lazy one
STRANGER_EVERY_S = 300.0
#: a test run beside others: only these players are called and invited (``L2_CLAN_ONLY``, names by comma; empty: all)
ONLY = frozenset(name for name in os.environ.get("L2_CLAN_ONLY", "").split(",") if name)
#: the leader of an alliance invites a clan at most this often, the same one again after so long
ALLY_EVERY_S, ALLY_AGAIN_S = 600.0, 6 * 3600.0
#: the wish to leave is weighed this often
LEAVE_WEIGH_S = 600.0
#: a player standing in a market town is "there" within this distance of its market
IN_TOWN = 6000.0
#: a status older than this tells nothing
FRESH_S = 60.0


#: a gift older than this is no news for the clan's chat (a restart)
GIFT_NEWS_S = 90.0
#: after somebody has joined the leader says again what the clan needs, this much later
TELLS_NEW_S = (240.0, 900.0)
#: the clan's quest: the leader calls for the symbols and names the herbs at most this often
Q_SYMBOLS_EVERY_S, Q_HERBS_EVERY_S = 600.0, 900.0
#: that the quest begins anew is news for so long
Q_ANEW_S = 900.0
#: with all three herbs found the leader calls to Athrea so often
Q_BOXES_EVERY_S = 300.0
Q_HUNT_EVERY_S = 1500.0
#: ... and calls its clan to the muster, until they set out
Q_MUSTER_EVERY_S = 420.0
#: that a member cannot do its part is news for so long
STUCK_NEWS_S = 600.0
#: the leader tells its company where it hunts: when it is so far from where it said last, so often at most; and again
#: after so long
HERE_MOVED, HERE_EVERY_S, HERE_AGAIN_S = 2000.0, 120.0, 780.0
#: so many members are thought of for the three herbs
ABLE_MOST = 7
#: a thing of the quest is handed to the leader from this near, and tried again after so long
HAND_RANGE, HAND_EVERY_S = 140.0, 40.0
#: adena for the first level goes to a leader in sight (the character walks up to it), and is offered this often
ADENA_ITEM, HAND_ADENA_RANGE, HAND_ADENA_EVERY_S = 57, 1200.0, 120.0
#: ... and after a trade that did not open so soon again
HAND_ADENA_AGAIN_S = 45.0
#: a member in a town asks a leader it does not see where to hand it over, this often; the leader waits on the market so
#: long (minutes), and a member's question is good for so long
HAND_ASK_EVERY_S, HAND_WAITS_MIN, HAND_ASKED_S = 1500.0, 5.0, 1200.0
#: ... and the member that came stands on the market so long (minutes; the trade ends the wait of both)
MEETS_MIN = 1.0
#: the things a clan's level takes, as the leader names them
ITEM_NAMES = {1419: "Blood Mark"}


@dataclass
class Waiting:
    """
    A whisper the agent waits an answer to: ``what`` it asked (``ask``: to be taken, ``offer``: it called, ``level``:
    of what level the one is that said yes).
    """

    what: str
    until: float
    clan: str = ""


class ClanTalk:
    """The clan side of one agent's talk."""

    def __init__(self, persona, rng: random.Random | None = None, memory: ClanMemory | None = None):
        self.persona = persona
        self.rng = rng or random.Random()
        self.leaning = ClanLeaning.of(persona)
        self._lifts = (0.0, 0.0)
        self.memory = memory or ClanMemory(getattr(persona, "name", "") or "agent")
        self.choice = ClanChoice(self.leaning, self.memory, self.rng)
        self.leader = ClanLeader(self.leaning, self.memory, rng=self.rng)
        self.duty = ClanDuty(self.leaning, self.rng)
        self.words = Recruiter(self.rng)
        #: the leader: the needs it called the clan for, (kind, level, item) -> when it does again
        self._needed: dict[tuple, float] = {}
        #: the leader: who has told it that the statue had no symbol of it; when it spoke of the quest last
        self._no_symbol: set[str] = set()
        #: who has brought something for the clan's quest and is not thanked yet (:mod:`.recommend`)
        self.helped: list[str] = []
        #: ... and where it said last that it hunts: x, y, when
        self._here = (0.0, 0.0, 0.0)
        self._quest_said: dict[str, float] = {}
        #: ... the part of the quest it called the clan together for
        self._mustered = ""
        #: ... whom it sent to which shaman, who has the herb already, and who could not get it
        self._herbs: dict[str, int] = {}
        #: ... and who else that gave a symbol goes for a herb still missing
        self._spares: dict[str, int] = {}
        self._have: dict[str, int] = {}
        self._refused: set[tuple[str, int]] = set()
        #: a healer has heard the call to the statue once
        self._statue_heard = False
        #: the stage of the clan's quest at the last look: with a new poison the herbs are looked for anew
        self._stage = ""
        #: a member: the herb it spoke of last, and when the part was closed that it could not do
        self._herb_told, self._closed_at = 0, 0.0
        #: a member: the thing it hands to the leader in the trade it has opened (0: none), and when it tried last
        self._handing, self._handed_at = 0, 0.0
        #: adena of the trade that is being opened with the leader (the clan's first level), and when it was offered
        self._handing_adena, self._adena_at = 0, 0.0
        #: ... and what lies in the window until both have pressed OK
        self._handed_adena = 0
        #: a member: when it asked the leader where it is; the leader: who asked, until when, and since when it waits
        self._where_at = 0.0
        self._givers: dict[str, float] = {}
        self._waits_at = 0.0
        self._anew_at = 0.0
        #: a member: the gift to the warehouse it spoke of last
        self._gift_at = 0.0
        #: the leader of an alliance: when it invited a clan last, and each clan
        self._ally_at, self._allies_asked = 0.0, {}
        self._status: dict = {}
        self._attitude = lambda name: 0.0
        self.waiting: dict[str, Waiting] = {}
        #: players promised a place: name -> [unit, until, invitations sent, when the last]
        self.promised: dict[str, list] = {}
        #: invitations it expects (it asked, or said yes to a call): the inviter or the clan -> until
        self.expected: dict[str, float] = {}
        #: an invitation to answer: (inviter, clan, when)
        self.invite: tuple[str, str, float] | None = None
        self.ally: tuple[str, float] | None = None
        self.called: dict[str, float] = {}
        self.first_seen: dict[str, float] = {}
        self._out: list = []
        self._invited_at = 0.0
        #: a member: the level its clan takes from, as heard in the clan's ad (0: not heard, so it writes none)
        self._ad_level = 0
        self._ad_at = self._seek_at = self._call_at = self._rank_at = self._expel_at = self._weighed_at = 0.0
        self._left = False

    # ------------------------------------------------------------------
    # What it knows
    # ------------------------------------------------------------------

    def told(self, status: dict, attitude=None) -> None:
        """The agent's status (the mind writes it) and its attitude to a player by name."""
        self._status = status
        if attitude is not None:
            self._attitude = attitude
        aims = status.get("aims") or {}
        self._lean(float(aims.get("clan") or 0.0), float(aims.get("lead") or 0.0))
        me = status.get("clan_self") or {}
        clan = status.get("clan") or {}
        # the waiting times and the clan are the character's to know: its side keeps them
        self.memory.join_after = 0.0 if me.get("can_join", True) else float("inf")
        if clan.get("name"):
            if self.memory.current.get("clan") != clan["name"]:
                self.memory.current = {"clan": clan["name"], "joined": float(me.get("since") or status.get("time") or 0.0)}
                self._left = False
        else:
            self.memory.current = {}
        if me.get("charter"):
            self.leader.charter = ClanCharter.load(me["charter"])
        if "recruits" in me:
            self.leader.steered["recruit"] = bool(me["recruits"])

    def _lean(self, clan: float, lead: float) -> None:
        """What the player wants of the game now (``l2_agent.aims``) moves its leaning."""
        if (clan, lead) != self._lifts:
            self._lifts = (clan, lead)
            self.leaning = self.choice.leaning = self.leader.leaning = ClanLeaning.of(self.persona).lifted(clan, lead)

    @property
    def name(self) -> str:
        return str(self._status.get("name") or "")

    @property
    def me(self) -> dict:
        return self._status.get("clan_self") or {}

    @property
    def clan(self) -> dict:
        return self._status.get("clan") or {}

    @property
    def busy(self) -> bool:
        """It waits for an answer about a clan: the planner leaves the clan talk alone."""
        return bool(self.waiting) or self.invite is not None

    def _fresh(self, now: float) -> bool:
        return bool(self.name) and now - float(self._status.get("time") or 0.0) <= FRESH_S

    def _near(self) -> dict[str, dict]:
        return {str(p.get("name")): p for p in self._status.get("players") or [] if p.get("name")}

    def _town(self) -> str:
        """The market town the agent stands in ("" in the wilds)."""
        position = self._status.get("position")
        if not position:
            return ""
        name, _, away = nearest_market(position[0], position[1])
        return name if away <= IN_TOWN else ""

    def _free(self) -> bool:
        return not self._status.get("party") and not self._status.get("dead") \
            and (self._status.get("play") or "") != "fight"

    def _own_words(self) -> dict:
        role = party_role(int(self._status.get("class_id") or 0))
        return {"level": int(self._status.get("level") or 0), "role": ROLE_WORDS.get(role, "дд")}

    def _say(self, channel: str, text: str, to: str = "", then: tuple = (), kind: str = "clan_talk") -> None:
        self._out.append(Say(channel, text, to, then, kind))

    def _command(self, kind: str, why: str, **args) -> dict:
        return {"kind": kind, "args": args, "why": why}

    # ------------------------------------------------------------------
    # What happens
    # ------------------------------------------------------------------

    def event(self, e: dict, now: float) -> bool:
        """An event of the agent; ``True``: a chat line it has taken care of, nobody else answers it."""
        kind = e.get("kind")
        if kind == "chat":
            return not e.get("own") and self._line(str(e.get("channel") or ""), str(e.get("name") or ""),
                                                  str(e.get("text") or ""), now)
        if kind == "clan_invite":
            self.invite = (str(e.get("name") or ""), str(e.get("clan") or ""),
                           now + min(self.rng.uniform(*ANSWER_WITHIN_S), self.persona.answers_in(self.rng) + 2.0))
        elif kind == "ally_invite":
            self.ally = (str(e.get("name") or ""), now + self.rng.uniform(*ANSWER_WITHIN_S))
        elif kind == "clan_joined":
            self.expected.clear()
            self.waiting.clear()
            if e.get("leader") != self.name:
                self._say("clan", self.words.line("hello"))
        elif kind == "clan_changed":
            if e.get("joined") and self.me.get("leader"):  # the new one has not heard what the clan saves for
                again = now + self.rng.uniform(*TELLS_NEW_S)
                self._needed = {need: min(at, again) for need, at in self._needed.items()}
            for joined in e.get("joined") or []:
                self.promised.pop(joined, None)
                self.first_seen.setdefault(joined, now)
                if joined != self.name and self.rng.random() < 0.25 + 0.5 * self._trait("extraversion"):
                    self._say("clan", self.words.line("welcome", name=joined))
        elif kind == "clan_member_online":
            if self._attitude(str(e.get("name"))) >= FRIEND_FROM and self.rng.random() < 0.6:
                self._say("clan", self.words.line("back", name=e.get("name")))
        elif kind == "directive_failed" and e.get("what") == "trade_open" and self._handing_adena:
            self._handing_adena = 0  # it was not reached, or did not answer: soon again
            self._adena_at = now - HAND_ADENA_EVERY_S + HAND_ADENA_AGAIN_S
            self._where_at = min(self._where_at, now - HAND_ASK_EVERY_S + HAND_WAITS_MIN * 60.0)  # nor is the next question far
        elif kind == "trade_changed" and self.me.get("leader") and any(i.get("item_id") == SYMBOL for i in e.get("other") or []):
            self._brought(str(e.get("player") or ""))
        elif kind == "trade_changed" and self._handing_adena and not e.get("own") and self._with_leader(e):
            adena, self._handing_adena = self._handing_adena, 0  # the leader took the trade: the adena goes in, and OK
            self._handed_adena = adena
            self._out += [self._command("trade_add", "adena for the clan's first level", item_id=ADENA_ITEM, count=adena),
                          self._command("trade_confirm", "handed to the leader")]
        elif kind == "trade_done" and self._handed_adena:
            adena, self._handed_adena = self._handed_adena, 0
            self._adena_at = now  # the status tells of the gift a little later: not the same once more meanwhile
            if e.get("done"):  # both pressed OK: a gift only now
                self._out.append({"kind": "clan", "args": {"step": "handed", "adena": adena}, "why": "gave it to the leader"})
        elif kind == "trade_changed" and self._handing and not e.get("own") and self._with_leader(e):
            item, self._handing = self._handing, 0  # the leader took the trade: the thing goes in, and OK
            self._out += [self._command("trade_add", "the thing of the clan's quest", item_id=item, count=1),
                          self._command("trade_confirm", "handed to the leader")]
        elif kind == "clan_level_up" and self.me.get("leader"):
            self._say("clan", self.words.line("level_up", level=e.get("level")))
        elif kind == "agent_started" and self.clan and e.get("name") in (None, "", self.name) and self.rng.random() < 0.3 + 0.5 * self._trait("extraversion"):
            self._say("clan", self.words.line("online"))
        return False

    def _with_leader(self, trade: dict) -> bool:
        """A trade window with the clan's leader: what is meant for the clan goes into no other one."""
        return str(trade.get("player") or "").lower() == str(self.clan.get("leader") or "").lower()

    def _trait(self, name: str) -> float:
        return float(getattr(self.persona, "traits", {}).get(name, 0.5))

    def _line(self, channel: str, speaker: str, text: str, now: float) -> bool:
        if not speaker or speaker == self.name:
            return False
        waited = self.waiting.get(speaker)
        if waited is not None and now > waited.until:
            del self.waiting[speaker]
            waited = None
        if channel == "whisper":
            if self._hand_line(speaker, text, now):
                return True
            if waited is not None and waited.what == "level" and read_level(text):
                del self.waiting[speaker]
                return self._asked(speaker, read_level(text), now)
            said = read(text, whisper=True, answer=waited is not None)
            if said is None:
                return False
            if waited is not None and said.kind in (YES, NO):
                del self.waiting[speaker]
                return self._answered(speaker, waited, said.kind == YES, now, text, said.level)
            if said.kind == ASK:
                return self._asked(speaker, said.level, now)
            if said.kind == OFFER:
                return self._offered(speaker, said.clan, now)
            return False
        if channel == "clan":
            return self._clan_line(speaker, text, now)
        if channel not in ("all", "shout", "trade"):
            return False
        said = read(text)
        if said is None:
            return False
        if said.kind == AD:
            if self.clan and said.clan.lower() == str(self.clan.get("name") or "").lower():
                self._ad_at = now  # a clanmate has just called: not twice in a row
                if said.level and not self.me.get("leader"):
                    self._ad_level = said.level  # the level the clan takes from, as its ad says
            elif not self.clan or self.me.get("leader"):  # a leader remembers whom to ask into its alliance
                self.memory.heard_ad(said.clan, speaker, said.level, now, academy=said.academy)
            return True
        if said.kind == SEEK:
            self._seeker(speaker, said.level, now)
            return True
        return False

    def _answered(self, speaker: str, waited: Waiting, yes: bool, now: float, text: str = "",
                  level: int = 0) -> bool:
        """The answer to its request (``ask``) or its call (``offer``)."""
        if waited.what == "ask":
            if yes:
                self.expected[speaker] = self.expected[waited.clan] = now + PROMISE_S
                self.memory.note(waited.clan, "invited")
                town, there = self._town(), town_in(skeleton(text))
                if there and self._free():  # "я в Giran на ринку, підходь": it goes there
                    self._say("whisper", self.words.line("coming"), speaker, then=(
                        self._command("to_market", f"{speaker} takes it into the clan {waited.clan} there", town=there),))
                else:
                    self._say("whisper", self.words.line("later", town=town or "місті"), speaker)
            else:
                self.memory.note(waited.clan, "refused_me")
        elif yes and waited.what == "offer":
            academy = int((self.me.get("units") or {}).get(str(packets.PLEDGE_ACADEMY), 0)) > 0
            if not level and academy and self._attitude(speaker) < FRIEND_FROM:
                # who is below 40 goes into the academy, and nobody's level is seen from outside
                self.waiting[speaker] = Waiting("level", now + ANSWER_S, waited.clan)
                self._say("whisper", self.words.line("what_level"), speaker)
            elif level and self._unit_for(level, speaker) is None:
                return self._asked(speaker, level, now)  # too low after all, or no room by now: it is told so
            else:
                unit = self._unit_for(level or None, speaker)
                self._promise(speaker, packets.PLEDGE_MAIN if unit is None else unit, now)
        return True

    def _leader_online(self) -> bool:
        leader = str(self.clan.get("leader") or "")
        return any(m.get("online") and m["name"] == leader for m in self.me.get("members") or [])

    def _recruits(self) -> bool:
        me = self.me
        return bool(self.clan and me.get("may_invite") and self.leader.recruits)

    def _state(self) -> ClanState:
        """The clan as the status shows it, for the leader's rules."""
        me, clan = self.me, self.clan
        state = ClanState(clan_id=int(clan.get("id") or 1), name=str(clan.get("name") or ""),
                          leader=str(clan.get("leader") or ""), level=int(clan.get("level") or 0),
                          reputation=int(clan.get("reputation") or 0))
        for m in me.get("members") or []:
            state.members[m["name"].lower()] = ClanMember(m["name"], int(m.get("level") or 0), 0,
                                                          int(m.get("unit") or 0), bool(m.get("online")),
                                                          grade=int(m.get("grade") or 0))
        state.units = {int(unit): {} for unit in (me.get("units") or {})}
        return state

    def _unit_for(self, level: int | None, speaker: str) -> int | None:
        """The unit a candidate would go into by the leader's rules and the room the status shows."""
        me = self.me
        rooms = {packets.PLEDGE_MAIN: int(me.get("room") or 0),
                 **{int(unit): int(room) for unit, room in (me.get("units") or {}).items()}}
        attitude = self._attitude(speaker)
        if attitude <= REFUSES_BELOW or ONLY and speaker not in ONLY:
            return None
        low = level is not None and level and level < self._takes_from() and attitude < FRIEND_FROM
        if low:
            academy = rooms.get(packets.PLEDGE_ACADEMY, 0) > 0 and self.leader.charter.academy and level < 40
            return packets.PLEDGE_ACADEMY if academy else None
        return next((unit for unit in (packets.PLEDGE_MAIN, *packets.PLEDGE_ROYAL_GUARDS, *packets.PLEDGE_KNIGHTS)
                     if rooms.get(unit, 0) > 0), None)

    def _asked(self, speaker: str, level: int, now: float) -> bool:
        """A player asks to be taken into the clan."""
        if not self._recruits():
            return False
        unit = self._unit_for(level or None, speaker)
        if unit is None:
            low = level and level < self._takes_from()
            self._say("whisper", self.words.line("no_level", level=self._takes_from()) if low
                      else self.words.line("no_room"), speaker)
            return True
        self._promise(speaker, unit, now, answer=True, level=level)
        return True

    def _promise(self, speaker: str, unit: int, now: float, answer: bool = False, level: int = 0) -> None:
        said_at = now - INVITE_EVERY_S + PROMISE_SAID_S if answer else 0.0  # the first invitation follows the answer
        before = self.promised.get(speaker)
        self.promised[speaker] = [unit, now + PROMISE_S, 0, max(said_at, before[3] if before else 0.0)]
        if not answer:
            return
        town = self._town()
        if unit == packets.PLEDGE_ACADEMY:
            self._say("whisper", self.words.line("takes_academy", level=self._takes_from()), speaker)
        elif town and self._free() and speaker not in self._near():
            # it waits on the market square, where the other one finds it
            self._say("whisper", self.words.line("takes_at", town=town), speaker,
                      then=(self._command("to_market", f"meets {speaker} to take it into the clan", town=town),))
        else:
            self._say("whisper", self.words.line("takes"), speaker)

    def _offered(self, speaker: str, clan: str, now: float) -> bool:
        """A player calls the agent into its clan."""
        if self.clan:
            self._say("whisper", self.words.line("no_thanks"), speaker)
            return True
        clan = clan or speaker
        if self.choice.accepts(clan, self._attitude(speaker)):
            self.expected[speaker] = self.expected[clan] = now + PROMISE_S
            self._say("whisper", self.words.line("glad", **self._own_words()), speaker)
        else:
            self._say("whisper", self.words.line("no_thanks"), speaker)
        return True

    def _seeker(self, speaker: str, level: int, now: float) -> None:
        """Somebody looks for a clan in the open chat: a recruiter with room calls it."""
        if not self._recruits() or speaker in self.promised or now - self.called.get(speaker, 0.0) < CALL_AGAIN_S:
            return
        if not self.me.get("leader") and self._leader_online():
            return  # the leader reads the same line: not the whole clan at one player
        if self._unit_for(level or None, speaker) is None or self.rng.random() > 0.3 + 0.6 * self.leaning.leadership:
            return
        self._call(speaker, now)

    def _call(self, speaker: str, now: float) -> None:
        self.called[speaker] = self._call_at = now
        self.waiting[speaker] = Waiting("offer", now + ANSWER_S, str(self.clan.get("name") or ""))
        self._say("whisper", self.words.line("offers", clan=self.clan.get("name")), speaker)

    # ------------------------------------------------------------------
    # What it does by itself
    # ------------------------------------------------------------------

    def step(self, now: float) -> list:
        """What to say and to do about clans now: :class:`Say` lines and the mind's commands."""
        out, self._out = self._out, []
        if not self._fresh(now):
            return out
        self.waiting = {k: w for k, w in self.waiting.items() if w.until > now}
        self.expected = {k: t for k, t in self.expected.items() if t > now}
        self.promised = {k: p for k, p in self.promised.items() if p[1] > now and p[2] < INVITES}
        if self.invite is not None and now >= self.invite[2]:
            self._answer_invite(now)
        if self.ally is not None and now >= self.ally[1]:
            inviter, self.ally = self.ally[0], None
            ok = bool(self.me.get("leader")) and not self.clan.get("ally") and self._attitude(inviter) >= 0.0
            self._out.append(self._command("ally_answer", f"alliance of {inviter}", accept=ok))
        if self.clan:
            self._member(now)
            if self._recruits():
                self._recruit(now)
            if self.me.get("leader"):
                self._lead(now)
        else:
            self._alone(now)
        more, self._out = self._out, []
        return out + more

    def _answer_invite(self, now: float) -> None:
        inviter, clan, _ = self.invite
        self.invite = None
        if not (self.me.get("invite") or {}).get("clan"):
            return  # it ran out, or was answered
        asked = self.waiting.get(inviter)  # the invitation may be faster than the words "беремо"
        expected = inviter in self.expected or clan in self.expected or (asked is not None and asked.what == "ask")
        attitude = self._attitude(inviter)
        ok = self.choice.accepts(clan, attitude, expected=expected)
        self.memory.clan(clan).invited = now
        self._out.append(self._command("clan_answer", f"clan {clan}, invited by {inviter} (attitude {attitude:+.2f}"
                                       f"{', asked for' if expected else ''})", accept=ok))
        if not ok and inviter:
            self._say("whisper", self.words.line("no_thanks"), inviter)

    def _alone(self, now: float) -> None:
        """Without a clan: answer an ad it likes, or say that it looks for one."""
        if self.leaning.kind == SOLO or not self.me.get("can_join", True) or self.waiting or self.expected:
            return
        level = int(self._status.get("level") or 0)
        clan = self.choice.asks(level, now)
        if clan:
            recruiter = self.memory.clan(clan).recruiter
            self.waiting[recruiter] = Waiting("ask", now + ANSWER_S, clan)
            self._say("whisper", self.words.line("asks", **self._own_words()), recruiter)
            return
        if self.leaning.kind == SEEKER and level >= 10 and now - self._seek_at > SEEK_EVERY_S * self.rng.uniform(1, 2) \
                and self._town():
            self._seek_at = now
            self._say("shout", self.words.line("seeks", **self._own_words()), kind="clan_ad")

    def _clan_line(self, speaker: str, text: str, now: float) -> bool:
        """A line of the clan's chat: the leader's call for what the next level lacks is taken to the character."""
        quest = read_quest(text)
        if quest is not None:
            return self._quest_line(speaker, quest)
        if self.me.get("leader") and read_put(text):
            self._out.append({"kind": "clan_put", "args": {}, "why": f"{speaker}: {text}"})
            self._say("clan", self.words.line("thanks", name=speaker))
            return True
        need = read_need(text)
        if need is None or self.me.get("leader") or speaker.lower() != str(self.clan.get("leader") or "").lower():
            return False
        self._out.append({"kind": "clan_call", "args": dict(need), "why": f"{speaker} calls the clan: {text}"})
        if self.duty.answers():
            self._say("clan", self.words.line("will_give" if need["kind"] == ADENA else "will_hunt"))
        return True

    def _quest_line(self, speaker: str, quest: dict) -> bool:
        """A line of the clan's quest: the leader notes who comes; a member takes the part the leader gives it."""
        from_leader = speaker.lower() == str(self.clan.get("leader") or "").lower()
        if self.me.get("leader"):
            if quest["part"] == "going" and speaker not in self.memory.helpers:
                self.memory.helpers.append(speaker)
                self.memory.save()
            if quest["part"] in ("have", "stuck", "no symbol"):
                self._herb_news(speaker, quest["part"], int(quest.get("monster") or 0))
            if quest["part"] == "have" and speaker not in self.helped:
                self.helped.append(speaker)
            return quest["part"] in ("going", "have", "stuck", "no symbol")
        errand = self.me.get("errand") or {}
        if quest["part"] in GROUNDS:  # nobody goes to these alone
            quest = {"part": MUSTER, "monster": 20654 if quest["part"] == GIANTS_PART else 20668}
        if quest["part"] == BOXES_PART:
            if from_leader and self.me.get("gave_symbol") and errand.get("part") != BOXES_PART and not errand.get("holds"):
                self._out.append(self._command("clan_errand", f"{speaker}: all three herbs are found", quest=PROOF_QUEST, part=BOXES_PART))
            return from_leader
        if from_leader and quest["part"] == "herb" and self._herb and errand.get("part") in (None, BOXES_PART) \
                and self.name.lower() in (quest.get("who") or {}):
            self._herb_told = 0  # it has one and says so again
            return True
        # the poisoned leader has its symbols: who is named for a herb leaves the way to the statue
        past = quest["part"] == "herb" and errand.get("part") in (SYMBOL_PART, DELIVER) and not errand.get("herb") \
            and errand.get("holds") != BLOOD
        # ... and the leader may send it to another shaman than before
        other = (quest.get("who") or {}).get(self.name.lower())
        past = past or errand.get("part") == "herb" and not errand.get("herb") \
            and "monster" in errand and other is not None and other != errand["monster"]
        if from_leader and quest["part"] == ANEW:  # whatever it was sent on; the statue wants its old symbol forgotten
            self._out.append(self._command("clan_errand", f"{speaker} begins the clan's quest anew", quest=PROOF_QUEST, part=ANEW))
            return True
        if from_leader and quest["part"] in (MUSTER, LATER):
            return self._to_muster(speaker, quest, errand)
        # ... and who came for one hunt of the quest for the fifth level goes along to the next
        along = errand.get("part") in PART_MONSTERS and quest["part"] in PART_MONSTERS and errand["part"] != quest["part"]
        if from_leader and along:
            self._out.append(self._command("clan_errand", f"{speaker} goes on in the clan's quest",
                                           quest=AMBITION_QUEST, part=quest["part"]))
            return True
        if from_leader and quest["part"] == "here":
            if errand.get("part") not in PART_MONSTERS:
                return False
            self._out.append(self._command("clan_errand", f"{speaker} said where it hunts", quest=AMBITION_QUEST,
                                           part=errand["part"], x=quest["x"], y=quest["y"],
                                           monster=quest.get("monster", 0)))
            return True
        if from_leader and quest["part"] == "herb" and errand.get("herb") \
                and any(HERBS.get(m) == errand["herb"] and name != self.name.lower() for name, m in (quest.get("who") or {}).items()):
            self._herb_told = 0  # the leader sends another for the herb this one has: it says so again
            return True
        if quest["part"] == "have" and errand.get("part") == "herb" and not errand.get("herb") \
                and errand.get("monster") and errand["monster"] == quest.get("monster"):
            self._out.append(self._command("clan_errand", f"{speaker} has the herb it hunts", quest=PROOF_QUEST, part="herb",
                                           monster=0))  # one is enough, another does not fall
            return True
        if not from_leader or errand and not past:
            return False
        if quest["part"] == SYMBOL_PART:
            if self.me.get("gave_symbol"):
                return False  # the call is for the others
            if party_role(int(self._status.get("class_id") or 0)) == "healer" and not self._statue_heard:
                # who gives a symbol hunts a shaman alone: a healer comes only when the call is repeated. 2026-12-28 one of
                # level 59 did not kill a single shaman of level 49 in half an hour, and the poison ran
                self._statue_heard = True
                return False
            if int(self._status.get("level") or 0) < HELPER_LEVEL or self.rng.random() > 0.5 + 0.5 * self.leaning.loyalty:
                return False
            self._say("clan", self.words.line("q_going"), then=(
                {"kind": "clan_errand", "args": {"quest": PROOF_QUEST, "part": SYMBOL_PART},
                 "why": f"{speaker} needs three members at the statue"},))
            return True
        if quest["part"] in PART_MONSTERS:
            if int(self._status.get("level") or 0) < HUNTER_LEVEL or self.rng.random() > 0.4 + 0.6 * self.leaning.loyalty:
                return False
            self._say("clan", self.words.line("q_coming"), then=(
                {"kind": "clan_errand", "args": {"quest": AMBITION_QUEST, "part": quest["part"]},
                 "why": f"{speaker} needs company in the clan's quest"},))
            return True
        monster = (quest.get("who") or {}).get(self.name.lower())
        if quest["part"] == "herb" and monster:
            if not self.me.get("gave_symbol"):
                self._say("clan", self.words.line("q_no_symbol"))
                return True
            closed = self.me.get("errand_closed") or {}
            if closed.get("part") == "herb" and closed.get("monster") == monster:
                return True  # it has said already that it cannot
            self._say("clan", self.words.line("q_ok"), then=(
                {"kind": "clan_errand", "args": {"quest": PROOF_QUEST, "part": "herb", "monster": monster},
                 "why": f"{speaker} sends it for a herb"},))
            return True
        return False

    @property
    def _herb(self) -> int:
        """The herb a member carries, on an errand or not."""
        return int(self.me.get("herb") or (self.me.get("errand") or {}).get("herb") or 0)

    def _to_muster(self, speaker: str, quest: dict, errand: dict) -> bool:
        """The leader calls the clan together for a hunt as a party, or says that this is over."""
        if quest["part"] == LATER:
            if errand.get("part") == MUSTER:
                self._out.append(self._command("clan_errand", f"{speaker} ends the muster", quest=AMBITION_QUEST, part=LATER))
            return True
        order = {"quest": AMBITION_QUEST, "part": MUSTER, "monster": quest["monster"]}
        if errand.get("part") == MUSTER and errand.get("monster") == quest["monster"]:
            return True
        if errand.get("part") in (*PART_MONSTERS, MUSTER):  # it has agreed to an earlier hunt
            self._out.append(self._command("clan_errand", f"{speaker} calls the clan together", **order))
            return True
        if errand or int(self._status.get("level") or 0) < HUNTER_LEVEL or self.rng.random() > 0.4 + 0.6 * self.leaning.loyalty:
            return False
        self._say("clan", self.words.line("q_muster_coming", **self._own_words()), then=(
            {"kind": "clan_errand", "args": order, "why": f"{speaker} calls the clan together"},))
        return True

    def _muster(self, stage: str, muster: dict, now: float) -> None:
        """The leader's calls to a hunt the clan goes to as a party (:class:`~l2_agent.clan.muster.Muster`)."""
        if muster.get("put_off"):
            if self._mustered:
                self._mustered = ""
                self._quest_said.pop(stage, None)
                self._say("clan", self.words.line("q_later"))
        elif muster.get("go"):
            self._mustered = stage
            parties = muster.get("parties") or []
            if len(parties) > 1 and now - self._quest_said.get("second", 0.0) >= Q_HUNT_EVERY_S:
                self._quest_said["second"] = now
                self._say("clan", self.words.line("q_second", name=parties[1][0], names=", ".join(parties[1][1:])))
        elif now - self._quest_said.get(stage, 0.0) >= Q_MUSTER_EVERY_S:
            self._quest_said[stage], self._mustered = now, stage
            self._say("clan", self.rng.choice(self.words.Q_MUSTER[stage]))

    def _quest_lead(self, now: float) -> None:
        """The leader in the clan's quest: calls three members to the statue, then sends them for the herbs."""
        quest = self.me.get("quest") or {}
        stage = quest.get("stage")
        if self._mustered and stage and stage != self._mustered:
            self._quest_said.pop(self._mustered, None)
            self._mustered = ""
            self._say("clan", self.words.line("q_enough"))
        if stage in GROUNDS and int(self.clan.get("online") or 0) >= 2:
            self._muster(stage, quest.get("muster") or {}, now)
            return
        if stage == POISONED and self._stage not in ("", POISONED):
            # a new symbol takes the old herb from its giver. 2026-12-28 the leader counted on one of the try before
            self._herbs, self._spares, self._have, self._refused = {}, {}, {}, set()
            self._quest_said.pop(POISONED, None)
        self._stage = stage or ""
        anew = float(quest.get("anew_at") or 0.0)
        if anew > self._anew_at and now - anew < Q_ANEW_S and stage in (START, KALIS_FIRST) and int(self.clan.get("online") or 0) >= 2:
            self._anew_at = anew
            self._quest_said.clear()
            self.memory.helpers.clear()
            self._no_symbol.clear()
            self.memory.save()
            self._herbs, self._spares, self._have, self._refused = {}, {}, {}, set()
            self._say("clan", self.words.line("q_anew"))
            return
        if stage in PART_MONSTERS and int(self.clan.get("online") or 0) >= 2:
            if now - self._quest_said.get(stage, 0.0) >= Q_HUNT_EVERY_S:
                self._quest_said[stage] = now
                self._say("clan", self.rng.choice(self.words.Q_HUNT[stage]))
                self._here = (*self._here[:2], now - HERE_EVERY_S / 2)  # the call first, the place a little later
            elif ground := quest.get("ground"):
                x, y, at = self._here
                moved = math.hypot(ground[0] - x, ground[1] - y) > HERE_MOVED
                if now - at > (HERE_EVERY_S if moved else HERE_AGAIN_S):
                    self._here = (*ground, now)
                    only = still_needed(stage, quest.get("have") or {})
                    name = next((name for name, i in EGGS_OF.items() if i == only), "")
                    self._say("clan", self.words.line("q_here_only", x=ground[0], y=ground[1], monster=name) if name
                              else self.words.line("q_here", x=ground[0], y=ground[1]))
            return
        if stage not in (WAIT_SYMBOLS, POISONED) or int(self.clan.get("online") or 0) < 2:
            return
        if stage == POISONED and set(self._have.values()) >= set(SHAMAN_NAMES):
            if now - self._quest_said.get(BOXES_PART, 0.0) >= Q_BOXES_EVERY_S:
                self._quest_said[BOXES_PART] = now
                self._say("clan", self.words.line("q_boxes", name=next(iter(self._have))))  # the first one found
            return
        every = Q_SYMBOLS_EVERY_S if stage == WAIT_SYMBOLS else Q_HERBS_EVERY_S
        if now - self._quest_said.get(stage, 0.0) < every:
            return
        if stage == WAIT_SYMBOLS:
            self._quest_said[stage] = now
            self._say("clan", self.words.line("q_symbols"))
            return
        able = [m["name"] for m in self.me.get("members") or []
                if m.get("online") and int(m.get("level") or 0) >= HELPER_LEVEL and m["name"] not in {self.name, *self._no_symbol}]
        helpers = self.memory.helpers
        able = [name for name in helpers if name in able] + [n for n in able if n not in helpers]
        able = [*self._have, *(n for n in able if n not in self._have)]  # who has a herb is one of the three, here or not
        if len(able) < 3:
            return  # the three that gave the symbols are not all here
        again = self._quest_said.get(stage) is not None
        self._quest_said[stage] = now
        levels = {m["name"]: int(m.get("level") or 0) for m in self.me.get("members") or []}
        shared = next((shared for three in itertools.combinations(able[:ABLE_MOST], 3)
                       if (shared := self._share_herbs(sorted(three), levels)) is not None), None)
        if shared is None:
            if self._herbs:
                self._herbs = {}
                self._say("clan", self.words.line("q_no_herb"))
            return
        news = {name: shaman for name, shaman in shared.items() if self._herbs.get(name) != shaman}
        self._herbs = shared
        if not again or not news:
            self._say("clan", self.words.line("q_herbs"))
            news = shared
        for name, shaman in news.items():
            if name not in self._have:
                self._say("clan", self.words.line("q_herb", name=name, shaman=SHAMAN_NAMES[shaman]))
        if again:
            self._send_spares()

    def _send_spares(self) -> None:
        """
        Who gave a symbol and is not one of the three goes for a herb still missing too: any of them may get it, one is
        enough. 2026-12-28 a healer hunted the last one alone while the poison ran, and two others played in parties.
        """
        levels = {m["name"]: int(m.get("level") or 0) for m in self.me.get("members") or [] if m.get("online")}
        missing = [m for m in SHAMAN_NAMES if m not in self._have.values()]
        # who gave one before the leader took notes says so itself, or that it gave none
        for name in dict.fromkeys((*self.memory.helpers, *levels)):
            if name in self._no_symbol or name in self._herbs or name in self._have or self._spares.get(name) in missing or name == self.name:
                continue
            fit = [m for m in missing if (name, m) not in self._refused and SHAMAN_LEVELS[m] <= levels.get(name, 0) + HERB_LEVELS]
            if fit and levels.get(name, 0) >= HELPER_LEVEL:
                shaman = min(fit, key=lambda m: (list(self._spares.values()).count(m), SHAMAN_LEVELS[m]))
                self._spares[name] = shaman
                self._say("clan", self.words.line("q_herb", name=name, shaman=SHAMAN_NAMES[shaman]))

    def _share_herbs(self, three: list[str], levels: dict[str, int]) -> dict[str, int] | None:
        """
        A shaman for each of the three, ``None``: it cannot be done. The stronger ones to the stronger members, who has a
        herb keeps to it, nobody gets what it could not do, and as few as can be are sent elsewhere than before.
        2026-12-28 one of level 45 was sent to shamans of level 49, and one of 77 to those of 55.
        """
        best = None
        for shamans in itertools.permutations(SHAMAN_NAMES):
            shared = dict(zip(three, shamans))
            if any((name, m) in self._refused or self._have.get(name, m) != m
                   or name not in self._have and m in self._have.values() for name, m in shared.items()):
                continue
            cost = (sum(max(0, SHAMAN_LEVELS[m] - levels.get(name, 0)) ** 2 for name, m in shared.items()),
                    sum(1 for name, m in shared.items() if self._herbs.get(name, m) != m))
            if best is None or cost < best[0]:
                best = cost, shared
        return None if best is None else best[1]

    def _brought(self, name: str) -> None:
        """A member hands the leader its symbol: it is one of the three, before those that only said they come."""
        helpers = self.memory.helpers
        if name and helpers[:1] != [name]:
            if name in helpers:
                helpers.remove(name)
            helpers.insert(0, name)
            self._no_symbol.discard(name)
            self.memory.save()

    def _herb_news(self, speaker: str, what: str, monster: int) -> None:
        """The leader hears that a member has its herb, or cannot get at it (at once somebody else is sent)."""
        helpers = self.memory.helpers
        name = next((n for n in (*helpers, *self._herbs) if n.lower() == speaker.lower()), speaker)
        if what == "have":
            self._have.setdefault(name, monster)
            self._no_symbol.discard(name)  # 2026-12-28 one said that it gave none, and found the first herb
            for other in [n for n, m in self._herbs.items() if m == monster and n != name]:
                del self._herbs[other]  # free for another herb
            self._send_spares()
        elif monster:
            self._refused.add((name, monster))
            self._spares.pop(name, None)
            if POISONED in self._quest_said:
                self._quest_said[POISONED] = float("-inf")
        else:
            if name in helpers:
                helpers.remove(name)
                self.memory.save()
            if what == "no symbol":
                self._no_symbol.add(name)
                self._spares.pop(name, None)
                if POISONED in self._quest_said and name in self._herbs:  # one of the three: somebody else at once
                    self._quest_said[POISONED] = float("-inf")

    def _tell_quest(self, now: float) -> None:
        """A member says in the clan's chat that it has its herb, or that it cannot do its part of the quest."""
        herb = self._herb
        if herb and herb != self._herb_told:
            shaman = next(m for m, item in HERBS.items() if item == herb)
            self._say("clan", self.words.line("q_have", shaman=SHAMAN_NAMES[shaman]))
        self._herb_told = herb
        closed = self.me.get("errand_closed") or {}
        at = float(closed.get("at") or 0.0)
        if at <= self._closed_at or now - at > STUCK_NEWS_S:
            return
        self._closed_at = at
        if closed.get("monster") in SHAMAN_NAMES:
            self._say("clan", self.words.line("q_stuck", shaman=SHAMAN_NAMES[closed["monster"]]))
        elif closed.get("part") in PART_MONSTERS and closed.get("deaths"):
            self._say("clan", self.words.line("q_fell", deaths=closed["deaths"]))
        elif closed.get("part") == SYMBOL_PART:
            self._say("clan", self.words.line("q_stuck_statue"))

    def _tell_gift(self, now: float) -> None:
        """A member says in the clan's chat what it has just put into the warehouse, so that the leader goes to look."""
        gift = self.me.get("gift") or {}
        at = float(gift.get("at") or 0.0)
        if at <= self._gift_at or now - at > GIFT_NEWS_S or int(self.clan.get("online") or 0) < 2:
            return
        self._gift_at = at
        self._say("clan", self.words.line("put", what=put_words(int(gift.get("adena") or 0), int(gift.get("item") or 0))))

    def _hand_over(self, now: float) -> None:
        """A member that carries a thing of the quest opens a trade with the leader when it stands beside it."""
        errand = self.me.get("errand") or {}
        item = int(errand.get("holds") or 0)
        if not item or errand.get("part") != DELIVER or self._status.get("trade") or now - self._handed_at < HAND_EVERY_S:
            return
        leader = str(self.clan.get("leader") or "")
        beside = self._near().get(leader)
        if beside is None or float(beside.get("distance", 1e9)) > HAND_RANGE:
            return
        self._handing, self._handed_at = item, now
        self._out.append(self._command("trade_open", "a thing of the clan's quest for the leader", player=leader))

    def _hand_adena(self, now: float) -> None:
        """
        A clan without a warehouse: a member that answers the leader's call opens a trade with it when it sees it
        (the character walks up), as players do.
        """
        adena = int(self.me.get("hand") or 0)
        if not adena or self._status.get("trade") or self._handing \
                or (self._status.get("play") or "") == "fight":
            return
        leader = str(self.clan.get("leader") or "")
        beside = self._near().get(leader)
        reach = HAND_RANGE if self._status.get("party") else HAND_ADENA_RANGE  # a party is not left for it
        if beside is None or float(beside.get("distance", 1e9)) > reach:
            if self.me.get("leader_online") and self._town() and self._free() and now - self._where_at >= HAND_ASK_EVERY_S:
                self._where_at = now
                self._say("whisper", self.words.line("hand_where"), leader)
            return
        if now - self._adena_at < HAND_ADENA_EVERY_S:
            return
        self._handing_adena, self._adena_at = adena, now
        self._out.append(self._command("trade_open", "adena for the clan's first level, to the leader", player=leader))

    def _hand_line(self, speaker: str, text: str, now: float) -> bool:
        """The whispers in which a member and the leader agree where the adena is handed over."""
        if self.me.get("leader"):
            need = self.me.get("call") or {}
            if need.get("kind") != ADENA or int(need.get("level") or 0) > WAREHOUSE_LEVEL or not read_hand(text) \
                    or speaker.lower() not in {str(m["name"]).lower() for m in self.me.get("members") or []}:
                return False
            if self._status.get("party"):
                self._say("whisper", self.words.line("hand_later"), speaker)
                return True
            self._givers[speaker] = now + HAND_ASKED_S
            if not self._town():
                town, _, _ = nearest_market(*(self._status.get("position") or (0, 0))[:2])
                self._say("whisper", self.words.line("hand_going"), speaker,
                          then=(self._command("to_market", f"{speaker} hands it adena for the clan", town=town),
                                # ... and does not run off to the next hunt before it has written that it is there
                                self._command("take_break", "writes where it stands", min=0.5)))
            return True
        if now - self._where_at > HAND_ASKED_S or speaker.lower() != str(self.clan.get("leader") or "").lower():
            return False
        town = town_in(skeleton(text))
        if town and self._free():
            self._say("whisper", self.words.line("coming"), speaker, then=(
                self._command("to_market", f"{speaker} waits there for the clan's adena", town=town),
                self._command("take_break", "looks for the leader on the market", min=MEETS_MIN)))
        elif self._free() and self._town() and not re.search(r"\bpati\b", skeleton(text)):  # it is on its way
            self._out.append(self._command("take_break", f"waits for {speaker} in town", min=HAND_WAITS_MIN))
        return True

    def _wait_for_givers(self, now: float) -> None:
        """The leader in town: tells who asked where it stands, and waits there a while, as a player does."""
        self._givers = {name: until for name, until in self._givers.items() if until > now}
        town = self._town()
        if not self._givers or not town or not self._free():
            return
        for name in self._givers:
            self._say("whisper", self.words.line("hand_here", town=town), name)
        self._givers = {}
        if now - self._waits_at >= HAND_WAITS_MIN * 60.0:
            self._waits_at = now
            self._out += [self._command("to_market", "the clan hands it adena there", town=town),
                          self._command("take_break", "waits for the clan's adena", min=HAND_WAITS_MIN)]

    def _call_allies(self, now: float) -> None:
        """The leader of an alliance invites the clan of a recruiter it meets (its ad was heard) and thinks well of."""
        if not self.me.get("ally_leads") or now - self._ally_at < ALLY_EVERY_S:
            return
        near = self._near()
        for clan, known in self.memory.clans.items():
            name = known.recruiter
            if name not in near or clan == self.clan.get("name") or known.opinion < 0.0 or ONLY and name not in ONLY \
                    or self._attitude(name) < 0.0 or now - self._allies_asked.get(clan, 0.0) < ALLY_AGAIN_S:
                continue
            self._ally_at = self._allies_asked[clan] = now
            self._say("whisper", self.words.line("allies", clan=self.clan.get("name"), ally=self.clan.get("ally")), name,
                      then=(self._command("ally_invite", f"wants the clan {clan} in the alliance", player=name),))
            return

    def _call_clan(self, now: float) -> None:
        """The leader says in the clan's chat what the next level lacks, now and then, with somebody there to hear."""
        need = self.me.get("call")
        if not need or int(self.clan.get("online") or 0) < 2:
            return
        key = (need.get("kind"), int(need.get("level") or 0), int(need.get("item") or 0))
        if now < self._needed.get(key, 0.0):
            return
        self._needed[key] = now + NEED_EVERY_S * self.rng.uniform(0.8, 1.3)
        if need.get("kind") == ADENA:
            by_hand = int(need.get("level") or 0) <= WAREHOUSE_LEVEL  # for the level that brings the warehouse
            text = self.words.line("needs_adena_hand" if by_hand else "needs_adena", level=need["level"],
                                   amount=amount_words(int(need["amount"])))
        else:
            text = self.words.line("needs_item", level=need["level"], item=ITEM_NAMES.get(int(need["item"]), "річ"))
        self._say("clan", text)

    def _member(self, now: float) -> None:
        """In a clan: leave it when it is dead or its leader has become an enemy."""
        if not self.me.get("leader"):
            self._hand_over(now)
            self._hand_adena(now)
            self._tell_gift(now)
            self._tell_quest(now)
        if self._left or self.me.get("leader") or now - self._weighed_at < LEAVE_WEIGH_S:
            return
        self._weighed_at = now
        why = self.choice.leaves(float(self.me.get("quiet_s") or 0.0), self._attitude(str(self.clan.get("leader"))), now)
        if why and not self._status.get("party") and (self._status.get("play") or "") != "fight":
            self._left = True
            self._say("clan", self.words.line("bye_" + why),
                      then=(self._command("clan_leave", f"leaves the clan: {why}", reason=why),))

    def _takes_from(self) -> int:
        """The level the clan takes from: the leader's charter; a member goes by the clan's ad it heard."""
        if self.me.get("leader") or not self._ad_level:
            open_ = int((self.me.get("units") or {}).get(str(packets.PLEDGE_ACADEMY), 0)) > 0
            return self.leader.charter.main_from(open_)
        return self._ad_level

    def _recruit(self, now: float) -> None:
        """With the right to invite: invite who was promised a place and stands in sight, call friends, write the ad."""
        near, me = self._near(), self.me
        for name, promise in self.promised.items():
            if now - self._invited_at < INVITE_GAP_S:
                break
            if name in near and not near[name].get("clan") and now - promise[3] >= INVITE_EVERY_S:
                promise[2], promise[3] = promise[2] + 1, now
                self._invited_at = now
                self._out.append(self._command("clan_invite", f"promised {name} a place", player=name, unit=promise[0]))
                return
        room = int(me.get("room") or 0)
        if room <= 0:
            return
        if now - self._call_at > CALL_EVERY_S:
            friends = [name for name, p in near.items() if not p.get("clan") and name not in self.promised
                       and (not ONLY or name in ONLY)
                       and self._attitude(name) >= FRIEND_FROM and now - self.called.get(name, 0.0) > CALL_AGAIN_S]
            if friends:
                self._call(self.rng.choice(friends), now)
                return
        keen = 0.5 * self.leaning.leadership + 0.5 * self._trait("extraversion")
        if self._town() and now - self._call_at > STRANGER_EVERY_S * (3.0 - 2.0 * keen) \
                and (me.get("leader") or self.leaning.officer and not self._leader_online()):
            stores = {shop.get("name") for shop in self._status.get("shops") or []}  # nobody may sit behind one
            strangers = [name for name, p in near.items() if not p.get("clan") and name not in self.promised
                         and name not in stores and now - self.called.get(name, 0.0) > CALL_AGAIN_S
                         and self._unit_for(int(p.get("level") or 0) or None, name) is not None]
            if strangers:
                self._call(self.rng.choice(strangers), now)
                return
        if not self._ad_at and not me.get("leader"):  # a member's first ad at a moment of its own, not with the leader's
            self._ad_at = now - AD_EVERY_S * self.rng.uniform(0.0, 1.0)
        level = self._takes_from() if me.get("leader") else self._ad_level
        if (me.get("leader") or self.leaning.officer) and level and self._town() \
                and now - self._ad_at > AD_EVERY_S * (3.0 - 2.0 * keen) * self.rng.uniform(0.8, 1.3):
            self._ad_at = now
            academy = int((me.get("units") or {}).get(str(packets.PLEDGE_ACADEMY), 0)) > 0 and self.leader.charter.academy
            self._say("shout", self.words.ad(str(self.clan.get("name")), level, academy),
                      kind="clan_ad")

    def _lead(self, now: float) -> None:
        """The leader: a rank for who has earned one, and out with who is gone for long or has become an enemy."""
        members = self.me.get("members") or []
        own = self.name
        self._call_clan(now)
        self._wait_for_givers(now)
        self._quest_lead(now)
        self._call_allies(now)
        if now - self._rank_at > RANK_EVERY_S:
            deputy_free = not any(int(m.get("grade") or 0) == 1 for m in members)
            for m in members:
                if m["name"] == own or m["name"] == self.clan.get("leader"):
                    continue
                since = self.first_seen.setdefault(m["name"], float(self.me.get("since") or now))
                academy = int(m.get("unit") or 0) == packets.PLEDGE_ACADEMY
                rank = self.leader.rank_for(since, self._attitude(m["name"]), now, academy, deputy_free)
                have = int(m.get("grade") or 0) or (ACADEMY if academy else MEMBER)
                if rank != have and rank < have:  # a rank is given, not taken back, by this rule
                    self._rank_at = now
                    self._out.append(self._command("clan_rank", f"{m['name']} has earned it", player=m["name"],
                                                   grade=rank))
                    break
        if now - self._expel_at > EXPEL_EVERY_S and members:
            self.memory.members_seen = {m["name"]: float(m.get("seen") or 0.0) or now for m in members}
            attitudes = {m["name"]: self._attitude(m["name"]) for m in members}
            gone = self.leader.expels(self._state(), attitudes, now, own)
            if gone:
                self._expel_at = now
                name, why = gone[0]
                self._out.append(self._command("clan_expel", f"{name}: {why}", player=name))

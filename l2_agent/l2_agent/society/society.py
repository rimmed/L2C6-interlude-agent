"""
The social life of several agents, in a process of its own beside them: it reads each agent's events from the mind's
port (its own reader, so the mind and a person with ``python -m l2_agent.mind`` read on undisturbed) and writes
commands there, as a mind does. The agents need no restart and know nothing of it.

For each chat line it decides once for all its agents (so they do not answer in chorus): who hears it, who acts on a
request (all of the party for a party request), who says something and when (a reaction time, then the agent's own
typing time). It also answers invitations of strangers, notes in each agent's memory what happened, and keeps a data
set of the dialogs in ``<STATE_DIR>/social/dialogs/<date>.jsonl``.
"""

from __future__ import annotations

import json
import logging
import random
import re
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path

from ..clan.memory import ClanMemory
from ..mind.cli import Cursor
from ..mind.directives import ASKED_REST
from ..mind.port import append_line, mind_dir
from ..mind.waiting import stops
from ..persona import Persona
from ..roles import party_role
from ..social import REQUEST_S
from ..store import AgentStore, open_store
from ..talk.memory import PhraseMemory
from ..talk.phrases import ASKS_ON
from ..talk.situation import ChatSituation
from .buffs import BuffReminder
from .clan_talk import ClanTalk
from .fare_talk import FareTalk
from .favours import Answer, Favours
from .intents import IntentMapper, Plan, asks_which_buff, near
from .llm_backend import LLMTalkerBackend
from .market_talk import MarketTalk, deal_words
from .memory import FRIEND_FROM, SOCIAL_DIR, SocialState
from .party_finder import PartyFinder, Say
from .recommend import Recommender
from .router import (
    COMMAND,
    FAREWELL,
    GREETING,
    INSULT,
    ME,
    NOBODY,
    PARTY,
    PARTY_SEARCH,
    QUESTION,
    SMALLTALK,
    TELLING,
    THANKS,
    TRADE,
    ChatRouter,
    Intent,
    Routed,
    classify,
)
from .session_plan import SessionPlan
from .talk_guard import TalkGuard
from .talker import ManualBackend, Talker

log = logging.getLogger(__name__)

#: seconds before an agent starts typing an answer (its typing time comes on top, in the agent's chat)
REACTION_S = (1.0, 4.0)
#: a chat line heard by several agents is decided once: lines with the same speaker and text this close are one
SAME_LINE_S = 20.0
#: "беру lith shaman": nobody tells that before each monster
TARGET_TOLD = re.compile(r"^\s*(беру|б'ю|бю|атакую|пулю|тягну)\s+[a-zа-яіїє]{3,}")
#: an agent's line is noted when it is sent to be typed; the chat brings it again within this long
OWN_LINE_S = 30.0
#: how long a follow-up command waits for its event (a trade window)
THEN_WAIT_S = 30.0
#: ... and how long for the end of the fight ("після цих сідаємо")
QUIET_WAIT_S = 60.0
#: after "нема мани на баф" the buffs of that player are not asked for so long, unless some come before
NO_MANA_S = 600.0
#: kinds a person (``--manual``) or the language model (``--llm``) answers (requests are answered at once by rules)
MANUAL_KINDS = {QUESTION, SMALLTALK, GREETING, FAREWELL, THANKS, INSULT, TRADE}
#: the server's trade chat is for this level on (ChatTrade)
TRADE_CHAT_LEVEL = 20
#: one line of an agent in a channel at most this often (the requests' acknowledgements are not limited)
CHANNEL_EVERY_S = {"all": 20.0, "shout": 120.0, "trade": 120.0, "party": 2.0, "whisper": 1.0, "clan": 3.0,
                    "alliance": 5.0}


#: an agent without a directive is set free at most so often
FREE_EVERY_S = 60.0
#: what the planner leaves alone while the agent is in a party or agrees on one (:attr:`.PartyFinder.busy`) ...
PARTY_BUSINESS = {"hold", "party_play", "lead", "free", "go_to", "travel", "town", "resupply", "prepare"}
#: ... and always, when the agents find their parties themselves: a party of its own making, or a wait that nobody ends
PARTY_TIES = {"invite", "accept_invite", "decline_invite", "leave_party", "party_play", "lead", "hold"}
#: with sessions of their own the agents go out by :class:`~.session_plan.SessionPlan` (the goodbye, the store)
SESSION_BUSINESS = {"log_out", "offline_shop"}
#: a line of the party talk that came too soon after another is tried again after this, so many times
AGAIN_S, TRIES = 1.5, 4
#: a word to one who asked for buffs does not wait for the open chat's limit, only so long after another line
FAVOUR_EVERY_S = 3.0


def _same_clan(a: "Link", b: "Link", channel: str = "clan") -> bool:
    """Do two agents hear the same clan (or alliance) chat?"""
    key = "ally" if channel == "alliance" else "name"
    one, other = ((x.status.get("clan") or {}).get(key) for x in (a, b))
    return bool(one) and one == other


def _id() -> str:
    return f"s{int(time.time())}-{uuid.uuid4().hex[:6]}"


@dataclass
class Link:
    """One agent as the society sees it."""

    account: str
    folder: Path
    cursor: Cursor
    status: dict = field(default_factory=dict)
    name: str = ""
    talker: Talker | None = None
    router: ChatRouter | None = None
    finder: PartyFinder | None = None
    clan_talk: ClanTalk | None = None
    session: SessionPlan | None = None
    state: SocialState | None = None
    waiting: list[tuple[str, float, list[dict]]] = field(default_factory=list)  # (event, deadline, commands)
    #: commands for when nothing fights the agent and it stands near the one who asked: (who, deadline, commands)
    quiet: list[tuple[str, float, list[dict]]] = field(default_factory=list)
    said_at: dict[str, float] = field(default_factory=dict)
    trade_partner: str = ""
    #: when it was let go on alone (:meth:`Society._let_play`)
    freed_at: float = 0.0
    invites: list[tuple[str, float]] = field(default_factory=list)  # (inviter, when to decide)

    @property
    def party(self) -> set[str]:
        return {m["name"] for m in self.status.get("party") or []}

    @property
    def near(self) -> set[str]:
        return {p["name"] for p in self.status.get("players") or []}

    @property
    def role(self) -> str:
        return party_role(int(self.status.get("class_id") or 0))

    @property
    def situation(self) -> ChatSituation:
        return ChatSituation.of_status(self.status)


@dataclass
class Scheduled:
    """A line an agent says when it is due."""

    due: float
    link: Link
    channel: str
    text: str
    to: str = ""
    answering: dict = field(default_factory=dict)
    #: commands sent once the line is said (a deal after "ок, підходь")
    then: list = field(default_factory=list)
    #: how often it is tried again when the channel's limit holds it back
    tries: int = 0


class Society:
    """The social side of the agents on ``accounts``; :meth:`run` until stopped, or :meth:`step` from a test."""

    def __init__(self, accounts: list[str], manual: bool = False, lfp: bool = False, rng: random.Random | None = None,
                 root: Path | None = None, social_dir: Path | None = None, persona_dir: Path | None = None,
                 llm=None, llm_log=None, planner=None, tools=None, own_talk: bool = False, market_chat: bool = False,
                 buff_hints: bool = True, parties: bool = False, sessions: float = 0.0, clans: bool = False,
                 clan_dir: Path | None = None, recs: bool = False):
        self.own_talk = own_talk  # its agents talk with each other as with players (a test of the model)
        self.rng = rng or random.Random()
        self.manual = manual
        self.llm = llm  # an LLMScheduler: the model speaks instead of a person
        self.llm_log = llm_log
        self.planner = planner  # an LLMPlanner: the model steers the agents with the mind's commands
        self.tools = tools  # the reference's tools for the model's chat (questions)
        self.lfp = lfp
        #: the agents find parties and play in them by themselves (:mod:`.party_finder`)
        self.parties = parties
        #: the agents talk about clans by themselves: ads, requests, invitations, ranks (:mod:`.clan_talk`)
        self.clans = clans
        #: > 0: its agents end their sessions by themselves (:mod:`.session_plan`), this long against their stamina
        self.sessions = sessions
        self.guard = TalkGuard(self.rng)
        #: the agents' own WTS / WTB in the trade chat (answers to the players' are always on)
        self.market_chat = market_chat
        self.market = MarketTalk(self.rng)
        self.social_dir = social_dir or SOCIAL_DIR
        self.store = open_store(social=social_dir, persona=persona_dir, clan=clan_dir)
        self.links = [Link(a, mind_dir(a, root), Cursor(mind_dir(a, root), "society")) for a in accounts]
        self.mapper = IntentMapper()
        #: what the agents and the players around them said lately: they hear the same chat
        self.phrases = PhraseMemory()
        self.buffs = BuffReminder(self.rng, hints=buff_hints, memory=self.phrases)
        self.favours = Favours(self.rng)
        #: its agents recommend players, the blue name (:mod:`.recommend`); ``None``: they do not
        self.recs = Recommender(self.rng) if recs else None
        #: adena for a teleport, asked for and given (:mod:`.fare_talk`)
        self.fares = FareTalk(self.rng, thanks=not recs)
        self.backends = {}  # agent -> the backend asked first (manual or llm), its answer polled
        self.decided: dict[tuple, float] = {}
        self.scheduled: list[Scheduled] = []
        self.asked: dict[str, tuple[Link, Routed, dict, float]] = {}  # request id -> (link, routed, line, by)
        for link in self.links:
            link.cursor.read()  # what happened before the society started is old

    # ------------------------------------------------------------------

    def _refresh(self, link: Link) -> None:
        path = link.folder / "status.json"
        try:
            link.status = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        name = link.status.get("name") or ""
        if name and name != link.name:
            link.name = name
            # the player's files go by the agent; its character has a name of its own
            who = link.status.get("agent") or name
            files = AgentStore(self.store, who)
            persona = Persona.load(files.persona, who)
            link.state = SocialState(name, files.social)
            link.talker = Talker(persona, link.state, rng=self.rng, memory=self.phrases)
            link.finder = PartyFinder(persona, self.rng)
            if self.clans:
                link.clan_talk = ClanTalk(persona, self.rng, ClanMemory(name, files.clan_heard))
            link.router = ChatRouter(name)
            if self.sessions:
                link.session = SessionPlan(persona, self.rng, self.sessions)
            if self.llm is not None:
                self.backends[name] = LLMTalkerBackend(name, self.llm, persona, log=self.llm_log, tools=self.tools)
            elif self.manual:
                self.backends[name] = ManualBackend(name, self.social_dir)
        if link.router is not None:
            link.router.party = link.party
            link.router.friends = link.state.relations.friends() if link.state else set()
        if self.parties and link.finder is not None:
            link.finder.told(link.status, link.role, link.state.relations.attitude)
        if link.clan_talk is not None:
            link.clan_talk.told(link.status, link.state.relations.attitude)

    def _send(self, link: Link, command: dict) -> None:
        command = {"id": _id(), **command}
        append_line(link.folder / "commands.jsonl", command)
        log.info("%s <- %s %s", link.name, command["kind"], json.dumps(command.get("args") or {}, ensure_ascii=False))

    def _say(self, link: Link, channel: str, text: str, to: str = "", now: float | None = None, why: str = "",
             missing: dict[str, float] | None = None, every: float | None = None) -> bool:
        """``every``: this often instead of the channel's limit. ``missing``: buffs the line is about; the mind drops it when they are on by the time it is typed."""
        now = time.time() if now is None else now
        if now - link.said_at.get(channel, 0.0) < (CHANNEL_EVERY_S.get(channel, 2.0) if every is None else every):
            return False
        link.said_at[channel] = now
        args = {"channel": channel, "text": text, **({"to": to} if to else {}),
                **({"missing": missing} if missing else {})}
        self._send(link, {"kind": "say", "args": args, "why": why or "society"})
        self.phrases.heard(link.name, text, now, OWN_LINE_S)
        if link.state is not None:
            link.state.conversations.add(to or "*" + channel, link.name, text, channel, now)
        return True

    def _schedule(self, link: Link, channel: str, text: str | None, to: str, now: float, answering: dict,
                  then: list | None = None, tries: int = 0, after: float = 0.0) -> None:
        """``after``: so much later than an answer comes (the lines of one word, one after the other)."""
        if not text:
            for c in then or []:
                self._send(link, c)
            return
        busy = 1.5 if (link.status.get("play") or "") == "fight" else 1.0
        due = now + after + self.rng.uniform(*REACTION_S) * busy
        self.scheduled.append(Scheduled(due, link, channel, text, to, answering, list(then or []), tries))

    def _record(self, line: dict) -> None:
        day = time.strftime("%Y-%m-%d")
        (self.social_dir / "dialogs").mkdir(parents=True, exist_ok=True)
        append_line(self.social_dir / "dialogs" / f"{day}.jsonl", {"time": time.time(), **line})

    # ------------------------------------------------------------------

    def step(self, now: float | None = None) -> None:
        """Read what came, decide, send what is due."""
        now = time.time() if now is None else now
        for link in self.links:
            self._refresh(link)
            if link.talker is None:
                link.cursor.read()
                continue
            for event in link.cursor.read():
                if link.session is not None:
                    link.session.event(event, now)
                if self.recs is not None and self._recommends(link, event, now):
                    pass  # an ask for a recommendation: nobody else answers it
                elif self._fare(link, event, now):
                    pass  # an ask for the fare, or the answer to one
                elif link.clan_talk is not None and link.clan_talk.event(event, now):
                    self._party_line(link, event, now)
                elif self.parties and link.finder.event(event, now):
                    self._party_line(link, event, now)
                else:
                    self._event(link, event, now)
                if self.planner is not None:
                    self.planner.on_event(link, event, now)
            if self.planner is not None:
                self._planned(link, self.planner.step(link, now), now)
            if link.session is not None:
                self._session(link, now)
            self._lfp(link, now)
            if self.parties:
                self._party(link, now)
            if link.clan_talk is not None:
                if not self.parties:  # the party search does it itself
                    self._let_play(link, now)
                self._clan(link, now)
            self._market_shout(link, now)
            self._buff_reminder(link, now)
            for inviter, due in [i for i in link.invites if i[1] <= now]:
                # the status may be older than the invitation (2026-12-28: a member at the muster never answered one)
                shown = link.status.get("invited_by") == inviter and not link.status.get("party")
                if shown or now - due > REQUEST_S:
                    link.invites.remove((inviter, due))
                if shown:
                    self._invited(link, inviter, now)
            link.waiting = [w for w in link.waiting if w[1] > now]
            self._when_quiet(link, now)
        self._answers(now)
        self._favours(self.favours.step(now), now)
        self._favours(self.fares.step(self.links, now), now, "fare")
        if self.recs is not None:
            self._favours(self.recs.step(self.links, now), now, "recommend")
        for s in sorted([s for s in self.scheduled if s.due <= now], key=lambda s: s.due):
            self.scheduled.remove(s)
            channel = s.channel
            if self._say(s.link, channel, s.text, s.to, now, why=f"answer to {s.answering.get('speaker', '')}",
                         every=FAVOUR_EVERY_S if s.answering.get("backend") == "favours" else None):
                self._record({**s.answering, "agent": s.link.name, "answer": s.text})
            elif s.tries > 0:  # a word of the party talk waits for the channel, with what goes with it
                self.scheduled.append(replace(s, due=now + AGAIN_S, tries=s.tries - 1))
                continue
            for c in s.then:
                self._send(s.link, c)
        self.decided = {k: d for k, d in self.decided.items() if now - d[0] < 60.0}
        for link in self.links:
            if link.state is not None and self.rng.random() < 0.05:
                link.state.save()
                if link.clan_talk is not None:
                    link.clan_talk.memory.save()

    def run(self, every_s: float = 0.5) -> None:
        log.info("Society of %s", ", ".join(link.account for link in self.links))
        try:
            while True:
                self.step()
                time.sleep(every_s)
        finally:
            for link in self.links:
                if link.state is not None:
                    link.state.save()

    # ------------------------------------------------------------------

    def _event(self, link: Link, e: dict, now: float) -> None:
        kind = e.get("kind")
        for waited, _, commands in [w for w in link.waiting if w[0] == kind]:
            for c in commands:
                self._send(link, c)
            link.waiting = [w for w in link.waiting if w[0] != waited]
        if kind in ("directive_done", "directive_failed", "directive_replaced", "ack"):
            self._favours(self.favours.ended(link, e, now), now)
        if kind == "chat":
            self._chat(link, e, now)
        elif kind == "party_invite":
            link.invites.append((str(e.get("name") or ""), now + link.talker.persona.answers_in(self.rng)))
        elif kind == "trade_changed":
            link.trade_partner = str(e.get("player") or link.trade_partner)
        elif kind == "deal_done":
            self.market.done(link.name, str(e.get("player") or ""))
            self._deal_done(link, e, now)
        elif kind == "agent_started" or kind in ("directive_failed", "directive_done", "directive_replaced") \
                and e.get("what") == "deal":
            self.market.done(link.name)  # the command ended before the deal began, too
        elif kind == "trade_done" and e.get("done") and link.trade_partner:
            link.state.relations.note(link.trade_partner, "trade")
        elif kind in ("party_joined", "party_changed"):
            for name in e.get("members") or e.get("joined") or []:
                if name and name != link.name:
                    link.state.relations.note(name, "party")
        elif kind == "clan_changed":
            for name in e.get("joined") or []:
                if name and name != link.name:
                    link.state.relations.note(name, "clan")

    def _invited(self, link: Link, inviter: str, now: float) -> None:
        """An invitation: friends are taken by the agent itself; a stranger by the persona and the attitude."""
        attitude = link.state.relations.attitude(inviter)
        fellow = inviter in {other.name for other in self.links}  # the mind leaves the agents beside it to the society
        if attitude >= FRIEND_FROM and not fellow:
            return
        if self.parties and link.finder.expects(inviter, now):
            ok = True  # agreed on in whispers
        else:
            ok = fellow and self.own_talk and not self.parties \
                or link.finder.should_accept(attitude, friend=attitude >= FRIEND_FROM)
        self._send(link, {"kind": "accept_invite" if ok else "decline_invite", "args": {},
                          "why": f"invitation of {inviter} (attitude {attitude:+.2f})"})
        self._record({"agent": link.name, "speaker": inviter, "kind": "invitation", "answer": "yes" if ok else "no"})

    def _session(self, link: Link, now: float) -> None:
        """The end of the agent's session: its party hears a goodbye, then the market and out."""
        if link.status.get("time", 0) < now - 30.0:
            return  # not in the game
        for command in link.session.step(link.status, now):
            self._send(link, command)
        link.finder.leaving = link.session.ending

    def _party(self, link: Link, now: float) -> None:
        """The agent's own search for a party and its part in one."""
        for out in link.finder.step(now):
            if not isinstance(out, Say):
                self._send(link, out)
                continue
            text = out.text if out.exact else link.talker.finish(out.text, cut=False, smile=False)
            self._schedule(link, out.channel, text, out.to, now,
                           {"speaker": out.to, "channel": out.channel, "kind": out.kind, "backend": "party"},
                           list(out.then), tries=TRIES if out.kind == "party_talk" else 0)

    def _let_play(self, link: Link, now: float) -> None:
        """
        A clan member lives its own life: one that waits for its first directive is set free. The mind keeps the mode
        of a character for half an hour, so who logged in after a longer time stood where it was (2026-12-27: 19 of 19).
        """
        state = link.status
        if state.get("time", 0) < now - 30.0 or state.get("party") or now - link.freed_at < FREE_EVERY_S:
            return
        if any(d.get("kind") == "hold" and d.get("id") == "default" for d in state.get("directives") or []):
            link.freed_at = now
            self._send(link, {"kind": "free", "args": {}, "why": "no directive after the login: it plays by itself"})

    def _clan(self, link: Link, now: float) -> None:
        """The agent's clan talk: its lines go out as they are (a clan's name must not be mistyped)."""
        lines = 0  # to the clan in one go: one after the other, or the channel takes the first two only
        for out in link.clan_talk.step(now):
            if not isinstance(out, Say):
                self._send(link, out)
                continue
            after = lines * (CHANNEL_EVERY_S["clan"] + 1.0) if out.channel == "clan" else 0.0
            lines += out.channel == "clan"
            self._schedule(link, out.channel, out.text, out.to, now,
                           {"speaker": out.to, "channel": out.channel, "kind": out.kind, "backend": "clan"},
                           list(out.then), tries=TRIES if out.kind == "clan_talk" else 0,
                           after=after)

    def _party_line(self, link: Link, e: dict, now: float, kind: str = "party_heard") -> None:
        """A line the party search has taken: remembered like any other, answered by nobody else."""
        speaker, channel, text = (str(e.get(k) or "") for k in ("name", "channel", "text"))
        self.phrases.heard(speaker, text, now, OWN_LINE_S)
        if channel in ("whisper", "party"):
            link.state.conversations.add(speaker, speaker, text, channel, now)
            self._record({"agent": link.name, "speaker": speaker, "channel": channel, "text": text, "kind": kind})

    def _when_quiet(self, link: Link, now: float) -> None:
        """What was put off until the fight is over: "сідаємо після цих"."""
        left = []
        if link.situation.dead:
            link.quiet = []
            return
        for who, by, commands in link.quiet:
            if now > by:
                continue
            if link.situation.fight or not near(who, link.status) and now < by - QUIET_WAIT_S + 15.0:
                left.append((who, by, commands))
                continue
            for c in commands:
                self._send(link, c)
        link.quiet = left

    def _chat(self, link: Link, e: dict, now: float) -> None:
        if e.get("name") and str(e.get("channel")) != "announce":
            ours = e.get("own") or e["name"] in {other.name for other in self.links}
            self.phrases.heard(str(e["name"]), str(e.get("text") or ""), now, OWN_LINE_S if ours else 1.0)
        if e.get("own"):
            self.buffs.said(link.name, str(e.get("text") or ""))
        fellows = {other.name for other in self.links}
        if self.favours.hears(link, e, fellows, now):
            return  # each agent decides on it by itself
        channel, fellow = str(e.get("channel") or ""), e.get("name") in fellows
        # agents trade with each other as with players; without own_talk they say nothing else to each other
        trades = fellow and self.market_chat and not e.get("own") and (
            self.market.concerns(link, str(e.get("name")), str(e.get("text") or ""), now) if channel == "whisper"
            else channel in ("all", "shout", "trade") and classify(str(e.get("text") or ""))[0] == TRADE)
        if e.get("own") or fellow and not self.own_talk and not trades:
            return
        key = (str(e.get("name")), channel, str(e.get("text")), link.account if channel == "whisper" else "")
        # 2026-12-31 two agents told of one line more than 5 s apart, and it was answered twice: a line is new when one
        # who has told of it tells of it again
        at, told = self.decided.get(key, (0.0, set()))
        if now - at < SAME_LINE_S and link.account not in told:
            told.add(link.account)
            return
        self.decided[key] = (now, {link.account})
        hearers = []
        for other in self.links:
            if other.router is None or (channel == "whisper" and other is not link):
                continue
            if channel == "party" and other is not link and e.get("name") not in other.party:
                continue
            if channel in ("clan", "alliance") and other is not link and not _same_clan(other, link, channel):
                continue
            if channel == "all" and other is not link and e.get("name") not in other.near:
                continue  # the shout and trade chats are heard over the region
            routed = other.router.route(e)
            if routed.to != NOBODY:
                hearers.append((other, routed))
        for other, routed in hearers:
            other.state.conversations.add(routed.speaker, routed.speaker, routed.text, routed.channel, now)
            if routed.to == ME and routed.kind in (INSULT, THANKS, GREETING):
                other.state.relations.note(routed.speaker, {INSULT: "insult", THANKS: "thanks"}.get(routed.kind,
                                                                                                  "greeting"))
        if not hearers:
            return
        routed0 = hearers[0][1]
        line = {"speaker": routed0.speaker, "channel": channel, "text": routed0.text, "kind": routed0.kind,
                "intent": routed0.intent.name if routed0.intent else None}
        ours = e.get("name") in {other.name for other in self.links}
        if channel == "party" and ASKS_ON.search(routed0.text.lower()) \
                and any((o.status.get("rooms") or {}).get("answers") for o, _ in hearers):
            return  # "йдемо?": the play of the one who leads says why we stand
        if self._trade_talk(hearers, line, now) or trades:
            return
        if routed0.kind == PARTY_SEARCH and "?" in routed0.text and channel in ("all", "whisper") and not ours:
            able = [(o, r) for o, r in hearers if routed0.speaker in o.router.friends and routed0.speaker not in o.party
                    and (not o.party or o.status.get("party_leader") == "me")]
            if able:  # "паті є?" of a friend: one of us invites
                who, routed = self.rng.choice(able)
                routed.to, routed.kind, routed.intent = ME, COMMAND, Intent("invite")
                self._request([(who, routed)], {**line, "kind": COMMAND, "intent": "invite"}, now)
                return
        if not ours and asks_which_buff(routed0, hearers[0][0].status) and self._names_buffs(hearers, line, now):
            return
        if routed0.kind == COMMAND and not ours:  # its own agents talk (--own-talk), they do not order each other
            self._request(hearers, line, now)
            return
        if routed0.kind == TELLING:
            if not ours:
                self._told(hearers, line, now)
            return
        wanting = [(o, r) for o, r in hearers if o.talker.chooser.to_talk(
            o.talker.wants_to_answer(r), o.situation, to_me=r.to == ME, question=r.kind == QUESTION).speaks]
        if ours:  # agents talking with each other let the talk run out
            wanting = [(o, r) for o, r in wanting if self.guard.allows(o.name, r.speaker, r.kind, now)]
        if not wanting:
            self._record({**line, "agents": [o.name for o, _ in hearers], "answer": None})
            return
        weights = [0.2 + o.talker.trait("extraversion") for o, _ in wanting]
        who, routed = self.rng.choices(wanting, weights)[0]
        if ours:
            self.guard.answered(who.name, routed.speaker, now)
        out_channel, to = ("whisper", routed.speaker) if channel == "whisper" else (
            (channel, "") if channel in ("party", "clan", "alliance") else ("all", ""))
        request = who.talker.request(routed, who.status, now=now)
        backend = self.backends.get(who.name)
        if backend is not None and routed.kind in MANUAL_KINDS and (routed.to == ME or self.llm is not None):
            if isinstance(backend, LLMTalkerBackend):
                backend.role = who.role
            rid = backend.ask(request)
            self.asked[rid] = (who, routed, {**line, "backend": "llm" if self.llm is not None else "manual",
                                             "out": (out_channel, to)}, now + backend.wait_s)
            return
        self._schedule(who, out_channel, who.talker.words(request), to, now, {**line, "backend": "template"})

    def _request(self, hearers: list[tuple[Link, Routed]], line: dict, now: float) -> None:
        """A request: every agent it is for acts; one of them says so."""
        acted = []
        for link, routed in hearers:
            if routed.to not in (ME, PARTY):
                continue
            trusted = routed.speaker in link.party or routed.speaker in link.router.friends
            plan: Plan = self.mapper.plan(routed.intent, routed.speaker, link.status, trusted,
                                          link.state.relations.attitude(routed.speaker))
            for c in plan.commands:
                self._send(link, c)
            if plan.then_on:
                link.waiting.append((plan.then_on, now + THEN_WAIT_S, plan.then))
            if plan.then_quiet:
                link.quiet.append((routed.speaker, now + QUIET_WAIT_S, plan.then_quiet))
            acted.append((link, routed, plan))
        if not acted:
            return
        worded = [a for a in acted if a[2].answer]
        # one speaks: who does something about it, and of these the one who said the least lately
        speaking = [a for a in worded if (a[2].commands or a[1].to == ME) and not a[0].situation.dead] \
            or [a for a in worded if not a[0].situation.dead] or worded
        self.rng.shuffle(speaking)
        speaking.sort(key=lambda a: (  # where to go next is for the one who leads to answer
            not (a[2].answer.startswith("deeper") and a[0].situation.leads), self.phrases.spoke(a[0].name, now, 60.0)))
        record = {**line, "backend": "rules", "agents": [a[0].name for a in acted],
                  "commands": {a[0].name: [c["kind"] for c in a[2].commands + a[2].then + a[2].then_quiet] for a in acted}}
        if not speaking:
            self._record({**record, "answer": None})
            return
        link, routed, plan = speaking[0]
        reply = link.talker.chooser.to_request(plan.answer, link.situation, now, to_me=routed.to == ME, speaker=routed.speaker,
                                               text=routed.text, acts=bool(plan.commands or plan.then_quiet))
        record["how"] = reply.how
        text = None
        if reply.speaks:
            text = link.talker.words(link.talker.request(routed, link.status, reply.key, plan.args, now))
        if text is None:
            self._record({**record, "plan": plan.answer, "answer": None})
            return
        out = self._same_chat(link, routed)
        self._schedule(link, out[0], text, out[1], now,
                       {**record, "plan": reply.key})

    @staticmethod
    def _same_chat(link: Link, routed: Routed) -> tuple[str, str]:
        """Where an answer goes: (channel, to). A stranger does not hear the party's chat, who shouted is near."""
        if routed.channel == "whisper":
            return "whisper", routed.speaker
        if routed.channel in ("clan", "alliance"):
            return routed.channel, ""
        return ("party" if routed.channel == "party" or routed.speaker in link.party else "all"), ""

    def _recommends(self, link: Link, e: dict, now: float) -> bool:
        """An event for :class:`.Recommender`; whether it was an ask for a recommendation."""
        self._favours(self.recs.event(link, e, now), now, "recommend")
        if e.get("kind") in ("directive_done", "directive_failed", "directive_replaced", "ack"):
            self._favours(self.recs.ended(link, e, now), now, "recommend")
        said = self.recs.hears(link, e, {o.name for o in self.links}, now) if e.get("kind") == "chat" else None
        if said is None:
            return False
        self._party_line(link, e, now, "rec_heard")
        self._favours(said, now, "recommend")
        return True

    def _fare(self, link: Link, e: dict, now: float) -> bool:
        """An event for :class:`.FareTalk`; whether it was a line of that talk."""
        self._favours(self.fares.event(link, e, now), now, "fare")
        said = self.fares.hears(link, e, {o.name for o in self.links}, now) if e.get("kind") == "chat" else None
        if said is None:
            return False
        self._party_line(link, e, now, "fare_heard")
        self._favours(said, now, "fare")
        return True

    def _favours(self, answers: list[Answer], now: float, intent: str = "buff") -> None:
        """What :class:`.Favours` (buffs for a player outside the party) and :class:`.Recommender` do and say."""
        for a in answers:
            line = {"speaker": a.routed.speaker, "channel": a.routed.channel, "text": a.routed.text, "kind": COMMAND,
                    "intent": intent, "backend": "favours", "plan": a.key or a.command["kind"]}
            if a.command:
                self._send(a.link, a.command)
                self._record({**line, "agent": a.link.name, "answer": None})
                continue
            channel, to = self._same_chat(a.link, a.routed)
            talker = a.link.talker
            request = talker.request(a.routed, a.link.status, a.key, a.args, now=now)
            # a line with a sum and a town in it goes out whole
            words = talker.finish(talker.backend.answer(request), cut=False, smile=False) if a.args else talker.words(request)
            self._schedule(a.link, channel, words, to, now, line, tries=TRIES)

    def _told(self, hearers: list[tuple[Link, Routed]], line: dict, now: float) -> None:
        """A member tells how it is with it: what follows for us, and a word of one of us, or none."""
        what, speaker = line["intent"], line["speaker"]
        ours = [(o, r) for o, r in hearers if r.to in (ME, PARTY) and (speaker in o.party or r.to == ME)]
        if not ours:
            return
        if what == "low_mana":
            self.buffs.no_mana(speaker, now, NO_MANA_S)
        elif what in ("ready", "back"):  # told to stand until now: on
            for link, routed in ours:
                if link.status.get("play") == ASKED_REST:
                    self._send(link, {"kind": "stand", "args": {}, "why": f"{speaker} is {what}"})
                if link.situation.held:
                    plan = self.mapper.plan(Intent("pull"), speaker, link.status, True, link.state.relations.attitude(speaker))
                    for c in plan.commands:
                        self._send(link, c)
        self.rng.shuffle(ours)
        ours.sort(key=lambda a: self.phrases.spoke(a[0].name, now, 60.0))
        link, routed = ours[0]
        reply = link.talker.chooser.to_telling(what, link.situation, now, to_me=routed.to == ME)
        text = link.talker.words(link.talker.request(routed, link.status, reply.key, now=now)) if reply.speaks else None
        record = {**line, "backend": "rules", "agents": [o.name for o, _ in ours], "how": reply.how}
        if text is None:
            self._record({**record, "answer": None})
            return
        out = ("whisper", speaker) if routed.channel == "whisper" else ("party", "")
        self._schedule(link, out[0], text, out[1], now, record)

    def _names_buffs(self, hearers: list[tuple[Link, Routed]], line: dict, now: float) -> bool:
        """"Який баф спав?" of a member: one of us that misses any names them; nobody sits down or comes for it."""
        speaker = line["speaker"]
        asked = [(o, r) for o, r in hearers if r.to in (ME, PARTY) and speaker in o.party and not o.situation.dead]
        self.rng.shuffle(asked)
        asked.sort(key=lambda a: -self.buffs.asked_at(a[0].name))  # first the one whose reminder it was
        for link, routed in asked:
            text = self.buffs.names(link.name, link.status, speaker, now)
            text = text and link.talker.finish(text, cut=False)
            if text:
                out = ("whisper", speaker) if routed.channel == "whisper" else ("party", "")
                self._schedule(link, out[0], text, out[1], now, {**line, "backend": "rules", "agents": [link.name]})
                return True
        return False

    def _planned(self, link: Link, commands: list[dict], now: float) -> None:
        """The model's commands: a line through the channel's limits, the rest as they are."""
        for command in commands:
            if link.session is not None and link.session.ending and command["kind"] != "say":
                continue
            if link.session is not None and command["kind"] in SESSION_BUSINESS:
                continue
            if self.parties and (command["kind"] in PARTY_TIES
                                 or link.finder.busy and command["kind"] in PARTY_BUSINESS):
                continue
            if command["kind"] in ("recommend", "give_fare"):
                continue  # the rules decide on it
            if command["kind"] == "buff_player":
                player = str(command["args"].get("player") or "")
                if self.favours.planned(link, player, {o.name for o in self.links if o is not link and _same_clan(o, link)}, now):
                    self._send(link, {**command, "ttl": 60, "args": {"player": player, "volunteer": True}})
                continue
            if command["kind"] == "say":
                a = command["args"]
                if a["channel"] == "whisper" and self.market.speaks(link, a.get("to", ""), a["text"], now):
                    continue  # the price is the market talk's
                if TARGET_TOLD.search(a["text"].lower()) or not link.talker.chooser.takes(a["text"], now):
                    continue  # which monster it takes everybody sees; and nothing twice
                if a["channel"] == "party" and stops(a["text"]):
                    continue  # the leader would stand until somebody says «веди», and the model never does
                self._say(link, a["channel"], a["text"], a.get("to", ""), now, why=f"llm: {command.get('why', '')}")
            else:
                self._send(link, command)

    def _answers(self, now: float) -> None:
        """The answers of the manual or the model's backend; late or failed ones are the templates'."""
        for rid, (link, routed, line, by) in list(self.asked.items()):
            backend = self.backends[link.name]
            text = backend.answered(rid)
            why = backend.gave_up(rid) if text is None else ""
            if text is None and not why and now < by:
                continue
            del self.asked[rid]
            if text is None and hasattr(backend, "forget"):
                backend.forget(rid)
            if text and not link.talker.chooser.takes(text, now):  # it only proposes: that was said a moment ago
                text, why = None, "said before"
            if text and self.llm is not None and line["out"][0] == "party" and stops(text):
                text, why = None, "it stops the party"
            if text is None:  # nobody answered in time, or the model failed: the template speaks
                text, line = link.talker.backend.answer(link.talker.request(routed, link.status, now=now)), {
                    **line, "backend": f"template ({line['backend']}: {why or 'late'})"}
            channel, to = line.pop("out")
            self._schedule(link, channel, link.talker.finish(text), to, now, line)

    def _trade_talk(self, hearers: list[tuple[Link, Routed]], line: dict, now: float) -> bool:
        """A trade line or a whisper in a haggling: the market talk answers (:mod:`.market_talk`)."""
        speaker = line["speaker"]
        if line["channel"] == "whisper":
            link = hearers[0][0]
            outs = [(link, self.market.whisper(link, speaker, line["text"], now))]
        elif line["kind"] == TRADE:
            outs = self.market.offers([link for link, _ in hearers], speaker, line["text"], now)
        else:
            return False
        heard = any(text == "" for _, text in outs)
        outs = [(link, text) for link, text in outs if text]
        for link, text in outs:
            text = self.market.names_place(link, speaker, text)
            deal = self.market.agreed(link, speaker, now)
            self._schedule(link, "whisper", link.talker.finish(text, cut=False), speaker, now,
                           {**line, "backend": "market", "agents": [link.name]}, [deal] if deal else None, tries=TRIES)
            if deal is not None:
                self._record({**line, "agent": link.name, "kind": "deal_agreed", "deal": deal["args"]})
        return bool(outs) or heard

    def _deal_done(self, link: Link, e: dict, now: float) -> None:
        """After a deal: the attitude, a word to the partner, a warning about a cheat for everybody."""
        player, status = str(e.get("player") or ""), str(e.get("status") or "")
        if not player:
            return
        if status == "done":
            link.state.relations.note(player, "deal")
        elif status == "cheated":
            link.state.relations.note(player, "cheated_me", "кидала")
            for other in self.links:  # who stands near hears the warning
                if other is not link and other.state is not None and other.name in link.near:
                    other.state.relations.note(player, "heard_scam", "кажуть, кидала")
            warning = link.talker.finish(f"обережно, {player} кидала", smile=False)
            if warning:
                self._say(link, "all", warning, now=now, why="a cheat")
        if e.get("caught"):  # its own trick seen through: the partner trusts it less, and so do those who heard
            link.state.relations.note(player, "caught_me_tricking")
            for other in self.links:
                if other is not link and other.state is not None and player in other.near:
                    other.state.relations.note(link.name, "heard_scam", "хитрує в трейді")
        text = link.talker.finish(deal_words(e, self.rng), smile=status == "done")
        if text:
            self._schedule(link, "whisper", text, player, now, {"speaker": player, "kind": "deal_done",
                                                               "status": status})
        self._record({"agent": link.name, "speaker": player, "kind": "deal_done", **{
            k: e.get(k) for k in ("status", "trick", "caught", "note", "give", "take")}})

    def _market_shout(self, link: Link, now: float) -> None:
        if not self.market_chat or link.status.get("party") or link.session is not None and link.session.ending or link.status.get("time", 0) < now - 30.0:
            return
        for told, kind in ((self.market.news(link, now), "commission"), (self.market.asks_seller(link, now), "shots")):
            if told is not None:
                player, line = told
                self._schedule(link, "whisper", link.talker.finish(line, cut=False), player, now, {"speaker": player, "kind": kind})
        text = link.talker.finish(self.market.shout(link, now), cut=False)
        if text:  # the server lets the trade chat to level 20 on; under it the character says it around
            channel = "trade" if int(link.status.get("level") or 0) >= TRADE_CHAT_LEVEL else "all"
            self._say(link, channel, text, now=now, why="the market")

    def _buff_reminder(self, link: Link, now: float) -> None:
        """"Баф злетів" to the party's buffer in a pause, "дяк" after the rebuff (:mod:`.buffs`)."""
        if not link.status.get("party") or link.status.get("time", 0) < now - 30.0:
            return  # no party, or a status from before a stop
        text = link.talker.finish(self.buffs.line(link.name, link.status, now))
        missing = self.buffs.wanted(link.name)  # none: these are thanks
        if text and missing:
            self.buffs.typed(link.name, text)
        if text and self._say(link, "party", text, now=now, why="buff reminder", missing=missing):
            self._record({"speaker": link.name, "channel": "party", "text": text, "kind": "buff_reminder",
                          "agent": link.name})

    def _lfp(self, link: Link, now: float) -> None:
        if self.parties or not self.lfp or link.status.get("party") or (link.status.get("step") or [""])[-1] not in ("hold", "free"):
            return
        text = link.finder.lfp_line(link.status, link.role, now)
        if text:
            self._say(link, "shout", text, now=now, why="looking for a party")

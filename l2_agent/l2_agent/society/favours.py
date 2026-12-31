"""
Buffs asked for by a player outside the party (:class:`Favours`): "бафніть, будь ласка" in the open chat, "Rika, бафни"
to one by its name, a whisper. By rules, without the language model; a player and another agent are answered alike.

Every agent that heard the line decides for itself. Called by its name it always answers: it buffs, or says why not.
An ask to all is taken by who can buff, is free and likes to: each waits a moment of its own, and lets it be when
somebody else has answered or casts already; nobody else says a word. Whether it likes to is up to the persona and to
what it knows of the player. The buffing itself is the action ``buff_player`` (:mod:`l2_agent.mind.favour`), and what is
said follows from how that ended: nothing is promised that cannot be done.

2026-12-31 the owner asked in Gludin: three healers without anything to do heard it, one refused in its party's chat.
"""

from __future__ import annotations

import random
import re
import uuid
from dataclasses import dataclass, field

from ..mind.favour import AGAIN_S, ANOTHERS, AWAY, DONE, FAR, FIGHT, HURT, LATELY, MANA, STORE, keeps
from .buffs import BUFFS
from .intents import REFUSE_BELOW
from .router import ME, Routed, asks_buff, called, skeleton

#: the orc shamans' chants are for their party only
PARTY_ONLY = frozenset({49, 50, 51, 52, 115, 116})
#: the chats an ask from outside the party comes in
CHANNELS = ("all", "shout", "whisper", "clan", "alliance")
#: seconds before one called by its name acts, and before one of all does
NAMED_S, ANYBODY_S = (1.0, 3.0), (2.0, 9.0)
#: the model may buff who asked so short ago ...
ASKED_S = 180.0
#: ... or, unasked, a friend or one of the clan it meets, so seldom
MET_S = 3600.0
#: a player another agent was sent to buff this short ago is left to that one
TAKEN_S = 30.0
#: how an action that does not end is given up
GIVES_UP_S = 90.0
#: another agent is heard so seldom: two of them must not ask one another all day
FELLOW_AGAIN_S = 900.0
#: "ok", "зараз", "лови", "+" of another one in the same chat: the ask is taken
TAKEN = re.compile(r"^(ok|oki|okei|zaraz|sek\w*|trimai|lovi|hodi|idi|idu|pidii?di\w*|stii?|davai|\+)\b|\b(re)?baf")

#: how the action ended -> the words for one who was called by its name
ENDS = {FIGHT: "favour_fight", MANA: "favour_mana", AWAY: "favour_far", STORE: "favour_store", LATELY: "favour_lately"}


@dataclass
class Ask:
    """One ask as one agent heard it."""

    link: object
    routed: Routed
    named: bool
    heard: float
    due: float
    #: the refusal it answers with, ``""``: it buffs
    refusal: str = ""
    #: the action sent for it
    id: str = ""
    worded: bool = False


@dataclass
class Answer:
    """What the society sends: a command, or a line (a key of the bank) into the chat the ask came in."""

    link: object
    routed: Routed
    key: str = ""
    command: dict = field(default_factory=dict)


class Favours:
    """What the agents do about an ask for buffs from outside their parties."""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self.asks: list[Ask] = []
        #: (agent, other agent) -> when that one was last heard asking
        self._fellows: dict[tuple[str, str], float] = {}
        #: (agent, player) -> when it gave that one buffs
        self._given: dict[tuple[str, str], float] = {}
        #: (agent, player) -> when it heard that one ask, and when the model last sent it there unasked
        self._heard: dict[tuple[str, str], float] = {}
        self._met: dict[tuple[str, str], float] = {}
        #: (agent, player) -> when the model's order for that one went out, however it ended
        self._ordered: dict[tuple[str, str], float] = {}
        #: player -> (agent sent to buff it, when)
        self._sent: dict[str, tuple[str, float]] = {}

    # -- what is heard ------------------------------------------------------------------------------------------------

    def hears(self, link, e: dict, fellows: set[str], now: float) -> bool:
        """A chat line ``link`` heard; whether it was such an ask (then nothing else answers it)."""
        speaker, channel, text = (str(e.get(k) or "") for k in ("name", "channel", "text"))
        if e.get("own") or not speaker or channel not in CHANNELS:
            return False
        asks = asks_buff(text)
        if self.asks and not asks and channel != "whisper" and TAKEN.search(skeleton(text)):
            for ask in self.asks:  # somebody else has taken it
                if ask.link is link and not ask.named and not ask.id and ask.routed.speaker != speaker \
                        and ask.routed.channel == channel:
                    ask.due = 0.0
        if not asks or speaker in link.party:
            return False  # its own party's asks are the party play's
        self._heard = {k: t for k, t in self._heard.items() if now - t < ASKED_S}
        self._heard[link.name, speaker] = now
        whom = called(text, link.name, link.near | fellows - {speaker})
        named = channel == "whisper" or whom == link.name
        if whom is not None and not named:
            return True  # to somebody else
        if speaker in fellows:
            if now - self._fellows.get((link.name, speaker), -1e9) < FELLOW_AGAIN_S:
                return True
            self._fellows[link.name, speaker] = now
        if any(a.link is link and a.routed.speaker == speaker for a in self.asks):
            return True  # at it already
        if channel not in ("whisper", "all") and speaker not in link.near and not named:
            return True  # shouted from somewhere else
        lately = now - self._given.get((link.name, speaker), -1e9) < AGAIN_S
        refusal = "favour_lately" if lately else self.refusal(link, speaker, named)
        if refusal and not named:
            return True
        routed = Routed(speaker, channel, text, ME, "command")
        self.asks.append(Ask(link, routed, named, now, now + self.rng.uniform(*(NAMED_S if named else ANYBODY_S)), refusal))
        return True

    def refusal(self, link, speaker: str, named: bool) -> str:
        """Why it does not (a key of the bank); ``""``: it does."""
        status, cls = link.status, int(link.status.get("class_id") or 0)
        if status.get("dead"):
            return "dead"
        if cls in PARTY_ONLY:
            return "favour_party_only"
        if cls not in BUFFS.givers:
            return "not_my_role"
        attitude = link.state.relations.attitude(speaker)
        if attitude < REFUSE_BELOW:
            return "refuse_angry"
        busy = self.busy(link)
        if busy:
            return busy
        return "" if self.rng.random() < self.likes_to(link, attitude, named) else "favour_no"

    def planned(self, link, player: str, clan: set[str], now: float) -> bool:
        """
        Whether the model's order to buff ``player`` is carried out. 2026-12-31, 10:30 to 12:50: 680 of 692 such orders were
        the model's, most of them for its own party, whom the healer's play buffs anyway, and 74 of them ended with all buffs
        given; 183 went to a player it had buffed less than five minutes before.
        """
        me, status = (link.name, player), link.status
        cls = int(status.get("class_id") or 0)
        if cls not in BUFFS.givers or cls in PARTY_ONLY or status.get("dead") or self.busy(link) \
                or player == link.name or player in link.party:
            return False
        if not any(p.get("name") == player and (p.get("distance") or 0) <= FAR for p in status.get("players") or []):
            return False
        if now - max(self._given.get(me, -1e9), self._ordered.get(me, -1e9)) < AGAIN_S or self._anothers(link, player, now) \
                or any(a.link is link and a.routed.speaker == player for a in self.asks):
            return False
        if now - self._heard.get(me, -1e9) >= ASKED_S:
            if player not in clan | link.state.relations.friends() or now - self._met.get(me, -1e9) < MET_S:
                return False
            self._met = {k: t for k, t in self._met.items() if now - t < MET_S}
            self._met[me] = now
        self._ordered = {k: t for k, t in self._ordered.items() if now - t < AGAIN_S}
        self._ordered[me], self._sent[player] = now, (link.name, now)
        return True

    def _anothers(self, link, player: str, now: float) -> bool:
        """Whether another agent was sent to buff the player a moment ago."""
        who, at = self._sent.get(player, ("", -1e9))
        return who not in ("", link.name) and now - at < TAKEN_S

    @staticmethod
    def busy(link) -> str:
        status, situation = link.status, link.situation
        if situation.fight or any((m.get("hp") if m.get("hp") is not None else 100) < HURT * 100
                                  and (m.get("distance") or 0) <= FAR for m in status.get("party") or []):
            return "favour_fight"
        if status.get("store") or status.get("trade"):
            return "favour_busy"
        return "favour_mana" if situation.mana <= keeps(bool(status.get("party"))) else ""

    @staticmethod
    def likes_to(link, attitude: float, named: bool) -> float:
        """The chance that it gives buffs to one outside its party."""
        kind = link.talker.trait("agreeableness")
        return min(max(0.35 + 0.6 * kind + 0.4 * attitude + (0.15 if named else 0.0), 0.05), 0.97)

    # -- what is done -------------------------------------------------------------------------------------------------

    def step(self, now: float) -> list[Answer]:
        out, left = [], []
        for ask in self.asks:
            if ask.id:
                if now - ask.due < GIVES_UP_S:
                    left.append(ask)
                elif ask.named and not ask.worded:
                    out.append(Answer(ask.link, ask.routed, "favour_busy"))
            elif not ask.due:
                pass  # another one took it
            elif now < ask.due:
                left.append(ask)
            else:
                if not ask.named and self._anothers(ask.link, ask.routed.speaker, now):
                    continue
                refusal = ask.refusal or self.busy(ask.link)
                if refusal:
                    if ask.named:
                        out.append(Answer(ask.link, ask.routed, refusal))
                    continue
                ask.id = f"s{int(now)}-{uuid.uuid4().hex[:6]}"
                self._sent = {p: s for p, s in self._sent.items() if now - s[1] < TAKEN_S}
                self._sent[ask.routed.speaker] = ask.link.name, now
                out.append(Answer(ask.link, ask.routed, command={
                    "id": ask.id, "kind": "buff_player", "ttl": 60, "why": f"{ask.routed.speaker} asked for buffs",
                    "args": {"player": ask.routed.speaker, **({} if ask.named else {"volunteer": True})}}))
                near = ask.routed.channel == "all" or ask.routed.speaker in ask.link.near  # else it may be too far
                if ask.named and near and self.rng.random() < 0.3 + 0.6 * ask.link.talker.trait("extraversion"):
                    ask.worded = True
                    out.append(Answer(ask.link, ask.routed, "favour_yes"))
                left.append(ask)
        self.asks = left
        return out

    def ended(self, link, e: dict, now: float) -> list[Answer]:
        """The action came to its end: the word that goes with it."""
        ask = next((a for a in self.asks if a.id and a.link is link and a.id in (e.get("id"), e.get("command_id"))), None)
        if ask is None or e.get("kind") == "ack" and e.get("ok"):
            return []
        self.asks.remove(ask)
        note = str(e.get("note") or "")
        if e.get("kind") == "directive_done" and note.startswith(DONE):
            self._given = {k: t for k, t in self._given.items() if now - t < AGAIN_S}
            self._given[link.name, ask.routed.speaker] = now
            return [] if ask.worded else [Answer(link, ask.routed, "favour_done")]
        if not ask.named or note.startswith(ANOTHERS):
            return []
        return [Answer(link, ask.routed, next((key for end, key in ENDS.items() if note.startswith(end)), "favour_cannot"))]

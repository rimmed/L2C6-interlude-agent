"""
Recommendations between players, the blue name (:class:`Recommender`): whom an agent recommends, when, and what it says to
one who asks. By rules, without the language model; a player and another agent are treated alike.

A good deed leaves a :class:`Merit` with the one who did it, half of it gone every day. :class:`RecWish` weighs what is owed
with the attitude and the persona. Many players never think of recommendations, so a part of the agents seldom do. Who wants
to give waits for a good moment: not in a fight, the other in sight. The giving is the action ``recommend``
(:mod:`l2_agent.mind.recommend`). "Рекніть плз" is heard by a friend, a stranger is mostly refused; "рек за рек" is
agreed on now and then, and who is not honest may take and not give back.

The aim is about one recommendation an agent a day (``python -m l2_agent.testing.recs_sim``): if all gave the nine the server
lets them, most names would be blue in two months and the colour would say nothing.
"""

from __future__ import annotations

import random
import uuid
from collections.abc import Iterable
from dataclasses import asdict, dataclass

from ..mind.recommend import ALREADY, AWAY, BUSY, DONE, FIGHT, FLAGGED, IS_FULL, LEAST_LEVEL, NONE_LEFT, SILENT, YOUNG
from ..roles import role_of
from .favours import CHANNELS, Answer
from .intents import REFUSE_BELOW
from .memory import FRIEND_FROM, Person
from .router import ALL, COMMAND, FAREWELL, ME, Routed, asks_recommend, called, classify

#: what a deed is worth when it is done
WEIGHTS = {"raised": 0.60, "gift": 0.40, "buffed": 0.40, "healed": 0.40, "raid": 0.35, "rift": 0.35, "recommended": 0.35,
           "party": 0.25, "clan": 0.25, "crafted": 0.15, "deal": 0.10}
#: ... and this on top in a party for its healer, its tank and its leader
KEY_MEMBER = 0.15
DAY_S = 86400.0
#: gratitude halves in this; less than LEAST is forgotten
HALF_LIFE_S, LEAST = DAY_S, 0.02
#: the wish: what the attitude, the agreeableness and the mood of the moment add
ATTITUDE, KINDNESS, MOOD = 0.2, 0.3, 0.1
#: an ask adds this; an exchange is the other's recommendation as well
ASKED_BY_FRIEND, ASKED, EXCHANGE = 0.35, 0.10, 0.30
#: it gives from this wish on, and the last one it has only from the second
THRESHOLD, LAST_ONE = 0.50, 0.65
#: the same player again only after this (the server: once between two 13:00)
AGAIN_S = 20 * 3600.0
#: in a party so long together is a merit
TOGETHER_S = 1800.0
#: seconds before it gives; for one of its party it waits for a pause, or for the end of the party
GIVES_S, IN_PARTY_S = (2.0, 10.0), (60.0, 1800.0)
#: not a good moment: looked again after this
LATER_S = (5.0, 15.0)
#: a player who left is waited for so long, who asked only so long, and a promised exchange so long
WAITS_S, ASK_WAITS_S, PROMISE_S = DAY_S, 60.0, 600.0
#: an action that does not end is given up, and so many tries in vain end it
GIVES_UP_S, TRIES = 90.0, 5
#: who asks again within this is not answered
BEGS_S = 3600.0
#: a status older than this is of one who is not in the game
STALE_S = 30.0
#: a member this near is in sight (the client is told of who is about so far away)
SIGHT = 2000.0
#: seen by an event this short ago counts as in sight (the status names only the nearest eight)
SEEN_S = 30.0
#: under this share of HP a member needs the eyes of all
DYING = 30
#: honest enough to give back whatever comes; under it, the chance falls to none at 0
HONEST = 0.4

#: why it does not give -> the words for who asked
WORDS = {YOUNG: "rec_young", NONE_LEFT: "rec_none", ALREADY: "rec_already", IS_FULL: "rec_full", AWAY: "rec_far",
         FIGHT: "rec_fight", BUSY: "rec_fight"}
#: ends after which it tries again when the moment is better
FOR_NOW = (FIGHT, BUSY, AWAY, SILENT)
#: the history's words for what it was
REASONS = {"asked": "asked", "exchange": "rec for rec"}


@dataclass
class Merit:
    """One good deed of a player."""

    kind: str
    weight: float
    at: float

    def worth(self, now: float) -> float:
        return self.weight * 0.5 ** (max(now - self.at, 0.0) / HALF_LIFE_S)


def merits(person: Person) -> list[Merit]:
    return [Merit(**m) for m in person.merits]


def owes(person: Person, now: float) -> float:
    """The gratitude to this player."""
    return sum(m.worth(now) for m in merits(person))


def credit(person: Person, kind: str, now: float, more: float = 0.0) -> None:
    """A deed of this player. The same kind again is the same merit, made new: a deal an hour makes nobody a saint."""
    kept = [m for m in merits(person) if m.kind != kind and m.worth(now) >= LEAST]
    person.merits = [asdict(m) for m in (*kept, Merit(kind, round(WEIGHTS[kind] + more, 3), now))]


@dataclass(frozen=True)
class RecWish:
    """Whether one player would recommend another; knows nothing of the game."""

    gratitude: float
    attitude: float
    agreeableness: float = 0.5
    extraversion: float = 0.5
    conscientiousness: float = 0.5
    honesty: float = 0.5
    level: int = 40
    left: int = 9
    #: seconds since it recommended the same player
    since: float = float("inf")

    @classmethod
    def of(cls, link, person: Person, now: float) -> RecWish:
        t = link.talker.trait
        return cls(owes(person, now), person.attitude, t("agreeableness"), t("extraversion"), t("conscientiousness"),
                   t("honesty"), int(link.status.get("level") or 0), int((link.status.get("recs") or {}).get("left") or 0),
                   now - person.gave_rec if person.gave_rec else float("inf"))

    def refusal(self) -> str:
        """What forbids it whatever the merits, ``""``."""
        if self.attitude <= REFUSE_BELOW:
            return "dislikes"
        if self.level < LEAST_LEVEL:
            return YOUNG
        if self.since < AGAIN_S:
            return ALREADY
        return NONE_LEFT if self.left <= 0 else ""

    def score(self, asked: float = 0.0, mood: float = 0.0) -> float:
        return self.gratitude + asked + ATTITUDE * self.attitude + KINDNESS * (self.agreeableness - 0.5) + mood

    def wants(self, asked: float = 0.0, mood: float = 0.0) -> bool:
        return not self.refusal() and round(self.score(asked, mood), 3) >= (LAST_ONE if self.left == 1 else THRESHOLD)

    def remembers(self, rng: random.Random) -> bool:
        """Whether it thinks of recommending at all after a deed: the sociable and the careful do, others seldom."""
        return rng.random() < min(max(1.6 * (self.extraversion + self.conscientiousness) - 1.3, 0.03), 0.9)

    def keeps_word(self, rng: random.Random) -> bool:
        return self.honesty >= HONEST or rng.random() < self.honesty / HONEST


@dataclass
class Thought:
    """An agent is about to recommend a player."""

    link: object
    player: str
    why: str
    due: float
    until: float
    mood: float = 0.0
    #: the ask it answers, ``None``: it does it by itself
    routed: Routed | None = None
    asked: float = 0.0
    #: a promise: the wish is not asked again
    sure: bool = False
    #: the action sent for it, and when
    id: str = ""
    sent: float = 0.0
    tries: int = 0


class Recommender:
    """The recommendations of all agents of a society."""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self.thoughts: list[Thought] = []
        #: agent -> member -> since when they are in a party, and the members whose half hour is counted
        self._together: dict[str, dict[str, float]] = {}
        self._counted: set[tuple[str, str]] = set()
        #: (agent, player) -> the gratitude it has thought over, and when
        self._judged: dict[tuple[str, str], tuple[float, float]] = {}
        #: (agent, player) -> until when the other's part of an exchange is waited for
        self._promised: dict[tuple[str, str], float] = {}
        self._begged: dict[tuple[str, str], float] = {}
        self._seen: dict[tuple[str, str], float] = {}
        #: agent, "raid" / "rift" -> the trip that is counted
        self._trips: dict[tuple[str, str], float] = {}

    # -- what happens -------------------------------------------------------------------------------------------------

    def event(self, link, e: dict, now: float) -> list[Answer]:
        """An event of the agent: who has earned something."""
        kind, name = e.get("kind"), str(e.get("name") or e.get("player") or "")
        if kind == "player_near" and name:
            self._seen[link.name, name] = now
        elif kind == "helped" and e.get("how") in WEIGHTS:
            how = str(e["how"])
            nudge = {"raised": "raised_me", "healed": "healed_me", "buffed": "buffed_me"}.get(how)
            self._deed(link, name, how, now, nudge)
        elif kind == "trade_done" and e.get("done") and e.get("gift"):
            self._deed(link, name, "gift", now, "gift")
        elif kind == "deal_done" and e.get("status") == "done" and e.get("give") and e.get("take"):
            self._deed(link, name, "deal", now)
        elif kind == "recommended":
            return self._recommended(link, name, now)
        elif kind == "chat" and e.get("channel") == "party" and classify(str(e.get("text") or ""))[0] == FAREWELL:
            self._parting(link, None if e.get("own") else name, now)
        return []

    def _deed(self, link, name: str, kind: str, now: float, nudge: str | None = None, more: float = 0.0,
              within: tuple[float, float] = GIVES_S) -> None:
        if not name or name == link.name or name in self._own(link):
            return
        person = link.state.person(name)
        credit(person, kind, now, more)
        if nudge:
            link.state.relations.note(name, nudge)
        self._think(link, name, kind, now, within)

    def _think(self, link, name: str, why: str, now: float, within: tuple[float, float] = GIVES_S) -> None:
        """Does it come to its mind, and would it? The mood of the moment is drawn here, once for a deed."""
        me = (link.name, name)
        if any(t.link is link and t.player == name for t in self.thoughts):
            return
        wish = RecWish.of(link, link.state.person(name), now)
        before, at = self._judged.get(me, (0.0, 0.0))
        if now - at < AGAIN_S and wish.gratitude <= before + 0.05:
            return  # thought over already, nothing new
        self._judged[me] = (wish.gratitude, now)
        mood = self.rng.uniform(-MOOD, MOOD)
        if wish.remembers(self.rng) and wish.wants(mood=mood):
            self.thoughts.append(Thought(link, name, why, now + self.rng.uniform(*within), now + WAITS_S, mood))

    def _recommended(self, link, name: str, now: float) -> list[Answer]:
        """Somebody has recommended the agent: a word of thanks, and its part of an exchange."""
        if not name or name in self._own(link):
            return []
        person = link.state.person(name)
        person.got_rec = now
        link.state.relations.note(name, "recommended_me")
        promised = self._promised.pop((link.name, name), 0.0) > now
        if promised:
            if RecWish.of(link, person, now).keeps_word(self.rng):  # else it took it and is silent
                self.thoughts = [t for t in self.thoughts if t.id or t.link is not link or t.player != name]
                self.thoughts.append(Thought(link, name, "exchange", now + self.rng.uniform(*GIVES_S), now + PROMISE_S, sure=True))
            return []
        credit(person, "recommended", now)
        self._think(link, name, "recommended", now)
        if self.rng.random() < 0.3 + 0.6 * link.talker.trait("extraversion"):
            return [Answer(link, self._whisper(name), "rec_got")]
        return []

    def _parting(self, link, name: str | None, now: float) -> None:
        """Somebody says goodbye to the party (``None``: the agent): who is to be recommended before is now."""
        for t in self.thoughts:
            if t.link is link and not t.id and t.player in link.party and name in (None, t.player):
                t.due = min(t.due, now + self.rng.uniform(*GIVES_S))

    def _company(self, link, now: float) -> None:
        """The party: half an hour together, a raid boss killed, the Rift gone through."""
        party = {m["name"]: m for m in link.status.get("party") or [] if m.get("name") and m["name"] not in self._own(link)}
        since = self._together.setdefault(link.name, {})
        for name in [n for n in since if n not in party]:
            del since[name]
            self._counted.discard((link.name, name))
            self._left(link, name, now)
        for name, m in party.items():
            if now - since.setdefault(name, now) >= TOGETHER_S and (link.name, name) not in self._counted:
                self._counted.add((link.name, name))
                key = m.get("leader") or role_of(int(m.get("class_id") or 0)) in ("healer", "tank")
                self._deed(link, name, "party", now, more=KEY_MEMBER if key else 0.0, within=IN_PARTY_S)
        raid, rift = link.status.get("raid") or {}, (link.status.get("rift") or {}).get("trip") or {}
        for kind, trip, good in (("raid", raid, "killed"), ("rift", rift, "done")):
            began = float(trip.get("began") or 0.0)
            if trip.get("phase") == "over" and self._trips.get((link.name, kind)) != began:
                self._trips[link.name, kind] = began
                for name in party if trip.get("why") == good else ():
                    self._deed(link, name, kind, now, within=(GIVES_S[0], 60.0))
        helped = getattr(link.clan_talk, "helped", None) or []
        while helped:
            self._deed(link, helped.pop(), "clan", now)

    def _left(self, link, name: str, now: float) -> None:
        """No longer in one party: a moment later each goes its way."""
        for t in self.thoughts:
            if t.link is link and t.player == name and not t.id:
                t.due = min(t.due, now + self.rng.uniform(*GIVES_S))

    # -- who asks -----------------------------------------------------------------------------------------------------

    def hears(self, link, e: dict, fellows: Iterable[str], now: float) -> list[Answer] | None:
        """A chat line; ``None``: it is no ask for a recommendation, else what is said to it at once (often nothing)."""
        speaker, channel, text = (str(e.get(k) or "") for k in ("name", "channel", "text"))
        if e.get("own") or not speaker or channel not in (*CHANNELS, "party"):
            return None
        ask = asks_recommend(text)
        if not ask:
            return None
        whom = called(text, link.name, link.near | link.party | set(fellows) - {speaker})
        named = channel == "whisper" or whom == link.name
        if whom is not None and not named:
            return []  # to somebody else
        me = (link.name, speaker)
        begs = now - self._begged.get(me, -1e9) < BEGS_S
        self._begged[me] = now
        if begs or self._at_hand(link, speaker) or any(t.link is link and t.player == speaker and t.routed for t in self.thoughts):
            return []
        if channel not in ("whisper", "party") and not named and not self._sees(link, speaker, now):
            return []
        person, routed = link.state.person(speaker), Routed(speaker, channel, text, ME if named else ALL, COMMAND)
        friend = speaker in link.party or person.attitude >= FRIEND_FROM
        wish, mood = RecWish.of(link, person, now), self.rng.uniform(-MOOD, MOOD)
        asked = ASKED_BY_FRIEND if friend else ASKED
        if wish.wants(asked, mood):  # it gives, whatever comes back
            self.thoughts = [t for t in self.thoughts if t.id or t.link is not link or t.player != speaker]
            self.thoughts.append(Thought(link, speaker, "asked", now + self.rng.uniform(*GIVES_S), now + ASK_WAITS_S, mood,
                                         routed, asked))
            return []
        if ask == "exchange" and wish.wants(asked + EXCHANGE, mood) and (named or self.rng.random() < 0.3):
            self._promised[me] = now + PROMISE_S
            return [Answer(link, routed, "rec_exchange")]
        if not named:
            return []
        why = wish.refusal()
        return [Answer(link, routed, "refuse_angry" if why == "dislikes" else WORDS.get(why, "rec_no"))]

    # -- what is done -------------------------------------------------------------------------------------------------

    def step(self, links: Iterable, now: float) -> list[Answer]:
        for link in links:
            if link.state is not None and link.status.get("time", 0) >= now - STALE_S:
                self._company(link, now)
        self._seen = {k: t for k, t in self._seen.items() if now - t < SEEN_S}
        self._promised = {k: t for k, t in self._promised.items() if t > now}
        self._begged = {k: t for k, t in self._begged.items() if now - t < BEGS_S}
        self._judged = {k: v for k, v in self._judged.items() if now - v[1] < AGAIN_S}
        out, left = [], []
        busy = {id(t.link) for t in self.thoughts if t.id and now - t.sent < GIVES_UP_S}
        for t in self.thoughts:
            if t.id:
                if now - t.sent < GIVES_UP_S:
                    left.append(t)
            elif now < t.due:
                left.append(t)
            elif now > t.until:
                if t.routed is not None and self._to_me(t.routed):
                    out.append(Answer(t.link, t.routed, "rec_fight"))
            elif id(t.link) in busy or not self._good_moment(t.link, t.player, now):
                t.due = now + self.rng.uniform(*LATER_S)
                left.append(t)
            else:
                wish = RecWish.of(t.link, t.link.state.person(t.player), now)
                if wish.refusal() or not t.sure and not wish.wants(t.asked, t.mood):
                    continue  # it has faded, or the day's are given away
                t.id, t.sent = f"s{int(now)}-{uuid.uuid4().hex[:6]}", now
                busy.add(id(t.link))
                left.append(t)
                reason = REASONS.get(t.why, t.why)
                routed = t.routed or self._whisper(t.player)
                out.append(Answer(t.link, routed, command={
                    "id": t.id, "kind": "recommend", "ttl": 30, "why": f"{t.player}: {reason}",
                    "args": {"player": t.player, "reason": reason}}))
        self.thoughts = left
        return out

    def ended(self, link, e: dict, now: float) -> list[Answer]:
        """The action came to its end."""
        t = next((t for t in self.thoughts if t.id and t.link is link and t.id in (e.get("id"), e.get("command_id"))), None)
        if t is None or e.get("kind") == "ack" and e.get("ok"):
            return []
        note = str(e.get("note") or e.get("error") or "")
        person = link.state.person(t.player)
        if e.get("kind") == "directive_done" and note == DONE:
            self.thoughts.remove(t)
            person.gave_rec, person.merits = now, []
            return self._told(t)
        t.tries += 1
        if (note in FOR_NOW or note not in WORDS and note != FLAGGED) and t.tries < TRIES and now < t.until:
            t.id, t.due = "", now + self.rng.uniform(*LATER_S)
            return []
        self.thoughts.remove(t)
        if note == ALREADY:
            person.gave_rec = person.gave_rec or now
        if t.routed is not None and self._to_me(t.routed):
            return [Answer(link, t.routed, WORDS.get(note, "rec_no"))]
        return []

    def _told(self, t: Thought) -> list[Answer]:
        """The word that goes with it: to one who asked mostly, else from those who like to talk."""
        talks = t.link.talker.trait("extraversion")
        if t.routed is not None:
            return [Answer(t.link, t.routed, "rec_done")] if self.rng.random() < 0.5 + 0.5 * talks else []
        if self.rng.random() >= 0.15 + 0.5 * talks:
            return []
        key = {"exchange": "rec_done", "recommended": "rec_back", "party": "rec_party", "raid": "rec_party",
               "rift": "rec_party"}.get(t.why, "rec_thanks")
        return [Answer(t.link, self._whisper(t.player), key)]

    # -- the moment ---------------------------------------------------------------------------------------------------

    def _good_moment(self, link, player: str, now: float) -> bool:
        status, situation = link.status, link.situation
        if status.get("time", 0) < now - STALE_S or situation.dead or situation.fight or status.get("trade") or status.get("store"):
            return False
        if any(m.get("hp") is not None and m["hp"] < DYING for m in status.get("party") or []):
            return False
        return self._sees(link, player, now)

    def _sees(self, link, player: str, now: float) -> bool:
        if player in link.near or now - self._seen.get((link.name, player), -1e9) < SEEN_S:
            return True
        return any(m.get("name") == player and m.get("distance") is not None and m["distance"] <= SIGHT
                   for m in link.status.get("party") or [])

    def _at_hand(self, link, player: str) -> bool:
        """Whether the action for this player is under way."""
        return any(t.link is link and t.player == player and t.id for t in self.thoughts)

    @staticmethod
    def _own(link) -> set[str]:
        """The player's other characters beside it: what they hand over is no gift, and nobody recommends himself."""
        return {str(c.get("name")) for c in link.status.get("companions") or []}

    @staticmethod
    def _to_me(routed: Routed) -> bool:
        return routed.to == ME

    @staticmethod
    def _whisper(player: str) -> Routed:
        return Routed(player, "whisper", "", ME, COMMAND)

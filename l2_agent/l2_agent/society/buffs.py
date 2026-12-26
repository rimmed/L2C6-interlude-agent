"""
Reminding the party's supports of the buffs, as players do: an agent whose buff from a support class fell off (or ends
within ``SOON_S``) says so in the party chat in a pause between the fights - "баф злетів", "Sel, баф" to the buffer,
"пісні злетіли", "SS, заспівай" to the sword singer, "дансер, танці плз" to the blade dancer - and thanks when it is
given again. Not more than once in ``AGENT_EVERY_S`` per agent and kind, one agent per support at a time
(``GIVER_EVERY_S``), never without such a support in the party, nor to a dead one.

What the support did not give again in its last round, while most of the kind is on, is its choice and not asked for
(2026-12-25: nine chants of ten were given again, "баф спав" was said of the tenth). "Fell" is said of a buff that is
gone for ``GONE_S``, not of one that ends soon, and the mind keeps the line back when the buff is there again by the
time it is typed. One or two left out of the usual set are named once by one of the party soon after the round
("а Predator?"), as they may be forgotten; ``hints=False`` turns that off.

The long buffs are asked for before they end, ``EARLY_S`` ahead, when nobody of the party is in a fight, in one line for
all that end within ``TOGETHER_S`` ("Might, Shield скоро спаде, онови плз"): on 2026-12-26 a mage said "бафни плз" four
times in an hour, each time when a buff was off already, and got them one by one between its fights.

The buffs come from the agent's ``status.json`` (``buffs``: skill id and seconds left, :meth:`Mind._buffs`).
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field

from l2_client.tools.data import skill_data

from ..mind.chat import latin
from ..roles import DANCE, LEARNT, SONG, SOON_S
from ..session import DATAPACK
from ..talk.memory import PhraseMemory


@dataclass(frozen=True)
class Kind:
    """A kind of party buffs: the skills, the classes that give them, the words of a reminder."""

    name: str
    skills: frozenset[int]
    givers: frozenset[int]
    ask: tuple[str, ...]
    fell: tuple[str, ...]  # said only when one is gone


#: buffs of the cleric / elder / prophet / shaman lines (and the orc shamans' chants)
BUFFS = Kind("buff", frozenset({
    1035, 1036, 1040, 1043, 1044, 1045, 1048, 1059, 1062, 1068, 1073, 1077, 1078, 1085, 1086, 1087, 1204, 1240, 1242,
    1243, 1257, 1259, 1268, 1303, 1304,
    1002, 1006, 1007, 1009, 1251, 1252, 1253, 1260, 1261, 1282, 1284, 1308, 1309, 1310, 1362, 1363, 1390, 1391,
    1413}),
    frozenset({15, 16, 17, 29, 30, 42, 43, 49, 50, 51, 52, 97, 98, 105, 112, 115, 116}),
    ("ребаф плз", "бафни, будь ласка", "{short}, баф", "{short}, ребаф)", "бафни плз", "можна баф?", "{short}, є мана на баф?",
     "онови баф, як зможеш", "ребафнемось?"),
    ("баф злетів", "баф спав", "я без бафу", "баф все", "залишився без бафу"))
#: songs of the sword singer / sword muse (Song of Earth ... Champion; not Silence)
SONGS = Kind("songs", frozenset({264, 265, 266, 267, 268, 269, 270, 304, 305, 306, 308, 349, 363, 364}),
             frozenset(LEARNT[SONG]),
             ("SS, заспівай", "{short}, пісні плз", "{short}, ребаф пісень", "заспівай, будь ласка", "пісні б)",
              "{short}, заспіваєш?"),
             ("пісні злетіли", "пісні спали", "без пісень сумно"))
#: dances of the blade dancer / spectral dancer (Warrior ... Protection; not Medusa)
DANCES = Kind("dances", frozenset({271, 272, 273, 274, 275, 276, 277, 307, 309, 310, 311}),
              frozenset(LEARNT[DANCE]),
              ("дансер, танці плз", "{short}, танці плз", "{short}, ребаф танців", "станцюй плз", "танці б)",
               "{short}, танцюєм?", "{short}, даси денси?", "денси плз"),
              ("танці злетіли", "танці спали", "денси спали"))
KINDS = (BUFFS, SONGS, DANCES)
#: a buff is missed when it has been so for this long (an effect given again may be off for a moment)
GONE_S = 4.0
#: a long buff is asked for this long before its end in a real pause; those that end within the second span go with it
EARLY_S, TOGETHER_S = 120.0, 240.0
EARLY = ("{names} скоро спаде, онови плз", "{short}, скоро спаде {names}, ребаф плз", "онови {names}, скоро все",
         "{names} закінчується, бафнеш?")
#: ... when they are more than a player would name
EARLY_ALL = ("бафи скоро спадуть, онови всі плз", "{short}, скоро все спаде, ребаф плз", "бафи закінчуються, онови все разом плз")
#: what an agent is at when it goes for a monster (``play`` of its status)
AT_IT = ("fight", "spoil", "pulls", "lures", "hit", "puts to sleep")
#: the buffs of one round are given within this long of each other
ROUND_S = 40.0
#: per agent and kind
AGENT_EVERY_S = 120.0
#: ... of the songs and dances: they last 2 min, the one who gives them knows it
SHORT_EVERY_S = 600.0
#: one agent per support at a time
GIVER_EVERY_S = 60.0
#: a reminder nobody answered is said again after this long
AGAIN_S = 300.0
#: thanks only for a rebuff within this long of the reminder
THANKS_WITHIN_S = 120.0
#: a round of at least so many buffs, and at most so many left out of it, is worth a hint
HINT_ROUND, HINT_MAX = 3, 2
#: the hint comes this long after the last buff of the round (the support may be casting still), or not at all
HINT_AFTER_S, HINT_UNTIL_S = (5.0, 15.0), 60.0
HINTS = ("а {names}?", "ще {names} плз", "{names} ще треба", "ще б {names})")
#: the answer to "який баф спав?"
NAMED = ("нема {names}", "треба {names}", "{names} нема", "{names} треба")
#: ... when it is on still, but not for long; when none is missing
NAMED_SOON = ("{names} скоро спаде", "{names} закінчується", "{names} майже все")
NAMED_NONE = ("поки все є", "все є", "є все")
#: more names than this nobody types
NAMED_MAX = 4
THANKS = ("дяк", "дякую", "о, дяк", "супер, дяк", "дякс", "є, дякую", "оо, краса", "топ, дяк")
#: thanks for one rebuff of so many: a player does not thank each time
THANKS_CHANCE = 0.5
#: a support with less MP than this has none for the round
NO_MP = 15
#: each next reminder of a kind waits this much longer, up to so long: once or twice is a reminder, more is nagging
LONGER, LONGEST_S = 2.0, 1800.0


@dataclass
class _Track:
    had: set[int] = field(default_factory=set)  # buffs of the kind seen on the agent
    asked_at: float = -1e9
    asked: int = 0  # reminders so far
    asked_for: set[int] = field(default_factory=set)
    text: str = ""  # the reminder
    said: bool = False  # it was typed and sent
    given: dict[int, float] = field(default_factory=dict)  # buff -> when it was given last
    left: dict[int, tuple[float, float]] = field(default_factory=dict)  # buff -> (seconds left, seen at)
    missed_since: float | None = None
    round_at: float = -1e9  # the last buff of the round looked at for a hint
    hint_at: float | None = None
    forgot: set[int] = field(default_factory=set)

    def see(self, buffs: dict[int, float | None], now: float) -> None:
        """Which of the buffs were given again since the last look, by the time they have left."""
        for i, left in buffs.items():
            was = self.left.get(i)
            if was is None or left is not None and left > was[0] - (now - was[1]) + 10.0:
                self.given[i] = now
        self.left = {i: (1e9 if left is None else left, now) for i, left in buffs.items()}
        self.had |= set(buffs)

    def left_out(self, on: set[int]) -> set[int]:
        """The buffs a later round went without, while at least half of the kind is on."""
        if 2 * len(on) < len(self.had):
            return set()
        latest = max((self.given[i] for i in on), default=-1e9)
        return {i for i in self.had - on if latest - self.given.get(i, -1e9) > ROUND_S}


def short_name(skill: int) -> str:
    """A buff as players call it: "Chant of Predator" - Predator."""
    skill_data.load_skill_data(str(DATAPACK / "skills"))  # once a process
    name = skill_data.get_skill_name(skill)
    return re.sub(r"^(Chant|Song|Dance) of (the )?| (Chant|Song|Dance)$", "", name)


class BuffReminder:
    """One per society: decides who of its agents reminds whom of which buffs, and the words."""

    def __init__(self, rng: random.Random | None = None, hints: bool = True, memory: PhraseMemory | None = None):
        self.rng = rng or random.Random()
        self.memory = memory if memory is not None else PhraseMemory()
        #: support -> (when it said it has no MP, until when it is not asked)
        self.quiet: dict[str, tuple[float, float]] = {}
        self.hints = hints
        self.hinted_at: dict[tuple[str, str], float] = {}  # (support, kind) -> the last hint of any agent
        self.tracks: dict[tuple[str, str], _Track] = {}
        self.giver_asked_at: dict[tuple[str, str], float] = {}

    def no_mana(self, giver: str, now: float, seconds: float) -> None:
        """The support has no MP for the buffs: nobody asks for a while."""
        self.quiet[giver] = (now, now + seconds)

    def _word(self, texts: tuple[str, ...], now: float) -> str:
        return self.memory.fresh(texts, now, self.rng) or self.memory.oldest(texts, now)

    @staticmethod
    def giver_of(status: dict, kind: Kind = BUFFS) -> str:
        """The name of a party member who gives this kind of buffs, a living one first ("" without one)."""
        me = status.get("name")
        givers = [m for m in status.get("party") or [] if int(m.get("class_id") or 0) in kind.givers and m.get("name") != me]
        return next((m["name"] for m in sorted(givers, key=lambda m: m.get("hp") == 0)), "")

    def said(self, name: str, text: str) -> None:
        """The agent's own line is in the chat: its reminder may be thanked for now."""
        for (agent, _), track in self.tracks.items():
            if agent == name and track.text and text in (track.text, latin(track.text)):
                track.said = True

    def wanted(self, name: str) -> dict[str, float]:
        """The buffs the agent's last reminder is about -> with more seconds left than this one was given again."""
        tracks = [t for (agent, _), t in self.tracks.items() if agent == name and t.asked_for]
        if not tracks:
            return {}
        track = max(tracks, key=lambda t: t.asked_at)
        return {str(i): max(SOON_S, track.left.get(i, (0.0, 0.0))[0]) for i in sorted(track.asked_for)}

    def asked_at(self, name: str) -> float:
        """When the agent reminded of its buffs last."""
        return max((t.asked_at for (agent, _), t in self.tracks.items() if agent == name), default=-1e9)

    def names(self, name: str, status: dict, speaker: str, now: float) -> str | None:
        """What the agent answers a member that asks which buff is missing: of the kinds the member gives, or of all."""
        cls = next((int(m.get("class_id") or 0) for m in status.get("party") or [] if m.get("name") == speaker), 0)
        left = {int(b["id"]): b.get("left") for b in status.get("buffs") or [] if b.get("id")}
        lasting = {i for i, seconds in left.items() if seconds is None or seconds > SOON_S}
        usual: set[int] = set()
        for kind in [k for k in KINDS if cls in k.givers] or KINDS:
            track = self.tracks.get((name, kind.name))
            if track is not None:
                usual |= track.had | track.asked_for
        if not usual:
            return None  # none of them was ever on it: the usual answer to a question
        wanted = usual - lasting
        gone = wanted - set(left)
        names = list(filter(None, map(short_name, sorted(gone or wanted))))[:NAMED_MAX]
        if wanted and not names:
            return None
        texts = NAMED if gone else NAMED_SOON if wanted else NAMED_NONE
        return self._word(tuple(t.format(names=", ".join(names)) for t in texts), now)

    def typed(self, name: str, text: str) -> None:
        """The words of the last reminder as they were sent to be typed (the persona's style is on them)."""
        tracks = [t for (agent, _), t in self.tracks.items() if agent == name and t.asked_for]
        if tracks:
            max(tracks, key=lambda t: t.asked_at).text = text

    @staticmethod
    def in_a_pause(status: dict) -> bool:
        """Not in a fight: nothing attacks it, its play is not a fight, no target alive."""
        if status.get("dead") or (status.get("play") or "") in ("fight", "spoil"):
            return False
        if any(m.get("attacks_me") for m in status.get("monsters") or []):
            return False
        return not status.get("target")

    @classmethod
    def all_quiet(cls, status: dict) -> bool:
        """A pause of the whole party: it is not about to begin a fight, and no monster near is wounded and alive."""
        if not cls.in_a_pause(status) or (status.get("play") or "").startswith(AT_IT):
            return False
        return not any(0 < (m.get("hp") or 0) < 100 for m in status.get("monsters") or [])

    def line(self, name: str, status: dict, now: float) -> str | None:
        """What the agent says about its buffs now (the first kind with something to say), or ``None``."""
        for kind in KINDS:
            text = self._line(kind, name, status, now)
            if text:
                return text
        return None

    def _line(self, kind: Kind, name: str, status: dict, now: float) -> str | None:
        track = self.tracks.setdefault((name, kind.name), _Track())
        buffs = {int(b["id"]): b.get("left") for b in status.get("buffs") or [] if int(b.get("id", 0)) in kind.skills}
        track.see(buffs, now)
        if any(i in buffs and track.given.get(i, -1e9) > track.asked_at for i in track.asked_for):
            if kind is BUFFS:
                track.asked = 0  # answered: the next round is a new matter, twenty minutes later
            fresh = track.said and now - track.asked_at <= THANKS_WITHIN_S  # no thanks for what was not asked
            track.asked_for = set()
            if fresh and self.rng.random() < THANKS_CHANCE and self.memory.fresh(THANKS, now, self.rng):
                return self.memory.fresh(THANKS, now, self.rng)
        giver = self.giver_of(status, kind)
        if not giver:
            track.had = set(buffs)  # nobody to give them: the old ones are not asked for
            return None
        support = next(m for m in status.get("party") or [] if m.get("name") == giver)
        if support.get("hp") == 0:
            return None  # it lies dead
        told, until = self.quiet.get(giver, (0.0, 0.0))
        if until and any(t > told + 5.0 for t in track.given.values()):
            self.quiet.pop(giver)  # it buffs again
            until = 0.0
        if now < until or isinstance(support.get("mp"), (int, float)) and support["mp"] < NO_MP:
            return None  # it cannot, and knows
        hint = self._hint(kind, giver, track, buffs, status, now) if self.hints else None
        if hint:
            return hint
        lasting = {i for i, left in buffs.items() if left is None or left > SOON_S}
        early = kind is BUFFS and any(left is not None and left <= EARLY_S for left in buffs.values())
        stay = {i for i, left in buffs.items() if left is None or left > TOGETHER_S} if early else lasting
        track.had -= track.left_out(stay)
        if track.had - lasting:
            track.missed_since = now if track.missed_since is None else track.missed_since
            if now - track.missed_since < GONE_S or not self.in_a_pause(status):
                return None
        else:
            track.missed_since = None
            if not early or not self.all_quiet(status):
                return None
        wanted = track.had - stay
        if not wanted:
            return None  # what ends was left out by the support: its choice
        # not answered: asked again only after a while; what lasts two minutes falls off in every pause
        every = SHORT_EVERY_S if kind in (SONGS, DANCES) else AGAIN_S if track.asked_for else AGENT_EVERY_S
        every = min(every * LONGER ** max(track.asked - 1, 0), LONGEST_S)
        if now - track.asked_at < every or now - self.giver_asked_at.get((giver, kind.name), -1e9) < GIVER_EVERY_S:
            return None
        self._asks(track, wanted, now)
        self.giver_asked_at[(giver, kind.name)] = now
        texts, names = kind.ask + (kind.fell if wanted - set(buffs) else ()), ""
        if not track.had - lasting:  # all of them on still
            called = list(filter(None, map(short_name, sorted(wanted))))
            texts, names = (EARLY, ", ".join(called)) if 0 < len(called) <= NAMED_MAX else (EARLY_ALL, "")
        return self._word(tuple(t.format(short=giver[:3], names=names) for t in texts), now)

    @staticmethod
    def _asks(track: _Track, wanted: set[int], now: float) -> None:
        track.asked_at, track.asked_for, track.said, track.text = now, set(wanted), False, ""
        track.asked += 1

    def _hint(self, kind: Kind, giver: str, track: _Track, buffs: dict[int, float | None], status: dict,
              now: float) -> str | None:
        """The names of the one or two buffs of the usual set the support's last round went without."""
        latest = max((track.given.get(i, -1e9) for i in buffs), default=-1e9)
        if latest > track.round_at:  # the round goes on
            track.round_at, track.hint_at = latest, latest + self.rng.uniform(*HINT_AFTER_S)
            given = {i for i in buffs if latest - track.given.get(i, -1e9) <= ROUND_S}
            left_out = track.had - given
            track.forgot = left_out if len(given) >= HINT_ROUND and len(left_out) <= HINT_MAX else set()
        if track.hint_at is None or now < track.hint_at:
            return None
        if now - track.round_at > HINT_UNTIL_S or not track.forgot \
                or self.hinted_at.get((giver, kind.name), -1e9) >= track.round_at - ROUND_S:
            track.hint_at = None  # too late, nothing left out, or another of the party has said it
            return None
        if not self.in_a_pause(status):
            return None
        names = " і ".join(filter(None, map(short_name, sorted(track.forgot))))
        track.hint_at = None
        if not names:
            return None
        self._asks(track, track.forgot, now)
        self.hinted_at[(giver, kind.name)] = self.giver_asked_at[(giver, kind.name)] = now
        return self._word(tuple(t.format(names=names) for t in HINTS), now)

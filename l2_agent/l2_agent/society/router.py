"""
Who a chat line is for and what kind of line it is, by rules (no language model): a whisper or the character's name is
for the character, a party line for the whole party, the open channels for everyone around. Frequent requests
("йди за мною", "сідай", "пул", "дай шоти", ...) become an :class:`Intent` here already, in Ukrainian Cyrillic and in
the Latin letters a player without a Cyrillic keyboard types ("idy za mnoju", "sidaj").

The lines are matched on a *skeleton*: Cyrillic written in Latin letters, lower case, the many spellings of one sound
made one (``ju``/``yu``/``iu`` -> ``u``, ``y``/``j`` -> ``i``, ``ch`` -> ``c``, ...), doubled letters single.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..mind.chat import latin

#: kinds of lines
COMMAND, QUESTION, SMALLTALK, TRADE, PARTY_SEARCH, GREETING, FAREWELL, THANKS, YES, NO, INSULT = (
    "command", "question", "smalltalk", "trade", "party_search", "greeting", "farewell", "thanks", "yes", "no", "insult")
#: whom a line is for
ME, PARTY, ALL, NOBODY = "me", "party", "all", "none"


def skeleton(text: str) -> str:
    """The text reduced for matching: Latin, lower case, one spelling per sound, single letters, single spaces."""
    s = latin(text).lower().replace("'", "").replace("`", "").replace("’", "")
    for a, b in (("shch", "sh"), ("sch", "sh"), ("kh", "h"), ("zh", "z"), ("ch", "c"), ("ts", "c"),
                 ("ju", "u"), ("yu", "u"), ("iu", "u"), ("ja", "a"), ("ya", "a"), ("ia", "a"),
                 ("je", "e"), ("ye", "e"), ("ji", "i"), ("yi", "i"), ("y", "i"), ("j", "i"), ("w", "v")):
        s = s.replace(a, b)
    s = re.sub(r"([a-z])\1+", r"\1", s)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9?!+\- ]", " ", s)).strip()


@dataclass
class Intent:
    """A request the character can act on: ``name`` and its arguments."""

    name: str
    args: dict = field(default_factory=dict)


@dataclass
class Routed:
    """One chat line, routed."""

    speaker: str
    channel: str
    text: str
    to: str  # ME, PARTY, ALL or NOBODY
    kind: str
    intent: Intent | None = None
    own: bool = False


#: the requests: intent -> patterns on the skeleton (the first that matches wins, in this order)
INTENTS: list[tuple[str, tuple[str, ...]]] = [
    ("leave", (r"\b(vi(h|i)od\w*|vii?di|livai)\b.* pati", r"\bleave\b")),
    ("invite", (r"\b(kin|dai|davai|pri?mi)\w* (v )?(inv|invait|pati)\w*", r"\binv(ite|ai?t)?\b", r"\bpri?mi v pati")),
    ("follow", (r"\b(i?di|idit|idem|hodi|hodit|go|davai|bizi)\w* za mn", r"^za mn(o|ou|oi)\b", r"\bfollow\b")),
    ("come", (r"\b(hodi|i?di|bizi|davai|go)\w* (su?d|do mene)", r"^sud[ia]\b", r"\bcome( here)?\b")),
    ("give_shots", (r"\b(dai|kin|podili|skin)\w*\b.*\b(shot\w*|soulshot\w*|s|sotiv|soti)\b", r"^s (pls|plz|please)\b")),
    ("buff", (r"\b(bafni|bafai|bafi|buf|baf|bafani)\b",)),
    ("heal", (r"\b(hil|hilni|hilai|heal|likui|polikui)\b",)),
    # "до катакомб", "на спот": to the hunting place with the party, which is following the one who asks
    ("follow", (r"\b(bizit\w*|bizim\w*|bihom|bezit\w*|bizi|i?dit\w*|idem\w*|hodim\w*|go|davai\w*)\b.*\b(u|v|do|na) "
                r"(kat\w*|spot\w*|kimnat\w*|lokac\w*)",)),
    # an order, not "телепорта немає" or "нащо вам у місто?"
    ("to_town", (r"\b(v|u|do) (misto|gorod|town)\b", r"\bsoe\b", r"\b(to town|portani\w*|portui\w*)\b")),
    ("pull", (r"\b(pul|pull|tagni|tahni|tani|beri)\b",)),
    ("assist", (r"\b(bi|bei|atakui\w*|asist|bemo)\b",)),
    ("sit", (r"\b(sidai|sidaite|sadi|sit|rest|vidpocin\w*|sidaem)\b",)),
    ("stand", (r"\b(vstavai\w*|vstan\w*|vstaem\w*|stand)\b",)),
    ("wait", (r"^(stop|sti|stoi|stite|cekai|cekaite|pocekai\w*|zacekai\w*|zdi|wait|tormozi)\b", r"\b(cekai\w*|pocekai\w*|wait)\b",
              r"\bstop\b")),
]
#: a line about a request that asks why, or denies it, rather than asking it
NOT_AN_ORDER = r"\b(nasho|navisho|nawiso|comu|zacem|zachem|ne treba|ne nado|ne idit\w*|why)\b"
#: the other kinds: kind -> patterns
KINDS: list[tuple[str, tuple[str, ...]]] = [
    (INSULT, (r"\b(durak|durni|idiot|nub|nob|loh|lox|debil|tupi[ia]?|suk[ai]|nahui|bidlo|kretin|dibil)\b", r"\bpishov\s+(ti\s+)?(na\s*)?(hui|xui|nahui|nah)\b")),
    (TRADE, (r"^(wts|wtb|wtt)\b", r"\b(prodam|prodau|kuplu|kupl|obmin)\w*")),
    (PARTY_SEARCH, (r"\b(lfp|lfm|lf\d|lfg)\b", r"\b(shukau|shukaem|ishu|shuka) (pati|hil\w*|tank\w*|dd|spoil\w*)\b", r"\bv pati\?")),
    (GREETING, (r"^(privit|privet|pri|hi|helo|hai|hei|zdorov\w*|dobri (den|vecir|ranok)|ku|q|salut|vitau)\b",)),
    (FAREWELL, (r"^(b|bai|bye|buvai|bivai|poka|do zustr\w*|pa|gn|dobranic\w*|bvai|ciao)\b", r"\b(viho[dz]u|ide spati)\b")),
    (THANKS, (r"\b(daku|dakui|spasibi|spasibo|thx|thanks|tnx|sps|merci|dzenkui)\b",)),
    (YES, (r"^(tak|ok|oki|okei|da|ag[ao]|\+|go|davai|ugu|zgoden|zgodna|iep|yes|es|ladno)[!. ]*$",)),
    (NO, (r"^(ni|ne|no|nope|-|nea|ne treba)[!. ]*$",)),
]
#: trade lines by their English marks, matched before the skeleton (which spells "wts" as "vc")
RAW_TRADE = r"^\s*(wts|wtb|wtt|selling|buying)\b|\b(wts|wtb)\b"
#: questions: a question mark or a question word first
QUESTION_WORDS = r"^(de|kudi|hto|sho|so|ak|iak|comu|nasho|koli|skilki|ci|where|what|how|why|when|who)\b"


class ChatRouter:
    """Routes the chat lines of one character: its own name, its party (names) and its friends (names)."""

    def __init__(self, me: str, party: set[str] | None = None, friends: set[str] | None = None):
        self.me = me
        self.party = set(party or ())
        self.friends = set(friends or ())

    def names(self, text: str) -> set[str]:
        """The party members, friends and the character itself named in the line (by the name or its first letters)."""
        words = set(re.findall(r"[a-z0-9]+", skeleton(text)))
        out = set()
        for name in {self.me, *self.party, *self.friends}:
            low = skeleton(name)
            if low and any(w == low or len(w) >= 4 and low.startswith(w) for w in words):
                out.add(name)
        return out

    def route(self, event: dict) -> Routed:
        """A ``chat`` event of the port, routed."""
        speaker, channel, text = str(event.get("name", "")), str(event.get("channel", "")), str(event.get("text", ""))
        own = bool(event.get("own")) or speaker == self.me
        named = self.names(text) - {speaker}
        if own or channel == "announce" or not speaker:
            to = NOBODY
        elif channel == "whisper" or self.me in named:
            to = ME
        elif named:
            to = NOBODY  # a line for someone else
        elif channel == "party":
            to = PARTY
        elif channel in ("all", "shout", "trade", "hero"):
            to = ALL
        else:
            to = NOBODY
        kind, intent = classify(text)
        return Routed(speaker, channel, text, to, kind, intent, own)


def intent_of(text: str) -> Intent | None:
    """The request in the line, if it is one of the frequent ones."""
    s = skeleton(text)
    for name, patterns in INTENTS:
        if any(re.search(p, s) for p in patterns):
            if name == "to_town" and re.search(NOT_AN_ORDER, s):
                return None  # "а вам нащо у місто?": asks why, does not send
            return Intent(name)
    return None


def classify(text: str) -> tuple[str, Intent | None]:
    """The kind of the line, and its request when it is a command."""
    s = skeleton(text)
    if re.search(RAW_TRADE, text.lower()):
        return TRADE, None
    for kind in (INSULT, TRADE, PARTY_SEARCH):
        if any(re.search(p, s) for p in dict(KINDS)[kind]):
            return kind, None
    intent = intent_of(text)
    if intent is not None:
        return COMMAND, intent
    if "?" in text or re.search(QUESTION_WORDS, s) and len(s.split()) > 1:
        return QUESTION, None
    for kind, patterns in KINDS:
        if kind not in (INSULT, TRADE, PARTY_SEARCH) and any(re.search(p, s) for p in patterns):
            return kind, None
    return SMALLTALK, None

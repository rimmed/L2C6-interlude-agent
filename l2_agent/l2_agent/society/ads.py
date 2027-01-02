"""
Party ads in the open chats: :class:`AdReader` understands a line ("LFP 24 хіл", "збираю паті в Ruins of Agony 22-28,
треба танк і хіл"), the agents' own and the players' alike; :class:`AdMemory` is what one agent has heard and not yet
forgotten. An agent knows of the others only what it read in the chat itself.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

from .router import skeleton
from .style import unslip

#: the author wants into a party / gathers one
SEEKS, GATHERS = "seeks", "gathers"
#: role -> its words on the skeleton of a line
ROLES: dict[str, str] = {
    "healer": r"\b(hil\w*|heal\w*|bish\w*|bp|cleric\w*|kleri[ck]\w*|ee|se)\b",
    "tank": r"\b(tank\w*|knait\w*|knight\w*)\b",
    "support": r"\b(sap?ort\w*|sup?ort\w*|bafer\w*|bufer\w*|bard\w*|vark\w*|svs|bd|dansr\w*|singer\w*)\b",
    "spoiler": r"\b(spoil\w*|gnom\w*|dvorf\w*|scav\w*|bh)\b",
    "dps": r"\b(d+|dps|damag\w*|mag\w*|luk\w*|arcer\w*|nuker\w*|dager\w*|voin\w*|orb?)\b",
}
#: "збираю паті", "треба хіл", "LFM"; "LFP", "шукаю паті", "візьміть у паті"
GATHERING = (r"\b(lfm|lf\d+m?|zbira\w*|nabira\w*|dobira\w*)\b", r"\b(treba|potrib\w*|need|ne vistaca\w*)\b",
             r"\b(shuka\w*|ishu)\b(?!.*\bpati\b)", r"\bpati (v|na|u|do)\b.*\b(treba|potrib\w*|misc\w*)\b")
SEEKING = (r"\b(lfp|lfg)\b", r"\b(shuka\w*|ishu|hocu|pidu) (v |u )?pati\b", r"\bvi[zs]m\w* (v |u )?pati\b")
#: the words of an ad, for one typed with a slip of the finger ("шукюа паті")
AD_WORDS = frozenset(("шукаю", "шукає", "збираю", "набираю", "добираю", "треба", "потрібен", "потрібна", "потрібні",
                      "візьміть"))
#: levels: "22-28", "24+", "24"
RANGE, FROM, ONE = r"\b(\d{1,2})\s*-\s*(\d{1,2})\b", r"\b(\d{1,2})\s*\+", r"\b(\d{1,2})\b"
#: a place is written as the game names it, in Latin letters: two words or a long one
PLACE = r"\b([A-Z][a-z']{2,}(?:\s+(?:of|the|and|[A-Z][a-z']+))+|[A-Z][a-z']{4,})\b"
#: an ad is remembered this long (a player answers what is still on its screen)
FADES_S = 900.0
#: ads kept
KEPT = 30


@dataclass(frozen=True)
class Ad:
    """What one line said."""

    author: str
    kind: str
    at: float
    #: the author's own role (:data:`SEEKS`), ``""``: not said
    role: str = ""
    level: int | None = None
    #: the levels asked for (:data:`GATHERS`)
    low: int | None = None
    high: int | None = None
    #: the roles asked for; empty: anybody
    wanted: frozenset[str] = frozenset()
    place: str = ""
    #: what the party is for beside a hunt: the kind of outing (:mod:`.outing`), then ":" and its own mark ("raid:25001")
    goal: str = ""

    def fits(self, level: int, role: str, spread: int) -> bool:
        """Whether a character of ``level`` and ``role`` is asked for."""
        if self.wanted and role not in self.wanted and not (role == "support" and "dps" in self.wanted):
            return False
        low = self.low if self.low is not None else (self.level - spread if self.level else 1)
        high = self.high if self.high is not None else (self.level + spread if self.level else 99)
        if self.low is not None and self.high is None:
            high = self.low + 2 * spread
        return low <= level <= high


class AdReader:
    """A chat line as an :class:`Ad`, ``None`` when it is none."""

    def read(self, author: str, text: str, now: float) -> Ad | None:
        text = unslip(text, AD_WORDS)
        s = skeleton(text)
        kind = SEEKS if any(re.search(p, s) for p in SEEKING) else \
            GATHERS if any(re.search(p, s) for p in GATHERING) else None
        if kind is None or re.search(r"\b(wts|wtb|wtt)\b", text.lower()):
            return None
        roles = roles_in(text)
        if kind == GATHERS and not roles and not re.search(r"\b(pati|lf\w*)\b", s):
            return None  # "треба соски": no party
        numbers = re.sub(r"\blf\d+m?\b", " ", s)
        span = re.search(RANGE, numbers)
        low = high = level = None
        if span:
            low, high = sorted((int(span[1]), int(span[2])))
        elif m := re.search(FROM, text):
            low = int(m[1])
        elif m := re.search(ONE, numbers):
            level = int(m[1])
        place = place_in(text)
        if kind == SEEKS:
            return Ad(author, kind, now, next(iter(roles), ""), level or low, place=place)
        return Ad(author, kind, now, "", level, low, high, frozenset(roles), place)


def roles_in(text: str) -> list[str]:
    """The roles named in the line, in the order of :data:`ROLES` (not in the name of a place: "Windy Hill")."""
    text = re.sub(PLACE, " ", text)
    s = skeleton(text)
    return [role for role, p in ROLES.items() if re.search(p, s)]


def level_in(text: str) -> int | None:
    m = re.search(ONE, text)
    return int(m[1]) if m and 1 <= int(m[1]) <= 80 else None


def place_in(text: str) -> str:
    """A place of the game named in the line, as written."""
    m = next((m for m in re.finditer(PLACE, text) if m[1].split()[0].upper() not in ("LFP", "LFM")), None)
    return m[1].strip() if m else ""


class AdMemory:
    """The party ads one agent has heard, the last of each author."""

    def __init__(self):
        self.ads: dict[str, Ad] = {}

    def heard(self, ad: Ad) -> None:
        self.ads.pop(ad.author, None)
        self.ads[ad.author] = ad
        while len(self.ads) > KEPT:
            del self.ads[next(iter(self.ads))]

    def forget(self, author: str) -> None:
        self.ads.pop(author, None)

    def recent(self, kind: str, now: float | None = None) -> list[Ad]:
        """The ads of a kind still remembered, the newest first."""
        now = time.time() if now is None else now
        self.ads = {a: ad for a, ad in self.ads.items() if now - ad.at < FADES_S}
        return sorted((ad for ad in self.ads.values() if ad.kind == kind), key=lambda ad: -ad.at)

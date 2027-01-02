"""
Talking like a person at a keyboard: a line goes out after the time it takes to read, think and type it, and not
more than a few lines a minute. Nothing here waits: :meth:`Chatter.tick` sends what is due.
"""

from __future__ import annotations

import random
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

from l2_client import packets

from ..persona import Persona
from ..session import Session

CHANNEL_TYPES = {"all": packets.CHAT_ALL, "shout": packets.CHAT_SHOUT, "whisper": packets.CHAT_WHISPER,
                 "party": packets.CHAT_PARTY, "trade": packets.CHAT_TRADE, "clan": packets.CHAT_CLAN,
                 "alliance": packets.CHAT_ALLIANCE}
#: characters per second a player types (more for an outgoing one), and the spread
TYPING_CPS, TYPING_SPREAD = 4.0, 3.0
#: seconds before the typing starts (reading, thinking)
THINK_S = (0.6, 2.2)
#: at most this many lines in RATE_WINDOW_S
RATE_LINES, RATE_WINDOW_S = 6, 60.0
#: the server takes at most this many characters
#: the server drops a chat line longer than this (Say2: 105 characters for a player)
MAX_LEN = 100


@dataclass
class Line:
    """A line to be said."""

    channel: str
    text: str
    due: float
    to: str = ""
    directive: str = ""
    #: asked when it is due: whether it is still to be said
    holds: Callable[[], bool] | None = None
    #: done once it is out, or dropped
    then: Callable[[], None] | None = None


#: the letters the game client has no glyph for (it shows the rest of the Cyrillic), and what it writes instead
NO_GLYPH = str.maketrans({"ґ": "г", "Ґ": "Г"})
#: Ukrainian (and Russian) letters in Latin, for a client that shows no Cyrillic (tuning ``chat_cyrillic`` 0)
TRANSLIT = dict(zip("абвгґдеєжзиіїйклмнопрстуфхцчшщьюяёэыъ",
                    ["a", "b", "v", "h", "g", "d", "e", "je", "zh", "z", "y", "i", "ji", "j", "k", "l", "m", "n", "o",
                     "p", "r", "s", "t", "u", "f", "kh", "c", "ch", "sh", "shch", "", "ju", "ja", "jo", "e", "y", ""]))


def latin(text: str) -> str:
    """The text with its Cyrillic letters written in Latin ones (capitals kept), other characters as they are."""
    out = []
    for ch in text:
        low = ch.lower()
        if low in TRANSLIT:
            lat = TRANSLIT[low]
            out.append(lat.capitalize() if ch != low and lat else lat)
        else:
            out.append(ch)
    return "".join(out)


def for_client(text: str, cyrillic: bool = True) -> str:
    """The text as the game client can show it: Cyrillic without the letters it lacks, or all in Latin."""
    return text.translate(NO_GLYPH) if cyrillic else latin(text)


def split_line(text: str, size: int = MAX_LEN) -> list[str]:
    """Cut a line into chat lines of at most ``size`` characters, at spaces where it can (as a player types on)."""
    parts = []
    while len(text) > size:
        cut = text.rfind(" ", 0, size + 1)
        cut = cut if cut > size // 2 else size
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    return parts + [text] if text else parts or [""]


class Chatter:
    """The chat of one character."""

    #: write Cyrillic (the mind sets it from the tuning ``chat_cyrillic``); a class default for hot reload
    cyrillic: bool = True

    def __init__(self, session: Session, persona: Persona, rng: random.Random | None = None,
                 on_said: Callable[[Line], None] | None = None):
        self.session = session
        self.persona = persona
        self.rng = rng or random.Random()
        self.on_said = on_said
        self.pending: deque[Line] = deque()
        self.sent: deque[float] = deque(maxlen=RATE_LINES)

    def typing_s(self, text: str) -> float:
        """How long the player reads, thinks and types this line."""
        cps = TYPING_CPS + TYPING_SPREAD * getattr(self.persona, "extraversion", 0.5)
        cps *= self.rng.uniform(0.8, 1.2)
        return self.rng.uniform(*THINK_S) + len(text) / max(cps, 1.0)

    def say(self, channel: str, text: str, to: str = "", directive: str = "", now: float | None = None,
            holds: Callable[[], bool] | None = None) -> Line:
        """Queue a line; it goes out after the typing time, behind the lines before it, if it still ``holds``."""
        if channel not in CHANNEL_TYPES:
            raise ValueError(f"unknown channel {channel!r}")
        now = time.time() if now is None else now
        line = None
        for part in split_line(for_client(" ".join(text.split()), self.cyrillic)):  # the server drops a longer line without a word
            start = max(now, self.pending[-1].due if self.pending else now)
            line = Line(channel, part, start + self.typing_s(part), to, directive, holds)
            self.pending.append(line)
        return line

    def after(self, channel: str, do: Callable[[], None]) -> bool:
        """``do`` once the last line still typed for the channel is out; ``False``: none is, and nothing will be done."""
        line = next((line for line in reversed(self.pending) if line.channel == channel), None)
        if line is not None:
            line.then = do
        return line is not None

    def tick(self, now: float | None = None) -> None:
        """Send the lines that are due and allowed by the rate."""
        now = time.time() if now is None else now
        while self.pending and self.pending[0].due <= now:
            if self.pending[0].holds is not None and not self.pending[0].holds():
                self._over(self.pending.popleft())  # not true any more
                continue
            if len(self.sent) == RATE_LINES and now - self.sent[0] < RATE_WINDOW_S:
                self.pending[0].due = self.sent[0] + RATE_WINDOW_S  # a person would wait as well
                return
            line = self.pending.popleft()
            self.session.send(packets.build_say2(line.text, CHANNEL_TYPES[line.channel], line.to))
            self.sent.append(now)
            if self.on_said is not None:
                self.on_said(line)
            self._over(line)

    @staticmethod
    def _over(line: Line) -> None:
        if line.then is not None:
            line.then()

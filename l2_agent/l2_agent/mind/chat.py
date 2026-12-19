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
                 "party": packets.CHAT_PARTY, "trade": packets.CHAT_TRADE}
#: characters per second a player types (more for an outgoing one), and the spread
TYPING_CPS, TYPING_SPREAD = 4.0, 3.0
#: seconds before the typing starts (reading, thinking)
THINK_S = (0.6, 2.2)
#: at most this many lines in RATE_WINDOW_S
RATE_LINES, RATE_WINDOW_S = 6, 60.0
#: the server takes at most this many characters
MAX_LEN = 300


@dataclass
class Line:
    """A line to be said."""

    channel: str
    text: str
    due: float
    to: str = ""
    directive: str = ""


class Chatter:
    """The chat of one character."""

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

    def say(self, channel: str, text: str, to: str = "", directive: str = "", now: float | None = None) -> Line:
        """Queue a line; it goes out after the typing time, behind the lines before it."""
        if channel not in CHANNEL_TYPES:
            raise ValueError(f"unknown channel {channel!r}")
        now = time.time() if now is None else now
        text = " ".join(text.split())[:MAX_LEN]
        start = max(now, self.pending[-1].due if self.pending else now)
        line = Line(channel, text, start + self.typing_s(text), to, directive)
        self.pending.append(line)
        return line

    def tick(self, now: float | None = None) -> None:
        """Send the lines that are due and allowed by the rate."""
        now = time.time() if now is None else now
        while self.pending and self.pending[0].due <= now:
            if len(self.sent) == RATE_LINES and now - self.sent[0] < RATE_WINDOW_S:
                self.pending[0].due = self.sent[0] + RATE_WINDOW_S  # a person would wait as well
                return
            line = self.pending.popleft()
            self.session.send(packets.build_say2(line.text, CHANNEL_TYPES[line.channel], line.to))
            self.sent.append(now)
            if self.on_said is not None:
                self.on_said(line)

"""
What was said lately in the hearing of a character, by itself and by the others: a player does not say the same words
twice in a quarter of an hour, nor what another of the party has just said.
"""

from __future__ import annotations

import random
import re
from collections import deque

#: lines remembered, and how long
KEPT, KEPT_S = 200, 7200.0
#: the same words again only after this long
AGAIN_S = 900.0
#: the same line of the same player this close is one line heard by several
SAME_S = 3.0


def plain(text: str) -> str:
    """A line without what does not make it another one: capitals, smiles, the marks at its end."""
    text = re.sub(r"(\s*(:\)|:d|xd|\)+|\(+|!+|\.+|,))+$", "", text.lower().strip())
    return re.sub(r"\s+", " ", text).strip()


class PhraseMemory:
    """The lines heard: ``(when, who, plain text)``, the latest last."""

    def __init__(self):
        self.lines: deque[tuple[float, str, str]] = deque(maxlen=KEPT)

    def heard(self, who: str, text: str, now: float, same_s: float = SAME_S) -> None:
        """A line of anybody, the own ones too. One told twice (each agent hears the same chat) counts once."""
        words = plain(text)
        if any(w == who and t == words and abs(now - at) < same_s for at, w, t in reversed(self.lines)):
            return
        self.lines.append((now, who, words))
        while self.lines and now - self.lines[0][0] > KEPT_S:
            self.lines.popleft()

    def last(self, texts, now: float, who: str | None = None) -> float:
        """How long ago one of ``texts`` was said (by ``who``, else by anybody), infinity: not at all."""
        wanted = {plain(t) for t in texts}
        return min((now - at for at, w, t in self.lines if t in wanted and who in (None, w)), default=float("inf"))

    def last_of(self, who: str, now: float) -> float:
        """How long ago ``who`` said anything."""
        return min((now - at for at, w, _ in self.lines if w == who), default=float("inf"))

    def count(self, text: str, who: str, now: float, within: float) -> int:
        """How often ``who`` said this within the last seconds."""
        words = plain(text)
        return sum(w == who and t == words and now - at <= within for at, w, t in self.lines)

    def spoke(self, who: str, now: float, within: float) -> int:
        """How many lines ``who`` said within the last seconds."""
        return sum(w == who and now - at <= within for at, w, _ in self.lines)

    def fresh(self, texts, now: float, rng: random.Random, again_s: float = AGAIN_S) -> str | None:
        """One of ``texts`` nobody said within ``again_s``, ``None``: all of them were."""
        left = [t for t in texts if self.last((t,), now) > again_s]
        return rng.choice(left) if left else None

    def oldest(self, texts, now: float) -> str:
        """The one of ``texts`` said the longest ago."""
        return max(texts, key=lambda t: self.last((t,), now))

"""
Whether to answer, and how: be silent, a short word, to the point, ask back, or only do what was asked. By what goes on
(:class:`~.situation.ChatSituation`), what was said lately (:class:`~.memory.PhraseMemory`) and the persona. The words
come from the banks of lines, or from the language model: that only proposes, a line said a moment ago is not said again.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from .memory import SAME_S, PhraseMemory
from .phrases import AWAY, PHRASES, phrase_of
from .situation import ChatSituation

#: ways to answer
SILENT, SHORT, POINT, ASK, ACT = "silent", "short", "to the point", "ask back", "act"
#: answers that only say "heard you": without a fresh word for it the deed is enough
ACKS = frozenset({"ok", "follow", "come", "wait", "sit", "stand", "pull", "stay", "gather", "gather_buff", "low_mana", "afk", "ready",
                  "back", "gave", "place", "deeper_go", "thanks", "smalltalk", "again", "already", "yes"})
#: tellings nobody waits for a word on (``ready``, ``back``, ...): the chance of one, by extraversion it gets higher
TOLD = {"low_mana": 1.0, "afk": 1.0, "back": 0.5, "ready": 0.4, "gave": 0.95, "place": 0.7, "rests": 0.4}
#: requests to move: the same one again soon gets "coming" instead of the first word once more
MOVES = frozenset({"follow", "come", "gather", "gather_buff", "deeper_go"})
#: a player who asks the same again this soon got no sign of us
IMPATIENT_S = 60.0
#: a player types no more than so many lines in this time on its own account
CHATTY, CHATTY_S = 3, 30.0


@dataclass(frozen=True)
class Reply:
    """How to answer and with which lines (a key of the bank)."""

    how: str = SILENT
    key: str = ""

    @property
    def speaks(self) -> bool:
        return self.how in (SHORT, POINT, ASK)


class ReplyChooser:
    """The replies and the own lines of one character; ``memory`` may be shared by those who hear the same chat."""

    def __init__(self, name: str, persona=None, memory: PhraseMemory | None = None, rng: random.Random | None = None):
        self.name = name
        self.persona = persona
        self.memory = memory if memory is not None else PhraseMemory()
        self.rng = rng or random.Random()
        self._heard_at = 0.0

    def trait(self, name: str) -> float:
        try:
            return float(getattr(self.persona, name))
        except (AttributeError, TypeError, ValueError):
            return 0.5

    def listen(self, chat, now: float) -> None:
        """The chat of a session: every line of it once."""
        for line in list(chat):
            if line["time"] > self._heard_at:
                self._heard_at = line["time"]
                if line["channel"] != "announce":
                    self.memory.heard(self.name if line["own"] else str(line["name"]), str(line["text"]), line["time"],
                                      30.0 if line["own"] else SAME_S)

    # -- answers ----------------------------------------------------------------------------------------------------

    def to_request(self, key: str, now: ChatSituation, at: float, *, acts: bool, to_me: bool, speaker: str = "",
                   text: str = "") -> Reply:
        """A request of the party (``key``: the answer the rules have for it, ``acts``: something is done about it)."""
        if key == "unknown":
            # one asks again, once; a second unclear line of the same player is let go
            return Reply(ASK, key) if to_me or not self._asked_back(at) else Reply()
        if key == "not_my_role" and not to_me:
            return Reply()  # who can do it was meant
        if now.dead and key in ("follow", "come", "sit", "stand", "pull", "deeper_go", "gather", "gather_buff", "stay"):
            return Reply(POINT, "dead")
        if key not in ACKS:
            return Reply(POINT, key) if key else Reply(ACT if acts else SILENT)
        if text and key in MOVES and self.memory.count(text, speaker, at, IMPATIENT_S) >= 2:
            return Reply(SHORT, "again")
        chance = (0.65 if now.busy else 0.85) + 0.25 * self.trait("extraversion")
        if self.memory.spoke(self.name, at, CHATTY_S) >= CHATTY:
            chance *= 0.3
        if to_me or self.rng.random() < chance:
            return Reply(SHORT, key)
        return Reply(ACT if acts else SILENT)

    def to_telling(self, key: str, now: ChatSituation, at: float, *, to_me: bool) -> Reply:
        """Somebody of the party tells how it is with it (no mana, away for a while, ready)."""
        chance = TOLD.get(key, 0.4) * (0.7 + 0.6 * self.trait("extraversion")) * (0.8 if now.busy else 1.0)
        return Reply(SHORT, key) if to_me or self.rng.random() < chance else Reply()

    def to_talk(self, wants: bool, now: ChatSituation, *, to_me: bool, question: bool) -> Reply:
        """Any other line (``wants``: the persona cares to answer): in a fight only a question or the own name counts."""
        if not wants or now.busy and not (to_me or question):
            return Reply()
        return Reply(POINT if question else SHORT)

    def words(self, key: str, lines: tuple[str, ...], at: float) -> str | None:
        """One of the lines, best one not said lately; ``None``: the word was said often enough, the deed will do."""
        fresh = self.memory.fresh(lines, at, self.rng)
        if fresh is not None or not lines:
            return fresh
        oldest = self.memory.oldest(lines, at)
        return None if key in ACKS and self.memory.last((oldest,), at) < 300.0 else oldest

    def takes(self, text: str | None, at: float) -> bool:
        """Whether a proposed line (the language model's) may be said: not what was said a moment ago."""
        return bool(text) and self.memory.last((text,), at) > 600.0

    def said(self, text: str, at: float) -> None:
        self.memory.heard(self.name, text, at)

    # -- what the play tells ----------------------------------------------------------------------------------------

    def line(self, text: str, at: float) -> str | None:
        """The words for a line of the play now, ``None``: nobody needs to hear it (again)."""
        phrase = phrase_of(text)
        if phrase is None:
            return text if self.memory.last((text,), at) > 60.0 else None
        if not phrase.needed and (self.memory.last(phrase.texts, at) < phrase.gap_s
                                  or self.memory.last_of(self.name, at) < phrase.quiet_s):
            return None
        return self.memory.fresh(phrase.texts, at, self.rng) or self.memory.oldest(phrase.texts, at)

    def is_away(self, at: float) -> bool:
        """Whether the character has said lately that it is away: once is enough, to whomever."""
        phrase = next(p for p in PHRASES if p.key == AWAY)
        return self.memory.last(phrase.texts, at, self.name) < phrase.gap_s

    def still(self, text: str, at: float) -> bool:
        """The line is typed: whether another one has said it meanwhile."""
        phrase = phrase_of(text)
        if phrase is None or phrase.needed:
            return True
        return all(self.memory.last(phrase.texts, at, who) > min(phrase.gap_s, 20.0)
                   for who in {w for _, w, _ in self.memory.lines} - {self.name})

    # ---------------------------------------------------------------------------------------------------------------

    def _asked_back(self, at: float) -> bool:
        return self.memory.last(ASKS_BACK, at) < 120.0


ASKS_BACK = ("шо саме?", "не зрозумів, повтори", "в сенсі?", "тобто?", "не допер, шо зробити?", "а конкретніше?", "га?")

"""
How a persona types: short lines, small letters, ")))" for a smile, a slip of the finger now and then. Drawn from the
persona's traits, so one agent always types alike. Everything it writes is Ukrainian (with the game's English terms:
LFP, WTS, buff, SS); :func:`ukrainian` turns away a line with Russian in it.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass

#: letters of Russian only, and frequent Russian words without them (a line with one is not said)
RUSSIAN_LETTERS = set("ыэъёЫЭЪЁ")
RUSSIAN_WORDS = {"что", "это", "нет", "привет", "спасибо", "пожалуйста", "хорошо", "сейчас", "тоже", "только", "меня",
                 "тебя", "можно", "нужно", "когда", "где-то", "почему", "кто", "иди", "давай-ка", "ладно", "конечно",
                 "сегодня", "здесь", "очень", "всё", "еще", "его", "она", "они", "мы", "вы"}
SMILES = (")", "))", ")))", " :)", " xD")


def ukrainian(text: str) -> bool:
    """Whether the line has no Russian letter or frequent Russian word."""
    if RUSSIAN_LETTERS & set(text):
        return False
    words = set(re.findall(r"[а-яіїєґ'-]+", text.lower()))
    return not words & RUSSIAN_WORDS


def unslip(text: str, words: frozenset[str]) -> str:
    """
    The line as its reader takes it: a word with two neighbouring letters swapped (the slip :class:`ChatStyle` makes)
    is the one of ``words`` (small letters) it stands for: "готвоий" -> "готовий".
    """
    def right(m: re.Match) -> str:
        w = m[0].lower()
        if w in words:
            return m[0]
        swapped = (w[:i] + w[i + 1] + w[i] + w[i + 2:] for i in range(len(w) - 1))
        return next((s for s in swapped if s in words), m[0])

    return re.sub(r"[^\W\d_]{5,}", right, text)


@dataclass
class ChatStyle:
    """The typing habits of one persona; :meth:`render` applies them to a line."""

    smile: float = 0.3  # chance of a smile at the end
    lower: float = 0.8  # chance of no capital letter
    dot: float = 0.1  # chance of keeping the full stop
    typo: float = 0.03  # chance of two letters swapped in one word
    max_len: int = 60  # a longer answer is cut at a word

    @classmethod
    def from_persona(cls, persona) -> "ChatStyle":
        """The style of a :class:`~l2_agent.persona.Persona` (or anything with its traits as attributes)."""
        def trait(name: str) -> float:
            try:
                return float(getattr(persona, name))
            except (AttributeError, TypeError, ValueError):
                return 0.5
        e, c, a = trait("extraversion"), trait("conscientiousness"), trait("agreeableness")
        return cls(smile=round(0.1 + 0.5 * e * (0.5 + a), 2), lower=round(0.95 - 0.5 * c, 2), dot=round(0.4 * c, 2),
                   typo=round(0.08 * (1.0 - c), 3), max_len=int(35 + 60 * e))

    def render(self, text: str, rng: random.Random | None = None, cut: bool = True, smile: bool = True) -> str:
        """
        The line as this persona types it; ``cut``: a long line is cut (not a trade line with its numbers);
        ``smile``: a smile may end it (not an angry line).
        """
        rng = rng or random.Random()
        text = " ".join(text.split())
        if cut and len(text) > self.max_len:
            cut = text.rfind(" ", 0, self.max_len)
            text = text[:cut if cut > 10 else self.max_len].rstrip(",;: ")
        if text.endswith(".") and not text.endswith("..") and rng.random() > self.dot:
            text = text[:-1]
        if text and rng.random() < self.lower and not text[:2].isupper():  # "LFM", "WTS" stay
            text = text[0].lower() + text[1:]
        if rng.random() < self.typo:
            words = text.split(" ")
            long = [i for i, w in enumerate(words) if len(w) >= 5 and w.isalpha()]
            if long:
                i = rng.choice(long)
                w = words[i]
                j = rng.randrange(1, len(w) - 2)
                words[i] = w[:j] + w[j + 1] + w[j] + w[j + 2:]
                text = " ".join(words)
        if smile and text and text[-1] not in ")?!" and rng.random() < self.smile:
            text += rng.choice(SMILES) if text[-1].isalnum() else ""
        return text

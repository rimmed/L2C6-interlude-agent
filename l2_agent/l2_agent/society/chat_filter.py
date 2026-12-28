"""
What a language model wrote, made into one chat line or turned away with the reason (the model gets the reason once,
to try again). The persona's :class:`~.style.ChatStyle` comes after, as for the templates' lines.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..llm.schema import SAY_MAX
from ..llm.words import mend, odd_word
from .style import ukrainian

#: an answer that means "say nothing"
SILENT = {"-", "—", "...", "…", "(мовчить)", "мовчу"}
#: a placeholder instead of a real name or number
PLACEHOLDER = re.compile(r"\[[^\]]*\]|\{[^}]*\}|<[^>]*>")
#: the agent says what it is not (a joke "сам ти бот" is a player's; "я бот" is not)
CONFESSION = re.compile(r"\b(я|ми)\s+(ж\s+|же\s+|лише\s+|просто\s+|тільки\s+)?(є\s+)?"
                        r"(бот\w*|програм\w*|ші|штучн\w*|модел\w*|асистент\w*|нейромереж\w*|ai)\b", re.IGNORECASE)
#: words a player of a game hardly says about itself
MACHINE = re.compile(r"(штучн\w* інтелект\w*|мовн\w* модел\w*|нейромереж\w*|\bшi\b|\bші\b|\bai\b|chatgpt|gpt|"
                     r"асистент\w*|як модель)", re.IGNORECASE)
#: a player asked "are you a bot?" laughs, it does not assure that it is a person
HUMAN = re.compile(r"\bя\s+(ж\s+|же\s+|просто\s+)?(жива\s+|справжня\s+)?(людина|людиною|живий|не бот)\b", re.IGNORECASE)
#: Russian words the model writes in Ukrainian letters
RUSSIAN_IN_UKRAINIAN = {"нєт", "нет", "канєшно", "харашо", "спасіба", "пажалуста", "щас", "чьо", "шо-то", "самий"}
#: the model writes the command's other fields into the line ("... Ruins of Agony? why: відповів на оголошення")
FIELDS = re.compile(r"\b(why|reason|kind|args|channel)\s*[:=]", re.IGNORECASE)
#: accent marks and other combining marks (the model puts stress on words)
COMBINING = re.compile("[\u0300-\u036f]")
#: emoji and pictographs (the game shows them as squares)
EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍]")
#: "Name: text" - the model wrote the speaker in front
NAME_FRONT = re.compile(r"^\s*\[?[\w .'-]{2,20}\]?\s*:\s+")
QUOTES = "\"'«»“”„`"


@dataclass
class Checked:
    """The line to say (``""`` for nothing), or ``None`` and the problem."""

    text: str | None
    problem: str = ""

    @property
    def ok(self) -> bool:
        return self.text is not None


class ChatFilter:
    """One rule set for every agent; :meth:`check` takes the model's raw text."""

    def __init__(self, max_len: int = SAY_MAX, name: str = ""):
        self.max_len = max_len
        self.name = name

    def check(self, raw: str | None) -> Checked:
        lines = [x.strip() for x in (raw or "").splitlines() if x.strip()]
        if not lines:
            return Checked(None, "an empty answer")
        if len(lines) > 1:
            return Checked(None, "more than one line; write one chat line")
        text = lines[0]
        if self.name and text.lower().startswith(self.name.lower() + ":"):
            text = text[len(self.name) + 1:]
        elif NAME_FRONT.match(text) and not re.search(r"[а-яіїєґ]", NAME_FRONT.match(text).group(0), re.IGNORECASE):
            text = text[NAME_FRONT.match(text).end():]
        text = COMBINING.sub("", text.strip().strip(QUOTES).strip())
        if text.lower() in SILENT:
            return Checked("")
        if len(EMOJI.findall(text)) > 1:
            return Checked(None, "emoji; no emoji")
        text = " ".join(EMOJI.sub("", text).split())
        if not text:
            return Checked(None, "only emoji; no emoji")
        if PLACEHOLDER.search(text):
            return Checked(None, "a placeholder in brackets; use a real name or leave it out")
        if FIELDS.search(text):
            return Checked(None, "a field of the command inside the line; write only what the player says")
        if CONFESSION.search(text) or MACHINE.search(text):
            return Checked(None, "it says the speaker is a program; you are a person playing")
        if HUMAN.search(text):
            return Checked(None, "a player does not assure that it is a human; laugh it off or tease back")
        if len(text) > self.max_len:
            return Checked(None, f"longer than {self.max_len} characters")
        text = mend(text)
        # names of players, places and items stay as the game spells them: other words do not
        words = re.findall(r"[^\W\d_]+", text)
        latin = [w for w in words if w.isascii() and w.lower() not in GAME_WORDS]
        cyrillic = [w for w in words if not w.isascii()]
        if latin and (not cyrillic or sum(w.islower() for w in latin) > len(cyrillic)):
            return Checked(None, "Latin letters; write Ukrainian in Cyrillic")
        if not ukrainian(text) or set(re.findall(r"[а-яіїєґ'-]+", text.lower())) & RUSSIAN_IN_UKRAINIAN:
            return Checked(None, "Russian words or letters; write Ukrainian")
        problem = odd_word(text)
        return Checked(None, problem) if problem else Checked(text)


#: Latin words a Ukrainian player types as they are
GAME_WORDS = {"lfp", "lfm", "wts", "wtb", "wtt", "ss", "bss", "sps", "buff", "bb", "gg", "ok", "lol", "xd", "afk", "brb",
              "pm", "pt", "cp", "lvl", "hp", "mp", "pk", "pvp", "np", "thx", "ty", "re", "go", "omg", "kk", "dd",
              "tank", "heal", "healer", "bd", "sws", "pp", "ee", "se", "wc", "bp", "mob", "mobs", "drop", "spoil", "rb", "ty"}

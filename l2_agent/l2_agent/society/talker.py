"""
The words of an agent in the chat. :class:`Talker` decides whether to answer a routed line and asks a backend for the
words; the line then goes through the persona's :class:`~.style.ChatStyle` and the Ukrainian check.

Backends (one interface, :class:`TalkerBackend`):

* :class:`TemplateBackend` - a bank of short lines by the kind of line or the answer of a request, a few answers from
  the agent's state ("де ти?" - where it is); no language model;
* :class:`ManualBackend` - the request goes to ``<STATE_DIR>/social/<agent>.pending.jsonl`` for a person or a Claude
  session (``python -m l2_agent.society <agent> answer <id> "..."``); unanswered in ``wait_s`` the next backend speaks;
* :class:`~.llm_backend.LLMTalkerBackend` - a language model takes the same request, asked and polled as the manual
  one; when it fails the templates speak.
"""

from __future__ import annotations

import json
import random
import re
import time
import uuid
from pathlib import Path
from typing import Protocol

from ..mind.port import append_line
from .memory import SOCIAL_DIR, SocialState
from .router import (
    ALL,
    COMMAND,
    FAREWELL,
    GREETING,
    INSULT,
    ME,
    NO,
    PARTY,
    QUESTION,
    SMALLTALK,
    THANKS,
    YES,
    Routed,
    skeleton,
)
from .style import ChatStyle, ukrainian

#: the bank: answer keys of requests (:mod:`.intents`) and kinds of lines -> lines ({count}, {area}, ... from the state)
BANK: dict[str, tuple[str, ...]] = {
    "follow": ("йду", "ок, за тобою", "го", "йду за тобою"),
    "come": ("біжу", "йду", "вже йду", "ок, йду"),
    "wait": ("ок, чекаю", "стою", "добре, чекаю", "чекаю"),
    "sit": ("сідаю", "ок", "сів"),
    "stand": ("встаю", "ок", "встав"),
    "pull": ("тягну", "беру", "ок, пул"),
    "already": ("та я й так тягну", "вже тягну"),
    "give_shots": ("кидаю трейд, {count} шотів", "зараз дам {count}", "тримай {count} шотів"),
    "few_shots": ("в мене самого {count}, мало", "сорі, шотів обмаль"),
    "to_town": ("ок, в місто", "скролюсь у місто"),
    "invite": ("кидаю інвайт", "інвайт кинув", "зараз кину інвайт"),
    "not_leader": ("я не лідер", "попроси лідера"),
    "leave": ("ок, виходжу", "бб, виходжу"),
    "not_my_role": ("це не до мене", "я так не вмію"),
    "refuse_stranger": ("ми знайомі?", "сорі, ні", "ні"),
    "refuse_angry": ("ні", "сам роби"),
    "unknown": ("шо саме?", "не зрозумів, повтори", "в сенсі?"),
    "deeper_finish": ("добиваємо цю й ідемо далі", "зараз цю дочистимо і го", "ок, після цієї кімнати"),
    "deeper_go": ("го", "го, веди", "давай, я за тобою", "пішли"),
    "drink": ("ок, п'ю {what}", "випив", "п'ю"),
    "drink_which": ("яку? хасту, хілку, ману?", "на шо банку?"),
    "no_potion": ("в мене нема банок на {what}", "{what} закінчились"),
    "ok": ("ок", "добре", "+"),
    GREETING: ("привіт", "прив", "хай", "здоров", "привіт)", "о, привіт"),
    FAREWELL: ("бб", "давай, до зустрічі", "бувай", "па", "бб, до завтра"),
    THANKS: ("нема за що", "нзч", "та нема за що", "звертайся"),
    QUESTION: ("хз", "не знаю", "хм, не знаю", "в сенсі?", "шо саме?"),
    SMALLTALK: ("ага", "ну", ")", "так", "ясно", "угу"),
    INSULT: ("сам такий", "ок", "ну-ну"),
}
#: questions the agent answers from its state: pattern on the skeleton -> lines
QA: list[tuple[str, tuple[str, ...]]] = [
    (r"\b(bot|robot|ai|shi|nei?romer\w*|programa)\b", ("та ну)))", "шо?", "сам ти бот)")),
    (r"\b(lvl|lv|level|riven|rivn\w*|lvl\w*)\b", ("{level}", "{level} лвл", "{level}, а шо")),
    (r"\b(shot\w*|soulshot\w*)\b", ("шотів {shots}", "{shots} шотів")),
    (r"\b(hp|mp|mana|hil\w*)\b", ("хп {hp}, мп {mp}", "{hp} хп")),
    (r"\b(de|kudi|where)\b", ("тут, {area}", "в {area}", "біля тебе")),
    (r"\b(robimo|robim|plan|dali|what now)\b", ("качаємось далі", "фармимо тут", "ще трохи тут")),
    (r"\b(ak|iak|how)\b.*\b(spravi|ti|tam)\b", ("норм", "та норм, качаюсь", "нормально")),
]


class TalkerBackend(Protocol):
    """Anything that words an answer: the templates, a person, a language model."""

    def answer(self, request: dict) -> str | None:
        """Words for the request (``kind``, ``key``, ``text``, ``speaker``, ``state``, ``history``), or ``None``."""


class TemplateBackend:
    """Lines from :data:`BANK` and :data:`QA`; ``rng`` picks among them."""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()

    def answer(self, request: dict) -> str | None:
        state = _fill(request.get("state") or {})
        lines: tuple[str, ...] = ()
        if request.get("kind") == QUESTION:
            s = skeleton(str(request.get("text", "")))
            lines = next((ls for p, ls in QA if re.search(p, s)), ())
        lines = lines or BANK.get(str(request.get("key") or request.get("kind")), ())
        if not lines:
            return None
        try:
            return self.rng.choice(lines).format(**state, **(request.get("args") or {}))
        except (KeyError, IndexError):
            return None


class ManualBackend:
    """Requests to a person or a Claude session through files; their answer within ``wait_s`` is the agent's line."""

    def __init__(self, agent: str, folder: Path | None = None, wait_s: float = 20.0):
        folder = folder or SOCIAL_DIR
        self.pending = folder / f"{agent}.pending.jsonl"
        self.answers = folder / f"{agent}.answers.jsonl"
        self.wait_s = wait_s

    def ask(self, request: dict) -> str:
        rid = uuid.uuid4().hex[:6]
        self.pending.parent.mkdir(parents=True, exist_ok=True)
        append_line(self.pending, {"id": rid, "time": time.time(), **{k: v for k, v in request.items() if k != "state"}})
        return rid

    def answered(self, rid: str) -> str | None:
        """The answer to ``rid``: its text, ``""`` for "say nothing", ``None`` while there is none."""
        if not self.answers.exists():
            return None
        for raw in self.answers.read_text(encoding="utf-8").splitlines():
            try:
                a = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if a.get("id") == rid:
                return str(a.get("text", ""))
        return None

    def gave_up(self, rid: str) -> str:
        """A person may answer until the society stops waiting."""
        return ""

    def answer(self, request: dict) -> str | None:
        """Blocking form of :meth:`ask` + :meth:`answered` (the society asks and polls instead)."""
        rid = self.ask(request)
        deadline = time.time() + self.wait_s
        while time.time() < deadline:
            got = self.answered(rid)
            if got is not None:
                return got
            time.sleep(0.5)
        return None


def _fill(status: dict) -> dict:
    """The state words of the bank's lines."""
    return {"level": status.get("level", "?"), "area": status.get("area", "тут"),
            "shots": (status.get("items") or {}).get("soulshot_d", 0),
            "hp": f"{_pct(status.get('hp'))}%", "mp": f"{_pct(status.get('mp'))}%"}


def _pct(pair) -> int:
    try:
        return round(100 * pair[0] / max(pair[1], 1))
    except (TypeError, IndexError, ZeroDivisionError):
        return 0


class Talker:
    """The chat of one agent: whether to answer, the words, the style."""

    def __init__(self, persona, state: SocialState, backend: TalkerBackend | None = None,
                 rng: random.Random | None = None):
        self.persona = persona
        self.state = state
        self.rng = rng or random.Random()
        self.backend = backend or TemplateBackend(self.rng)
        self.style = ChatStyle.from_persona(persona)

    def trait(self, name: str) -> float:
        try:
            return float(getattr(self.persona, name))
        except (AttributeError, TypeError, ValueError):
            return 0.5

    def wants_to_answer(self, routed: Routed) -> bool:
        """Whether this persona answers the line at all (a request is always answered)."""
        if routed.own or routed.to not in (ME, PARTY, ALL) or routed.kind in (YES, NO):
            return False
        if routed.kind == COMMAND:
            return routed.to in (ME, PARTY)
        e = self.trait("extraversion")
        if routed.to == ME:
            return routed.kind != INSULT or self.rng.random() < 0.5
        chance = {GREETING: 0.3 + 0.6 * e, FAREWELL: 0.3 + 0.6 * e, THANKS: 0.5, QUESTION: 0.7,
                  SMALLTALK: 0.1 + 0.3 * e, INSULT: 0.2}.get(routed.kind, 0.0)
        if routed.to == ALL:
            chance *= 0.25
        return self.rng.random() < chance

    def request(self, routed: Routed, status: dict, key: str = "", args: dict | None = None) -> dict:
        """The request to a backend."""
        return {"kind": routed.kind, "key": key, "args": args or {}, "text": routed.text, "speaker": routed.speaker,
                "channel": routed.channel, "agent": self.state.agent, "state": status,
                "history": self.state.conversations.last(routed.speaker, 10)}

    def words(self, request: dict) -> str | None:
        """The backend's words in the persona's style, or ``None`` (nothing to say, or not Ukrainian)."""
        text = self.backend.answer(request)
        return self.finish(text)

    def finish(self, text: str | None, cut: bool = True, smile: bool = True) -> str | None:
        if not text:
            return None
        text = self.style.render(text, self.rng, cut, smile)
        return text if text and ukrainian(text) else None

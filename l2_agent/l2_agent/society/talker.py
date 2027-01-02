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
from ..talk.chooser import ASKS_BACK, ReplyChooser
from ..talk.memory import PhraseMemory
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
    "follow": ("йду", "ок, за тобою", "го", "йду за тобою", "іду-іду", "за тобою", "погнали", "веди", "біжу за тобою"),
    "come": ("біжу", "йду", "вже йду", "ок, йду", "зараз буду", "секунду, біжу", "іду", "підходжу", "уже біжу"),
    "come_after": ("доб'ю і йду", "зараз, цих доб'ю", "секунду, доб'ємо й біжу", "після цих підійду"),
    "wait": ("ок, чекаю", "стою", "добре, чекаю", "чекаю", "ок, стою", "стоп так стоп", "завмер", "жодного кроку"),
    "sit": ("сідаю", "сів", "ок, сідаю", "присів", "о, перекур", "сиджу"),
    "sit_after": ("доб'ю і сяду", "ок, після цих", "зараз доб'ємо й сядем", "ага, тільки цих доб'ю", "добили і сідаю"),
    "stand": ("встаю", "встав", "ок, встаю", "на ногах", "підйом"),
    "pull": ("тягну", "ок, пул", "пулю", "погнали", "зараз приведу", "йду по мобів", "ок, починаю", "поїхали"),
    "stay": ("ок, тут", "добре, лишаємось", "ок, тут і б'ємо", "ага, нормальне місце", "домовились"),
    "gather": ("йду", "ок, сідаю біля тебе", "вже біжу", "ок, реген", "о, перекур", "йду, сідаю"),
    "gather_buff": ("йду", "біжу на баф", "ок, давай баф", "підходжу", "йду, бафай", "о, баф, біжу"),
    "already": ("та я й так тягну", "вже тягну", "так тягну ж", "вже"),
    "again": ("бачу, секунду", "та чую)", "зараз-зараз", "вже роблю", "так-так", "секунду"),
    "dead": ("я лежу)", "лежу, підніміть", "спершу підніми", "труп не ходить)", "рес плз, лежу", "мене б хто підняв"),
    "low_mana": ("ок", "ок, поки без бафу", "нічого, тягнемо", "сиди на ману, ми самі", "ок, не спіши", "добре, набирай",
                 "без бафу поб'ємо", "зрозумів, без бафу"),
    "afk": ("ок", "давай", "ок, чекаємо", "добре, ми тут", "давай, не спіши", "ок, ми поки поб'ємо"),
    "ready": ("го", "ок", "погнали", "поїхали", "ну го", "о, супер"),
    "back": ("о, го", "нарешті)", "го далі", "ок", "о, живий"),
    "gave": ("ок", "ага, дяк", "бачу", "ок, дяк", "прийнято"),
    "place": ("бачу", "ок", "ага", "норм кімната", "о, норм", "ага, бачу"),
    "rests": ("ок", "давай", "ок, сиди", "сиди, я пригляну"),
    "give_shots": ("кидаю трейд, {count} шотів", "зараз дам {count}", "тримай {count} шотів"),
    "few_shots": ("в мене самого {count}, мало", "сорі, шотів обмаль", "в самого {count} лишилось"),
    "to_town": ("ок, в місто", "скролюсь у місто", "ок, сое", "го в місто"),
    "invite": ("кидаю інвайт", "інвайт кинув", "зараз кину інвайт", "лови інвайт", "тримай паті"),
    "not_leader": ("я не лідер", "попроси лідера", "корона не в мене"),
    "leave": ("ок, виходжу", "бб, виходжу", "ок, пішов"),
    "not_my_role": ("це не до мене", "я так не вмію", "я не бафер)", "не той клас"),
    "refuse_stranger": ("ми знайомі?", "сорі, ні", "ні", "нє, дякую"),
    "refuse_angry": ("ні", "сам роби", "ага, зараз", "обійдешся"),
    # buffs asked for from outside the party (:mod:`.favours`)
    "favour_yes": ("ок, секунду", "зараз", "стій там, зараз", "ок, стій", "сек, іду", "давай, стій на місці"),
    "favour_done": ("тримай)", "готово", "на здоров'я", "є, біжи", "лови)", "все, вдалого полювання"),
    "favour_no": ("сорі, ні", "не зараз", "сорі, мана для своїх", "нє, бережу ману", "попроси когось іншого"),
    "favour_fight": ("не зараз, б'юсь", "після бою", "зайнято, хілю своїх", "ой, не до того зараз"),
    "favour_busy": ("сорі, руки зайняті", "не зараз, торгую", "пізніше, маю справу"),
    "favour_mana": ("мани мало, сорі", "мана на нулі", "нема мани, пізніше", "мп мало, треба набрати"),
    "favour_far": ("я далеко, підійди", "ти де? не бачу", "підійди ближче"),
    "favour_store": ("закрий магазин спершу", "ти ж у магазині сидиш"),
    "favour_lately": ("щойно ж давали)", "та на тобі ще все висить", "вже було, почекай трохи"),
    "favour_cannot": ("щось не виходить", "сорі, не вийшло", "не дає чомусь"),
    "favour_party_only": ("в мене все тільки для паті", "сорі, мої чанти лише на паті"),
    # adena for a teleport (:mod:`.fare_talk`); every ask has to be read as one (``asks_fare``), no answer may
    "fare_ask": ("не вистачає {lack} на тп, я в {town} біля гк, підкиньте хто може", "застряг в {town}, треба {lack} адени на тп, підкинете?",
                 "стою в {town} біля гк, бракує {lack} на телепорт, виручіть", "народ, підкиньте {lack} на тп, сиджу в {town} без адени",
                 "{town}, гк: не вистачає {lack} адени на тп, скиньте плз"),
    "fare_ask_here": ("не вистачає {lack} на тп, підкиньте хто може", "треба {lack} адени на тп, виручіть", "бракує {lack} на телепорт, підкинете?"),
    "fare_yes": ("ок, зараз підкину", "зараз принесу", "несу, нікуди не йди", "ок, зараз підійду", "секунду, несу"),
    "fare_no": ("сорі, ні", "сам на мілині", "не цього разу", "сорі, самому треба"),
    "fare_poor": ("в самого стільки нема", "сорі, сам порожній", "ого, багато, стільки не маю"),
    "fare_lately": ("я ж тобі вже кидав сьогодні", "двічі на день не можу)", "сорі, сьогодні вже давав"),
    "fare_busy": ("не зараз, зайнятий", "сорі, зайнятий, попроси ще когось", "руки зайняті, пізніше"),
    "fare_far": ("я далеко, не дійду", "сорі, далеко до тебе", "не встигну, я на іншому кінці"),
    "fare_cannot": ("сорі, не вийшло", "щось не виходить, сорі", "не виходить, попроси ще когось"),
    "fare_thanks": ("дякую, виручив!", "о, дяк, врятував)", "дякую! вже їду", "дяк, з мене пиво)"),
    "fare_off": ("відбій, вже вистачає, дякую", "відбій, вже маю, дяк", "все, відбій, адена вже є, дякую"),
    # recommendations (:mod:`.recommend`)
    "rec_done": ("кинув)", "готово", "є", "тримай", "все, ти трохи синіший)"),
    "rec_party": ("рекнув тебе, гарно пограли", "кинув рек, дяк за паті", "рек тобі, було круто", "тримай рек за паті)"),
    "rec_thanks": ("дяк за допомогу, рек від мене", "кинув тобі рек, виручив", "рек тобі, дякую", "тримай рек, дяк)"),
    "rec_back": ("і тобі рек)", "дяк, взаємно)", "о дяк, кинув у відповідь"),
    "rec_got": ("о, дяк за рек)", "дякую за рек", "дяк)", "ого, дякую"),
    "rec_exchange": ("ок, ти перший)", "давай, кидай, я у відповідь", "го, кинеш, я одразу теж", "ок, чекаю на твій"),
    "rec_no": ("сорі, ні", "бережу для своїх", "та ми ж навіть не грали разом", "не сьогодні", "для своїх тримаю)"),
    "rec_none": ("на сьогодні вже всі роздав", "скінчились, завтра", "сорі, порожньо до завтра"),
    "rec_already": ("сьогодні ж уже було)", "так я ж уже кидав, завтра", "двічі на день не можна"),
    "rec_young": ("я ще малий, з 10 лвл можна", "в мене ще лвл не той"),
    "rec_full": ("тобі вже нікуди синіти)", "не дає, в тебе максимум"),
    "rec_far": ("не бачу тебе, підійди", "ти де? підійди ближче"),
    "rec_fight": ("не зараз, б'юсь", "пізніше, зайнятий", "ой, не до того зараз"),
    "unknown": ASKS_BACK,
    "deeper_finish": ("добиваємо цю й ідемо далі", "зараз цю дочистимо і го", "ок, після цієї кімнати", "доб'ємо тут і далі",
                      "ага, тільки цих приберемо", "ще цих і го"),
    "deeper_go": ("го", "го, веди", "давай, я за тобою", "пішли", "можна", "давай", "я за", "та го"),
    "drink": ("ок, п'ю {what}", "випив", "п'ю", "ковтнув", "є, випив"),
    "drink_which": ("яку? хасту, хілку, ману?", "на шо банку?", "яку саме банку?"),
    "no_potion": ("в мене нема банок на {what}", "{what} закінчились", "нема {what}, порожньо"),
    "ok": ("ок", "добре", "+", "ага", "окей", "прийняв", "гаразд", "зроблю"),
    GREETING: ("привіт", "прив", "хай", "здоров", "о, привіт", "вітаю", "ку", "йо", "привіт, як воно?"),
    FAREWELL: ("бб", "давай, до зустрічі", "бувай", "па", "бб, до завтра", "дяк за паті, бб", "давай, гарно побили",
               "бб, було круто", "до завтра", "дякую за паті"),
    THANKS: ("нема за що", "нзч", "та нема за що", "звертайся", "будь ласка", "та пусте", "на здоров'я"),
    QUESTION: ("хз", "не знаю", "хм, не знаю", "без поняття", "а хто його зна", "не в курсі", "треба глянути"),
    SMALLTALK: ("ага", "угу", "ясно", "зрозумів", "буває", "ну так", "та да"),
    INSULT: ("сам такий", "ну-ну", "ага, розказуй", "охолонь", "і тобі привіт"),
}
#: questions the agent answers from its state: pattern on the skeleton -> lines
QA: list[tuple[str, tuple[str, ...]]] = [
    (r"\b(bot|robot|ai|shi|nei?romer\w*|programa)\b", ("та ну)))", "шо?", "сам ти бот)")),
    (r"\b(pet|drakonc\w*|straider\w*|ulublen\w*)\b|\b(tv\w+|zvat\w*) (.* )?vov[kc]\w*", ("{pet}",)),
    (r"\b(lvl|lv|level|riven|rivn\w*|lvl\w*)\b", ("{level}", "{level} лвл", "{level}, а шо")),
    (r"\b(shot\w*|soulshot\w*)\b", ("шотів {shots}", "{shots} шотів")),
    (r"\b(hotov\w*|gotov\w*|redi|ready)\b", ("готовий", "так", "+", "готовий, го", "давно)")),
    (r"\b(hp|mp|mana|hil\w*)\b", ("хп {hp}, мп {mp}", "{hp} хп", "мп {mp}")),
    (r"\b(de|kudi|where)\b", ("тут, {area}", "в {area}", "біля тебе")),
    (r"\b(robimo|robim|plan|dali|what now)\b", ("качаємось далі", "фармимо тут", "ще трохи тут")),
    (r"\b(ak|iak|how)\b.*\b(spravi|ti|tam)\b", ("норм", "та норм, качаюсь", "нормально")),
]


class TalkerBackend(Protocol):
    """Anything that words an answer: the templates, a person, a language model."""

    def answer(self, request: dict) -> str | None:
        """Words for the request (``kind``, ``key``, ``text``, ``speaker``, ``state``, ``history``), or ``None``."""


class TemplateBackend:
    """Lines from :data:`BANK` and :data:`QA`; the ``chooser`` takes one not said lately, else ``rng`` picks."""

    def __init__(self, rng: random.Random | None = None, chooser: ReplyChooser | None = None):
        self.rng = rng or random.Random()
        self.chooser = chooser

    def answer(self, request: dict) -> str | None:
        state = _fill(request.get("state") or {})
        lines: tuple[str, ...] = ()
        if request.get("kind") == QUESTION:
            s = skeleton(str(request.get("text", "")))
            lines = next((ls for p, ls in QA if re.search(p, s)), ())
        lines = lines or BANK.get(str(request.get("key") or request.get("kind")), ())
        if not lines:
            return None
        words = {**state, **(request.get("args") or {})}
        said = []
        for line in lines:
            try:
                said.append(line.format(**words))
            except (KeyError, IndexError):
                continue
        if not said:
            return None
        if self.chooser is None:
            return self.rng.choice(said)
        return self.chooser.words(str(request.get("key") or request.get("kind")), tuple(said),
                                  float(request.get("now") or time.time()))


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
            "hp": f"{_pct(status.get('hp'))}%", "mp": f"{_pct(status.get('mp'))}%",
            "pet": _pet(status.get("pet"))}


def _pet(pet: dict | None) -> str:
    """The pet as its player would say it."""
    if not pet:
        return "та нема в мене нікого"
    name = f", звати {pet['name']}" if pet.get("name") else ""
    return f"{pet['kind']}, {pet['level']} лвл{name}" + (f", вже {pet['days']} дн. зі мною" if pet.get("days", 0) > 1 else "")


def _pct(pair) -> int:
    try:
        return round(100 * pair[0] / max(pair[1], 1))
    except (TypeError, IndexError, ZeroDivisionError):
        return 0


class Talker:
    """The chat of one agent: whether to answer, the words, the style."""

    def __init__(self, persona, state: SocialState, backend: TalkerBackend | None = None,
                 rng: random.Random | None = None, memory: PhraseMemory | None = None):
        self.persona = persona
        self.state = state
        self.rng = rng or random.Random()
        self.chooser = ReplyChooser(state.agent, persona, memory, self.rng)
        self.backend = backend or TemplateBackend(self.rng, self.chooser)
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
        # who leaves the party is not let go without a word
        chance = {GREETING: 0.3 + 0.6 * e, FAREWELL: 0.9 if routed.to == PARTY else 0.3 + 0.6 * e, THANKS: 0.5, QUESTION: 0.7,
                  SMALLTALK: 0.1 + 0.3 * e, INSULT: 0.2}.get(routed.kind, 0.0)
        if routed.to == ALL:
            chance *= 0.25
        return self.rng.random() < chance

    def request(self, routed: Routed, status: dict, key: str = "", args: dict | None = None,
                now: float | None = None) -> dict:
        """The request to a backend."""
        return {"now": now, "kind": routed.kind, "key": key, "args": args or {}, "text": routed.text, "speaker": routed.speaker,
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

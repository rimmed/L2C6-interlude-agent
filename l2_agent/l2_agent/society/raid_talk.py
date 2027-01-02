"""
What players write to one another about raid bosses (:class:`RaidTalk`): who gathers for which boss, who goes to see whether
it stands there, what he found, who waits beside it. The agents write these lines and read them of each other and of players.
"""

from __future__ import annotations

import random
import re

from .haggle import amount
from .party_contract import ROLE_WORDS
from .router import skeleton
from .style import unslip

ALIVE, KILLED, GONE, TAKEN = "alive", "killed", "gone", "taken"
#: words of the bosses' names that anybody writes of other things as well: alone they name no boss
COMMON = frozenset("lord king queen prince princess chief knight guard captain leader beast soul spirit zombie herald hunter "
                   "priest wizard warrior master giant shadow ghost dragon demon orc elf dark death blood fire".split())
RAID = re.compile(r"\b(rb|reid\w*|raid\w*|bos+\w*)\b")
#: "глянеш, чи стоїть", "хто збігає глянути"; "я гляну"; "го разом глянемо"
ASKS_LOOK = re.compile(r"(глян|перевір|подив|розвід)\w*.*\?", re.I)
LOOKS = re.compile(r"\b(я|ок|зараз|сек|давай)\b.*\b(гляну|перевірю|подивлюсь|збігаю)\b", re.I)
TOGETHER = re.compile(r"\bразом (глян|перевір|збіга|подив)\w*", re.I)
STATES = ((TAKEN, re.compile(r"\b(зайнят\w*|вже б.ють|чека\w+ (своє |інше )?паті|б'ють інші)\b", re.I)),
          (KILLED, re.compile(r"\b(вбили|убили|завалили|мертв\w*|готовий)\b", re.I)),
          (GONE, re.compile(r"\b(нема\w*|не було|відсутн\w*|не стоїть|пусто)\b", re.I)),
          (ALIVE, re.compile(r"\b(стоїть|стояв|живий|жива|на місці)\b", re.I)))
GOES = re.compile(r"\b(йдемо|ідемо|йдем|го|погнали|рушаємо)\b", re.I)
OFF = re.compile(r"^\s*(відбій|розходимось)\b", re.I)
ASKS_WAITING = re.compile(r"\b(чекаєте|чекаєш|займаєте|займаєш|ваш)\b.*\?", re.I)
YES = re.compile(r"^\s*(так|да|ага|угу|\+|наш|чекаємо|ми)\b|^\s*\+", re.I)
NO = re.compile(r"\b(гляну|перевірю)\b.*\?|^\s*(ні|нє|не|сорі)\b", re.I)
#: "якщо впаде Scale Mail, я б забрав"; "Ann, тримай Scale Mail"; "Ann, Scale Mail у мене, віддам за 50к"
WISHES = re.compile(r"\b(якщо|коли|як) (впаде|випаде|ніхто не проти)\b", re.I)
GIVES = re.compile(r"^\s*(\w+)[,:]? .*\b(тримай|твій|твоя|твоє|твої)\b", re.I)
SELLS = re.compile(r"^\s*(\w+)[,:]? .*\bза (\d+(?:[.,]\d+)?)\s*(kk|кк|k|к|m|м)?(?!\w)", re.I)
TAKES = re.compile(r"\b(беру|заберу|давай|ок|окей)\b", re.I)
DEAR = re.compile(r"\b(за)?дорого\b", re.I)

WORDS: dict[str, tuple[str, ...]] = {
    "ad": ("збираю паті на рб {boss}, {low}-{high}, треба {roles}{item}", "LFM {roles} {low}-{high}, рб {boss}{item}",
           "йдемо на рб {boss}, {low}-{high}, треба {roles}{item}", "набираю в паті на рб {boss}, {low}-{high}, потрібен {roles}{item}"),
    "ad_there": ("стою біля {boss}, він на місці. збираю паті {low}-{high}, треба {roles}", "{boss} стоїть, збираю паті на рб {low}-{high}, треба {roles}"),
    "ask": ("візьмеш у паті на {boss}? {level} {role}{item}", "привіт, візьмеш на рб {boss}? {role} {level}, хочу в паті{item}"),
    "offer": ("го в паті? я {level} {role}, збираю на рб {boss}", "привіт, ходи в паті, йдемо на рб {boss}. я {role} {level}",
              "бачу шукаєш, го в паті на рб {boss}?"),
    "look_friend": ("привіт! глянеш, чи стоїть {boss}? я поки паті зберу", "слухай, збираю на рб. глянеш, чи {boss} на місці?"),
    "look_party": ("хто збігає глянути, чи стоїть {boss}?", "поки збираємось, хтось гляне, чи {boss} стоїть?"),
    "looks": ("я гляну", "ок, зараз гляну", "зараз гляну, чекайте"),
    "looks_friend": ("ок, зараз гляну", "давай, гляну, збирай"),
    "looks_both": ("давай разом глянемо, зустрінемось там", "го разом збігаємо"),
    "looks_not": ("сорі, не можу зараз", "ні, сорі, зайнятий"),
    "self_looks": ("сам гляну, чи стоїть",),
    "alive": ("{boss} стоїть, чекаю біля нього", "є, {boss} стоїть. я тут, підтягуйтесь", "{boss} на місці, постою тут"),
    "gone": ("{boss} нема", "пусто, {boss} нема на місці", "нема {boss}, тут пусто"),
    "taken": ("{boss} зайнятий, там {who} чекає паті", "біля {boss} вже стоїть {who}, зайнятий"),
    "fought": ("{boss} вже б'ють інші", "запізнились, {boss} вже б'ють інші"),
    "lost_way": ("не дійшов до {boss}, сорі", "не зміг дійти, хз чи {boss} там"),
    "waiting": ("чекаєте паті на {boss}?", "ви на {boss} чекаєте?"),
    "ours": ("так, чекаємо своє паті", "так, зараз наші підійдуть"),
    "call": ("все, йдемо на {boss}", "погнали, йдемо на {boss}", "го, йдемо на {boss}"),
    "other": ("{old} не вийде, йдемо на {boss}", "тоді йдемо на {boss}, він по силах"),
    "other_gather": ("{old} не вийде, збираємось тепер на {boss}", "тоді збираємо на {boss}"),
    "first": ("ну ми теж уже зібрались, йдемо", "не здаємось, йдемо як домовлялись"),
    "off": ("відбій, {boss} сьогодні не вийде", "відбій, розходимось"),
    "item": ("якщо впаде {item}, я б забрав", "мені б {item} з нього, якщо впаде", "{item} беру, якщо ніхто не проти"),
    "gives": ("{who}, тримай {item}, як домовлялись", "{who}, {item} твій, кидаю трейд"),
    "sells": ("{who}, {item} у мене, віддам за {price}", "{who}, {item} випав мені, забереш за {price}?"),
    "thanks": ("о, дякую!", "дяк!! приймаю"),
    "takes": ("ок, беру", "беру, дякую"),
    "dear": ("дорого, сорі", "задорого для мене, лишай собі"),
    "done": ("гг, дяк всім за {boss}! бб", "гарно зайшов {boss}, дякую всім", "дяк за паті, бб"),
    "failed": ("ну, не цього разу. дяк всім, бб", "наступного разу заберемо. бб"),
    "farewell": ("мене на рб кличуть, дяк за паті! бб", "піду на рб, дяк всім, бб"),
    "state_alive": ("{boss} стояв, коли я був там", "бачив, {boss} стоїть"),
    "state_killed": ("{boss} вбили", "ні, {boss} мертвий"),
    "state_gone": ("{boss} нема, я дивився", "не було {boss}"),
}
KNOWN = frozenset(w for lines in WORDS.values() for line in lines for w in re.findall(r"[^\W\d_]{5,}", line.lower()))


def tokens(name: str) -> list[str]:
    """The words of a boss's name as they are heard: "Greyclaw Kutus" -> greiclav, kutus."""
    return [skeleton(w) for w in re.findall(r"[^\W\d_]+", name) if len(w) >= 4]


class RaidTalk:
    """The words and the ears of one agent for raid bosses."""

    def __init__(self, rng: random.Random):
        self.rng = rng
        self._last: dict[str, str] = {}
        self._tokens: dict[str, list[str]] = {}

    # -- its ears -----------------------------------------------------------------------------------------------------------

    def boss_in(self, text: str, bosses: list[dict]) -> dict | None:
        """The boss (``name``) of those known that a line names, whole or by its own word, in Latin or Cyrillic letters."""
        names = frozenset(w for b in bosses for w in re.findall(r"[^\W\d_]{5,}", b["name"].lower()))
        said = re.findall(r"[a-z]+", skeleton(unslip(text, names)))
        common = {skeleton(w) for w in COMMON}
        best, found = 0.0, None
        for b in bosses:
            words = self._tokens.setdefault(b["name"], tokens(b["name"]))
            hits = [w for w in words if any(s.startswith(w) and len(s) <= len(w) + 2 for s in said)]
            score = sum(0.4 if w in common else 1.0 for w in hits)
            if words and len(hits) == len(words):
                score = max(score, 1.0)
            if score == best:
                found = None if score else found  # two of them go by this word
            if score > best:
                best, found = score, b
        return found if best >= 1.0 else None

    @staticmethod
    def about_raid(text: str) -> bool:
        return RAID.search(skeleton(text)) is not None

    @staticmethod
    def state_in(text: str) -> str:
        """What a line tells of a boss, "": nothing, or it asks."""
        text = unslip(text, KNOWN)
        return "" if "?" in text else next((state for state, p in STATES if p.search(text)), "")

    @staticmethod
    def asks_state(text: str) -> bool:
        text = unslip(text, KNOWN)
        return "?" in text and not ASKS_LOOK.search(text) and any(p.search(text) for _, p in STATES)

    @staticmethod
    def asks_look(text: str) -> bool:
        return ASKS_LOOK.search(unslip(text, KNOWN)) is not None

    @staticmethod
    def looks(text: str) -> bool:
        text = unslip(text, KNOWN)
        return "?" not in text and LOOKS.search(text) is not None

    @staticmethod
    def together(text: str) -> bool:
        return "?" not in text and TOGETHER.search(unslip(text, KNOWN)) is not None

    @staticmethod
    def refuses(text: str) -> bool:
        return NO.search(unslip(text, KNOWN)) is not None

    @staticmethod
    def agrees(text: str) -> bool:
        return YES.search(text) is not None

    @staticmethod
    def asks_waiting(text: str) -> bool:
        return ASKS_WAITING.search(unslip(text, KNOWN)) is not None

    @staticmethod
    def goes(text: str) -> bool:
        return "?" not in text and GOES.search(unslip(text, KNOWN)) is not None

    @staticmethod
    def off(text: str) -> bool:
        return OFF.search(unslip(text, KNOWN)) is not None

    @staticmethod
    def wishes(text: str) -> bool:
        """Somebody says what it would like to have of the drop."""
        return WISHES.search(unslip(text, KNOWN)) is not None

    @staticmethod
    def hands(text: str) -> tuple[str, int] | None:
        """(to whom, for how much) when a line gives or sells a piece to one of the party."""
        text = unslip(text, KNOWN)
        if m := SELLS.search(text):
            return m[1], amount(m[2], m[3])
        return (m[1], 0) if "?" not in text and (m := GIVES.search(text)) else None

    @staticmethod
    def takes(text: str) -> bool:
        return TAKES.search(unslip(text, KNOWN)) is not None

    @staticmethod
    def too_dear(text: str) -> bool:
        return DEAR.search(unslip(text, KNOWN)) is not None

    # -- its words ----------------------------------------------------------------------------------------------------------

    def short(self, name: str) -> str:
        """A boss as players call it: "Kutus" for Greyclaw Kutus, more often the longer the name."""
        words = [w for w in name.split() if len(w) >= 5 and w.lower() not in COMMON and w[0].isupper()]
        return words[-1].rstrip("'") if words and len(name.split()) > 1 and self.rng.random() < 0.6 else name

    def say(self, key: str, **words) -> str:
        if "roles" in words:
            words["roles"] = " і ".join(dict.fromkeys(ROLE_WORDS.get(r, r) for r in words["roles"][:2]))
        if "role" in words:
            words["role"] = ROLE_WORDS.get(words["role"], words["role"])
        lines = [x for x in WORDS[key] if x != self._last.get(key)] or list(WORDS[key])
        self._last[key] = line = self.rng.choice(lines)
        return line.format(**words)

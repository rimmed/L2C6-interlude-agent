"""
How two players agree on a party in whispers (:class:`PartyTalk`): what a whisper means for a party, by rules, and the
words for each move, one of several, never the one said last. The agents write these lines to each other and to the
players alike, and read them from both.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass

from ..talk.phrases import phrase_of
from .ads import level_in, place_in, roles_in
from .party_contract import ROLE_WORDS
from .router import skeleton
from .style import unslip

#: what a whisper means: asks to be taken, offers a place, agrees, refuses, asks who one is, says who it is
ASK, OFFER, AGREE, REFUSE, WHO, FACTS = "ask", "offer", "agree", "refuse", "who", "facts"
#: the leader of a party of two asks another leader to take both: "нас двоє: я 45 дд і Kora 44 хіл"
BOTH = "both"
_BOTH = re.compile(r"нас двоє: я (\d{1,2}) (\S+) і (\S+) (\d{1,2}) ([^\s,.?!]+)", re.IGNORECASE)
#: ... and tells its own party whose invitation comes next
_JOINS = re.compile(r"об'єднуємось з (\S+?),", re.IGNORECASE)

#: meaning -> patterns on the skeleton, the first that matches (a refusal first: "ні, вже в паті")
MEANINGS: list[tuple[str, tuple[str, ...]]] = [
    (REFUSE, (r"^(ni|ne|no|nea|nope)\b", r"\b(sori|sorri|vibac\w*|peredumav\w*)\b", r"\bne (treba|hocu|mozu|zaraz)\b",
              r"\bvze (v pati|znaish\w*|povn\w*|nabral\w*|ie)\b", r"\b(solo|sam kacaus)\b", r"\bpovn[ai]\b")),
    (WHO, (r"\b(ak[ia]?i?|ako\w*|shcho za|sho za|hto ti)\b.*\b(lvl|lv|riven|rivn\w*|klas\w*|prof\w*)", r"^(lvl|klas|prof\w*)\b.*\?",
           r"\b(hto|sho) ti\b.*\?")),
    (OFFER, (r"\b(ho|go|hodi|pidesh|idesh|hocesh|davai|bazaesh)\b.*\bpati\b", r"\b(treba|potrib\w*|shuka\w*)\b.*\b(hil|tank|d|spoil)\w*")),
    (ASK, (r"\b(viz?mesh|vizmi\w*|vizmit\w*|vozmesh|prii?mesh|prii?mit\w*|bere(sh|te))\b",
           r"\b(mozna|mozu|hocu) (do vas|v pati|z vami|do tebe|u pati)\b", r"\b(ie|e) misc\w*\b", r"\bv pati\b.*\?")),
    (AGREE, (r"^(\+|tak|ok|okei|da|ho|go|davai|zgod\w*|aha|uhu|lad\w*|dobre|haraz\w*|plus|bazau|zaprosui|kidai|kin)\b",
             r"^\+", r"\b(kidai|kin\w*|zaraz|lovi|trimai)\b.*\b(inv\w*|zaprosh\w*|pati)\b")),
]

WORDS: dict[str, tuple[str, ...]] = {
    "ask": ("візьмеш у паті? {level} {role}", "привіт, візьмеш? {role} {level}, у паті хочу", "можна до вас? {level} {role}, паті шукаю",
            "ще є місце в паті? я {role} {level}"),
    "offer": ("го в паті? я {role} {level}, йдемо в {place}", "привіт, ходи в паті, ми в {place}. я {level} {role}",
              "го в паті на {place}? в мене {role} {level}", "бачу шукаєш, го в паті? {place}"),
    "ask_both": ("нас двоє: я {level} {role} і {mate} {mate_level} {mate_role}. візьмете обох?",
                 "привіт, нас двоє: я {level} {role} і {mate} {mate_level} {mate_role}, об'єднаємось?"),
    "joins": ("об'єднуємось з {leader}, зараз прийде інвайт", "об'єднуємось з {leader}, приймай інвайт від нього"),
    "agree_invite": ("+, кидаю інвайт", "ок, лови інвайт", "го, зараз кину інвайт", "давай, кидаю інвайт", "так, кидаю інвайт"),
    "agree": ("+, кидай інвайт", "го, кидай", "давай, кидай інвайт", "ок, кидай інвайт", "так, го"),
    "who": ("який лвл і клас?", "який в тебе лвл і клас?", "хто ти, який клас і лвл?"),
    "facts": ("{level} {role}", "{role} {level}", "я {role}, {level} лвл"),
    "full": ("сорі, вже повна", "сорі, вже набрали", "ні, вже повні, сорі"),
    "not_fit": ("сорі, по лвл не підходиш", "сорі, шукаємо іншого по лвл", "ні, сорі, лвл не той"),
    "no": ("сорі, я поки соло", "ні, дякую, поки сам", "сорі, не зараз", "нє, поки соло качаюсь"),
    "in_party": ("сорі, я вже в паті", "сорі, вже знайшов паті", "ні, вже в паті, сорі"),
    "ready_ask": ("всі готові?", "готові?", "ну шо, всі готові?", "готові всі? банки, соски, сое є?"),
    "ready": ("готовий", "готовий, го", "я готовий", "+, готовий"),
    "ready_less": ("готовий, але {lack} малувато", "готовий, {lack} мало, але піде"),
    "shopping": ("сек, докуплюсь", "зараз, збігаю докуплюсь", "секунду, в магазин і готовий буду"),
    "go": ("го, йдемо в {place}", "погнали в {place}", "йдемо в {place}, збір там", "все, рушаємо в {place}"),
    "here": ("ми в {place}, підтягуйся", "тут є місце, {place}, біжи до нас", "збір в {place}, чекаємо"),
    "arrived": ("я на місці", "тут", "прийшов"),
    "at_gate": ("я біля гк, сам до вас не дійду, там багато агресивних. заберете?", "стою біля гк, самому туди не пройти, підійдіть за мною",
                "я біля гк, дорога до вас небезпечна для одного, заберіть мене"),
    "where": ("я біля гк, нікого нема. де ви?", "стою біля гк, де всі?", "я на місці збору, а вас нема. ви де?"),
    "fetch": ("{name}, стій там, зараз підійдемо", "{name}, чекай біля гк, йдемо за тобою", "ок, {name}, зараз заберемо"),
    "back_soon": ("я в місті, вже повертаюсь", "зараз прибіжу назад", "секунду, біжу назад до вас"),
    "resupply": ("{lack} закінчились, збігаю в місто", "в мене {lack} по нулях, швидко в місто і назад"),
    "farewell": ("все, мені пора. дяк за паті, бб", "я все на сьогодні, дякую за паті", "дяк всім, піду, бб", "мені пора, гарно побили, бб"),
    "farewell_deaths": ("сорі, забагато смертей, я пас. бб", "не йде сьогодні, я пішов, сорі", "все, досить лежати, бб"),
    "farewell_lost": ("сорі, не можу до вас дійти, бб", "не добираюсь до вас, вийду, сорі"),
    "farewell_clan": ("сорі, клан кличе на квест, піду. бб", "мушу йти, кланові треба поміч з квестом. дякую за паті"),
    "farewell_quest": ("піду робити квест на профу. дяк за паті, бб", "мені час на профу, йду на квест. дякую всім, бб",
                       "все, йду здавати профу, дякую за паті. бб"),
    "clan_done": ("все, тут зробили. дякую всім, паті розпускаю", "на сьогодні тут усе, дяк всім за поміч! бб"),
    "regroup": ("вертайтесь всі в місто, зберемось і підемо разом", "я в місті. вертайтесь теж, сам до вас не дійду"),
    "farewell_wait": ("довго збираємось, я піду. бб", "щось не збираємось сьогодні, пас, сорі", "не дочекаюсь, піду. бб всім"),
    "empty": ("тут пусто, го в {place}", "нема кого бити, йдемо в {place}", "мобів нема, міняємо місце, йдемо в {place}"),
    "thin": ("мало мобів на нас, го в {place}", "більше чекаємо ніж б'ємо, йдемо в {place}",
             "тут тіснувато, го в {place}"),
    "busy": ("тут уже б'ються інші, го в {place}", "місце зайняте, йдемо в {place}"),
    "aside": ("тут уже б'ються, пройдемо трохи далі, за мною", "зайнято, відійдемо вбік, за мною", "не будемо заважати, трохи далі станемо"),
    "aside_thin": ("мало кого бити, пройдемо трохи далі, за мною", "тут рідко стоять, відійдемо далі"),
    "move": ("тут важкувато, го в {place}", "може змінимо місце? йдемо в {place}", "тут складно, йдемо в {place}"),
}
#: a line that tells there is nothing to fight ("сяду, поки нікого" is a rest, "багато мобів нема сенсу" no such word)
NOBODY = re.compile(r"\b(поруч нікого|пусто|моб(ів|и) (тут )?нема|немає? (мобів|кого бити)|(чекаю|чекаємо) респ\w*)\b")
NOBODY_WORDS = frozenset(("поруч", "нікого", "пусто", "мобів", "чекаю", "чекаємо"))
#: what the bag lacks, in the plural of the chat
LACK_WORDS = {"shots": "соски", "arrows": "стріли", "healing": "банки", "mana": "мана банки", "escape": "сое", "raise": "реси"}
#: the words of these lines, for one typed with a slip of the finger
KNOWN = frozenset(w for lines in WORDS.values() for line in lines for w in re.findall(r"[^\W\d_]{5,}", line.lower()))


@dataclass(frozen=True)
class Move:
    """What a whisper said."""

    kind: str
    role: str = ""
    level: int | None = None
    place: str = ""


class PartyTalk:
    """The words and the ears of one agent for a party."""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self._last: dict[str, str] = {}

    def read(self, text: str) -> Move | None:
        """The meaning of a whisper, ``None`` when it is not about a party."""
        text = unslip(text, KNOWN)
        s = skeleton(text)
        roles, place = roles_in(text), place_in(text)
        level = level_in(text)
        kind = next((k for k, patterns in MEANINGS if any(re.search(p, s) for p in patterns)), None)
        if kind is None and roles and level is not None:
            kind = FACTS
        if kind is None:
            return None
        return Move(kind, next(iter(roles), ""), level, place)

    @staticmethod
    def about_party(text: str) -> bool:
        """Whether a whisper opens a talk on a party (a bare "ні" or "ок" of anybody does not)."""
        return bool(re.search(r"\b(pati|party|lfp|lfm|inv(ait|aite)?|do vas|z vami|vizmesh)\b", skeleton(unslip(text, KNOWN))))

    @staticmethod
    def asks_for_both(text: str) -> tuple[int, str, str, int, str] | None:
        """(level, role, name of the other one, its level, its role) of who asks for a place for two."""
        m = _BOTH.search(unslip(text, KNOWN))
        if m is None:
            return None
        mine, its = roles_in(m[2]), roles_in(m[5])
        return (int(m[1]), mine[0], m[3], int(m[4]), its[0]) if mine and its else None

    @staticmethod
    def joins(text: str) -> str:
        """The leader whose party ours goes over to, ``""``: no such line."""
        m = _JOINS.search(unslip(text, KNOWN))
        return m[1] if m else ""

    @staticmethod
    def is_ready(text: str) -> bool:
        s = skeleton(unslip(text, KNOWN))
        return "?" not in text and bool(re.search(r"\b(hotov\w*|gotov\w*|redi|ready|rdi)\b", s)) \
            and not re.search(r"\bne (hotov|gotov)|\b(budu|skoro|majze)\b", s)

    @staticmethod
    def asks_ready(text: str) -> bool:
        return "?" in text and bool(re.search(r"\b(hotovi|gotovi|redi|ready)\b", skeleton(unslip(text, KNOWN))))

    @staticmethod
    def goes_to(text: str) -> str:
        """The place a party line sends everybody to, ``""``: none."""
        s = skeleton(unslip(text, KNOWN))
        if "?" in text and not re.search(r"\b(idemo|idem|hodimo)\b", s):
            return ""
        if not re.search(r"\b(idemo?|hodimo?|pohnali|rushaemo|zbir|mi (v|na|u)|bizimo?|ho|go|tut i?e misc\w*)\b", s):
            return ""
        return place_in(text)

    @staticmethod
    def goes_for_shots(text: str) -> bool:
        """"соски закінчились, збігаю в місто": one of the party goes for shots."""
        s = skeleton(unslip(text, KNOWN))
        return "?" not in text and bool(re.search(r"\bsosk\w*|\bsosok\b", s) and re.search(r"\bzbihau\b|\bv misto\b", s))

    @staticmethod
    def asks_to_fetch(text: str) -> bool:
        """"я біля гк, сам до вас не дійду, заберете?": one of the party does not pass the monsters alone."""
        return bool(re.search(r"\b(забер(іть|ете|и|еш)|(підійд|прийд)(іть|ете|и|еш) за мною)\b", unslip(text, KNOWN).lower()))

    @staticmethod
    def regroups(text: str) -> bool:
        """"вертайтесь в місто": the leader wants the party back in the town, to set out anew."""
        return "?" not in text and bool(re.search(r"\bвертайтесь\b", unslip(text, KNOWN).lower()))

    @staticmethod
    def is_empty(text: str) -> bool:
        """"поруч нікого": the one who leads the fight finds nothing, or nothing for the party."""
        phrase = phrase_of(text)
        return phrase is not None and phrase.key.startswith("left_") or "?" not in text and NOBODY.search(unslip(text.lower(), NOBODY_WORDS)) is not None

    def say(self, key: str, **words) -> str:
        """A line for the move, not the one said last."""
        if "role" in words:
            words["role"] = ROLE_WORDS.get(words["role"], words["role"])
        if "mate_role" in words:
            words["mate_role"] = ROLE_WORDS.get(words["mate_role"], words["mate_role"])
        lines = [x for x in WORDS[key] if x != self._last.get(key)] or list(WORDS[key])
        line = self.rng.choice(lines)
        self._last[key] = line
        return line.format(**words)

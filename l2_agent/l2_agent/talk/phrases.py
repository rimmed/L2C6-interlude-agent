"""
The words a character has for what its play tells the party. The play says its plain line (:data:`~..rooms.keeper.WORDS`,
...); a :class:`Phrase` holds the other ways to say it, how soon it may come again and whether the party needs to hear it.

Several of these lines are understood by the other agents (:mod:`..mind.waiting`, :mod:`..rooms.keeper`): a word to
withdraw has to stay one, and none of the others may read as «стій» or «веди» (tests/test_talk.py).
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Phrase:
    """One thing the play tells."""

    key: str
    texts: tuple[str, ...]
    #: said again (in any words, by anybody of the party) only after this long
    gap_s: float = 600.0
    #: the others act on it: said however often
    needed: bool = False
    #: not within so many seconds of another line of the character: it has just said something
    quiet_s: float = 10.0


#: the key of "I am away for a moment"
AWAY = "away"

PHRASES = (
    Phrase("retreat", ("виходимо в коридор", "відходимо", "в коридор", "відступаємо", "відходимо в коридор",
                       "всі в коридор", "тікаємо в коридор", "відходимо, забагато", "виходимо", "назад у коридор",
                       "швидко в коридор", "тікаємо"), 0.0, True),
    Phrase("go", ("йдемо далі", "го далі", "тут все, далі", "пішли далі", "в наступну кімнату", "ну що, далі",
                  "тут чисто, далі"), 1500.0),
    Phrase("rest", ("відпочинемо в коридорі", "треба віддихатись", "хвилинку, хп наберу", "трохи посиджу",
                    "дайте хп підняти", "відсиджусь трохи", "сяду на хвилину"), 1200.0),
    Phrase("leave", ("тут заважко, йдемо звідси", "ця нам заважка", "не тягнемо тут, міняємо місце", "важко тут, шукаю легшу"),
           1200.0),
    Phrase("keep", ("ок, тримаємо цю кімнату", "ок, лишаємось", "добре, б'ємо тут", "ок, тут", "ага, стоїмо тут", "домовились, тут"),
           20.0),
    Phrase("clean_rest", ("кімната чиста, сідаю відновитись", "поки чисто, посиджу", "чисто, наберу хп", "сяду, поки нікого",
                          "сиджу, поки респ"), 1200.0),
    Phrase("low_rest", ("треба відпочити, хп мало", "хп мало, сяду", "мене добряче побили, сяду", "сяду, хп нема",
                        "дайте хп підняти"), 300.0),
    Phrase("mana_rest", ("сідаю на ману", "мана все, сяду", "сяду, мп мало", "мп на нулі, сиджу", "я на ману"), 600.0),
    Phrase("raise", ("піднімаю свитком, секунду", "зараз підніму", "лежи, піднімаю", "рес читаю", "секунду, рес"), 30.0),
    Phrase("heal_me", ("хіл!", "хп мало, хіл плз", "хілни мене", "хп!", "мене хіл", "падаю, хіл", "хіл на мене", "хп мало",
                       "мене б'ють, хілни", "підхіль"), 40.0),
    Phrase("told_stop", ("стою, скажи «веди» як можна", "стою, скажеш як далі", "стою поки", "скажеш, коли пул"), 600.0, quiet_s=90.0),
    Phrase("shots_trade", ("секунду, передам соски", "зараз соски кину", "мить, соски передам"), 60.0),
    Phrase("low_hp", ("хп мало, трохи відновлюсь", "хп наберу і далі", "секунду, хп", "хп підніму"), 600.0),
    Phrase("no_healer", ("чекаю хіла в паті", "без хіла не пулю", "хіла в паті нема, чекаю"), 600.0),
    Phrase("dead_healer", ("хіл лежить, треба підняти", "хіла підніміть", "хіл впав"), 120.0),
    Phrase("far_healer", ("хіл далеко, чекаю", "де хіл? чекаю", "хіл десь відстав"), 300.0),
    Phrase("healer_mana", ("чекаю на твою ману", "мана є? чекаю", "набирай ману, чекаю", "сиди на ману, я чекаю"), 300.0),
    Phrase("room_rest", ("кімната чиста, відновлююсь", "поки чисто, посиджу", "чисто, відновлюсь"), 1200.0),
    Phrase("nobody", ("поруч нікого", "мобів нема", "пусто тут", "чекаю респ", "нема кого бити"), 300.0),
    # monsters are there, and why they are left alone (mind.waiting): the others take each like the line before
    Phrase("left_camp", ("там забагато агресивних", "туди не лізу, там їх забагато", "там купа агресивних, не тягнемо"), 300.0),
    Phrase("left_field", ("моби є, але далеко від нашого місця", "решта мобів далеко від нашого місця"), 300.0),
    Phrase("left_far", ("моби є, але далеко", "до найближчих мобів далеко"), 300.0),
    Phrase("left_floor", ("моби є, але на іншій висоті", "моби то вище, то нижче нас"), 300.0),
    Phrase("left_way", ("до тих мобів звідси не дійти", "не бачу, як до тих мобів дійти"), 300.0),
    Phrase("left_strong", ("ті моби нам зависокі", "ті моби зависокі, не беру"), 300.0),
    Phrase("gets_ready", ("секунду, готуюсь", "мить, готуюсь"), 300.0),
    Phrase("waits_for_all", ("чекаю, поки всі дійдуть", "чекаємо відсталих", "стою, хай усі підтягнуться"), 300.0),
    # nobody goes on and nothing shows why: the next one in the party asks who leads, who answers (rooms.keeper)
    Phrase("ask_on", ("йдемо?", "рушаємо?", "ну що, йдемо?", "продовжуємо?", "довго ще стоїмо?", "чого стоїмо?", "починаємо?",
                      "може, рушимо?"), 0.0, True),
    Phrase("wait", ("чекаємо поки", "ще хвилину", "ще трохи постоїмо", "хвилинку ще", "чекаємо ще трохи", "дай ще хвилину",
                    "зачекаємо трохи", "ще не час, чекаємо"), 0.0, True),
    Phrase("begin", ("так, починайте", "давайте, починайте", "ага, починайте", "ок, починайте"), 0.0, True),
    Phrase("no_crystals", ("нема кристалів D, кубіка не буде", "кристали D скінчились, я без кубіка", "без кубіка поки, кристалів D нема"),
           7200.0, quiet_s=0.0),
    Phrase("no_ore", ("нема спіріт орів, кубіка не буде", "спіріт ори скінчились, я без кубіка", "без кубіка поки, спіріт орів нема"),
           7200.0, quiet_s=0.0),
    Phrase(AWAY, ("сек, афк", "сек", "відволікли, зараз", "зараз", "секунду", "мить", "тут я, відходив"), 900.0),
)
#: a question whether we go on; that we wait, by who leads; that another one may begin
ASKS_ON = re.compile(r"\b(йдемо?|ідемо?|підемо|рушаємо|рушимо|продовжуємо|починаємо|стоїмо|чекаємо)\b[^?]*\?")
WAITS = re.compile(r"\b((по|за)?чека\w+|стоїмо|постоїмо|стою|стій\w*|афк|afk|хв|хвилин\w*|сек|секунд\w*|мить|зараз|респ\w*|реген\w*"
                   r"|сіда\w+|посид\w+|відпочи\w+)\b")
BEGIN = re.compile(r"^(так|ага|ок|го|давай(те)?|\+)[\s.!)]*$|\b(починай(те)?|веди|ведіть)\b")
#: a healer that will not come to raise who lies dead: it says so, sends the dead one to the town, goes there or leaves
NO_RAISE = re.compile(r"\bне (повернус[ья]|повертаюс[ья]|вернус[ья]|прийду|підніму|піднімати?му|дійду|буду (піднімати|підіймати|повертатись))\b"
                      r"|\b(в|у) місто\b|\b(бб|я все|виходжу|на сьогодні все)\b")
_BY_TEXT = {re.sub(r"\W+$", "", t.lower()): p for p in reversed(PHRASES) for t in p.texts}


def phrase_of(text: str) -> Phrase | None:
    """What a line tells, if it is one of these."""
    return _BY_TEXT.get(re.sub(r"\W+$", "", text.lower().strip()))


def says_no_raise(text: str) -> bool:
    """Whether a line tells the dead not to wait for its raise (a question does not)."""
    return "?" not in text and NO_RAISE.search(text.lower()) is not None

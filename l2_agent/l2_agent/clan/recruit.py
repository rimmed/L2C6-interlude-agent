"""
The words of a clan's recruiting: its ad in the open chat, a player's request to be taken, the answers, the welcome and
the goodbye in the clan's chat (:class:`Recruiter` writes them from templates), and what such a line of another
player means (:func:`read`). An agent reads the players' lines and the agents' own the same way.

A clan is named in an ad as the game spells it (Latin letters and digits), right after the word "клан".
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass

from ..society.router import skeleton

#: what a line is: a clan recruits / the author looks for a clan / asks to be taken / calls the hearer into its clan
AD, SEEK, ASK, OFFER, YES, NO = "ad", "seek", "ask", "offer", "yes", "no"

_CLAN = r"klan\w*|clan\w*"
_ADS = (rf"\b({_CLAN})\b.*\b(nabira\w*|nabir|bere\w*|priima\w*|zaprosu\w*|recruit\w*)\b",
        rf"\b(nabir|nabira\w*|recruit\w*)\b.*\b({_CLAN})\b",
        rf"\b({_CLAN})\b.*\bshuka\w* (\w+ )?(ludei|aktivn\w*|gravc\w*|novih|adekvatn\w*)\b")
_SEEKS = (rf"\b(shuka\w*|ishu|hocu|pidu|pisov bi|pisla b)\b (\w+ )?(v |u |do )?({_CLAN})\b",
          rf"\bvi[zs]m\w* (mene )?(v |u |do )?({_CLAN})\b", r"\b(lf|looking for) ?clan\b")
_ASKS = (*_SEEKS, rf"\b(mozna|vizmete|vizmes|priimete|berete|beres)\b.*\b({_CLAN})\b",
         rf"\b({_CLAN})\b.*\b(mozna|vizmete|priimete|berete)\b")
_OFFERS = (rf"\b(hoc\w*|pides\w*|idi|davai|pisli|zaprosu\w*)\b.*\b(do nas|(v |u |do )({_CLAN}))\b",
           rf"\b(do nas|nam) (v |u |do )({_CLAN})\b")
_YES = r"^(?:o |nu |oi |ta |a )?(\+|tak\b|da\b|ok\w*\b|aha\b|uhu\b|davai\w*\b|hocu\b|zvisno\b|mozna\b|bere\w*\b|pogn\w*\b|zgod\w*\b|idu\b)"
_NO = r"^(ni\b|ne\b|-|nea\b)|\b(nema misc|ne beremo|vibac\w*|zarano|u nas vid|misc nema|klan povni\w*|ne treba|ne zaraz|ale ni|bez klanu|ne hocu|poki sam|poki ni|v inshomu|vze v klani)\b"
#: "20+", "від 20", "з 20 рівня"
_FROM = r"\b(\d{1,2})\s*\+|\b(?:vid|z|from)\s+(\d{1,2})\b"
_LEVEL = r"\b(\d{1,2})\b"
_NAME = re.compile(r"(?:клан\w*|[ck]lan\w*)[\s:\"«']+([A-Za-z0-9]{2,16})\b", re.I)


#: the leader's call for a need of the clan: "бракує 650к", "не вистачає 1.2кк", and the clan level it is for
_NEED = r"\b(zbira\w*|braku\w*|ne vistaca\w*|skida\w*|treba|potrib\w*|shukaemo)\b"
_AMOUNT = re.compile(r"(\d+(?:[.,]\d+)?)\s*(кк|kk|к|k)(?![\w])", re.I)
_FOR_LEVEL = re.compile(r"\b(\d)\s*(?:рівень|рівня|рівн\w*|лвл|lvl|level)", re.I)
#: things a clan's level takes that can be handed over: the name in a line -> item id
NEED_ITEMS = {"blood mark": 1419}


def amount_words(adena: int) -> str:
    """An amount as players write it: 650к, 1.2кк."""
    if adena >= 1000000:
        return f"{adena / 1000000:.1f}".rstrip("0").rstrip(".") + "кк"
    return f"{max(round(adena / 1000), 1)}к"


def read_need(text: str) -> dict | None:
    """The leader's call in the clan's chat: ``{kind, amount, level, item}`` (:class:`~.growth.ClanNeed`), or ``None``."""
    low = skeleton(text)
    if not re.search(_NEED, low):
        return None
    level = _FOR_LEVEL.search(text)
    for name, item in NEED_ITEMS.items():
        if name in text.lower():
            return {"kind": "item", "amount": 1, "level": int(level.group(1)) if level else 0, "item": item}
    amount = _AMOUNT.search(text)
    if amount is None or not level:
        return None
    number = float(amount.group(1).replace(",", "."))
    adena = int(number * (1000000 if len(amount.group(2)) == 2 else 1000))
    return {"kind": "adena", "amount": adena, "level": int(level.group(1)), "item": 0}


def put_words(adena: int, item: int = 0) -> str:
    """What a member put into the clan's warehouse, in words."""
    return next((name.title() for name, i in NEED_ITEMS.items() if i == item), "") or amount_words(adena)


def read_put(text: str) -> bool:
    """Whether a member says in the clan's chat that it put adena or a thing into the clan's warehouse."""
    low = skeleton(text)
    if not re.search(r"\bsklad\w*", low) or re.search(_NEED, low) or "?" in text:
        return False
    return bool(_AMOUNT.search(text)) or any(name in text.lower() for name in NEED_ITEMS)


#: the clan's quest for its fourth level (501), as its leader and members speak of it in the clan's chat
SHAMANS = {"Vanor Silenos Shaman": 20685, "Harit Lizardman Shaman": 20644, "Oel Mahum Witch Doctor": 20576}
#: ... and the hunts of the one for its fifth (503): a name in the line -> the part
HUNTS = {"blitz wyrm": "wyrms", "яйця": "eggs", "lesser giant": "giants", "grave ": "graves"}
#: ... the hunts it goes to as a party: a word of the call -> a monster of the hunt
MUSTERS = {"велетн": 20654, "цвинтар": 20668}
_SECOND = re.compile(r"друге паті збирає ([A-Za-z0-9]{2,16}): ([A-Za-z0-9, ]+)", re.I)
_STATUE = r"\bstatu\w*"
_GOING = r"\b(idu|bizu|vze idu|zaraz budu)\b"
_SENT = re.compile(r"([A-Za-z0-9]{2,16}) (?:з|на|from) (" + "|".join(SHAMANS) + ")", re.I)


def read_hand(text: str) -> bool:
    """Whether a member asks its leader where to hand it adena for the clan (a whisper)."""
    low = skeleton(text)
    return bool("?" in text and re.search(r"\b(ti de|de tebe|de ti|ti v)\b", low) and re.search(r"\baden\w*", low))


#: whose eggs the quest for the fifth level wants, as the leader names them
EGGS_OF = {"Thunder Wyrm": 20243, "Drake": 20137}


def read_second(text: str) -> tuple[str, list[str]] | None:
    """The leader names a second party at the muster: who gathers it, and whom."""
    m = _SECOND.search(text)
    return (m[1], [name for name in re.split(r"[, ]+", m[2]) if name]) if m else None


def read_quest(text: str) -> dict | None:
    """
    A line of the clan's quest: ``{"part": "symbol"}`` (the leader calls three members to the statue),
    ``{"part": "herb", "who": {name: shaman id}}`` (it sends them for the herbs), ``{"part": "anew"}`` (the poison
    killed it, all begin again), ``{"part": "going"}`` (a member answers that it comes), ``{"part": "have" | "stuck",
    "monster": shaman id}`` (it has the shaman's herb, or cannot get at it; 0: at the statue), ``{"part": "no symbol"}`` (it was named for a herb, but the statue never had
    a symbol of it), ``{"part": "here", "x": x, "y": y}`` (the leader tells its company where it hunts; ``"monster"``: only that one is needed any more), ``{"part": "wyrms" | "eggs" | "giants" | "graves"}`` (the leader calls for company to a hunt
    of the quest for the fifth level), ``{"part": "muster", "monster": id}`` (it calls the clan together, to go to that
    monster as a party), ``{"part": "later"}`` (the muster is over), ``{"part": "boxes", "first": name}`` (all three herbs are
    found: to Athrea, the one named speaks with her), or ``None``.
    """
    if boxes := re.search(r"три трави є.*?([A-Za-z0-9]{2,16}).*атре", text, re.I):
        return {"part": "boxes", "first": boxes[1]}
    if re.search(r"збір (скасовую|закінчено)", text.lower()):
        return {"part": "later"}
    if re.search(r"\bзбір\b.*гейткіпер", text.lower()):
        monster = next((i for word, i in MUSTERS.items() if word in text.lower()), 0)
        return {"part": "muster", "monster": monster} if monster else None
    sent = {name.lower(): next(i for shaman, i in SHAMANS.items() if shaman.lower() == which.lower())
            for name, which in _SENT.findall(text)}
    if sent:
        return {"part": "herb", "who": sent}
    if here := re.search(r"\bя (?:на|тут|біля) (-?\d{4,6}),? (-?\d{4,6})\b", text.lower()):
        out = {"part": "here", "x": int(here.group(1)), "y": int(here.group(2))}
        monster = next((i for name, i in EGGS_OF.items() if name.lower() in text.lower()), 0)
        return {**out, "monster": monster} if monster else out
    if re.search(r"символ\w* не (давав|давала|було)|не давав\w* символ", text.lower()):
        return {"part": "no symbol"}
    cannot = re.search(r"не виходить|не можу|не вийде", text.lower())
    shaman = next((i for name, i in SHAMANS.items() if name.lower() in text.lower()), 0)
    if cannot and (shaman or "статуї" in text.lower()):
        return {"part": "stuck", "monster": shaman}
    if shaman and "?" not in text and re.search(r"\b(є|маю|вибив|вибила)\b", text.lower()):
        return {"part": "have", "monster": shaman}
    if re.search(r"отрут.*(спочатку|заново)", text.lower()):
        return {"part": "anew"}
    low = skeleton(text)
    if not re.search(_STATUE, low):
        if re.search(r"\bkvest\w*|\b5\b", low) and re.search(r"\b55\b", low):
            return next(({"part": part} for name, part in HUNTS.items() if name in text.lower()), None)
        return None
    if re.search(_GOING, low):
        return {"part": "going"}
    return {"part": "symbol"} if re.search(r"\b(40|49)\b", low) else None


@dataclass(frozen=True)
class ClanLine:
    """What one chat line said about a clan."""

    kind: str
    #: the clan named, as the game spells it ("" when none)
    clan: str = ""
    #: an ad: the lowest level taken (0: any); a request or a yes: the author's level (0: not said)
    level: int = 0
    academy: bool = False


def _any(patterns, text: str) -> bool:
    return any(re.search(p, text) for p in patterns)


def read_level(text: str) -> int:
    """The level a player names in its answer (0: none)."""
    level = re.search(_LEVEL, skeleton(text))
    return int(level.group(1)) if level and 1 <= int(level.group(1)) <= 80 else 0


def read(text: str, whisper: bool = False, answer: bool = False) -> ClanLine | None:
    """
    A line about clans, ``None`` for any other. ``whisper``: said to the reader alone (a request, a call);
    ``answer``: the reader waits for a yes or no from the author.
    """
    low = skeleton(text)
    name = _NAME.search(text)
    clan = name.group(1) if name and name.group(1).lower() not in ("lvl", "level") else ""
    if answer:
        if re.search(_NO, low):
            return ClanLine(NO, clan)
        if re.search(_YES, low):
            return ClanLine(YES, clan, read_level(text))
    if not re.search(rf"\b({_CLAN})\b", low):
        return None
    if _any(_ADS, low) and not _any(_SEEKS, low):
        if whisper:
            return ClanLine(OFFER, clan)
        frm = re.search(_FROM, low)
        level = int(next(g for g in frm.groups() if g)) if frm else 0
        return ClanLine(AD, clan, level, bool(re.search(r"\bakadem\w*|\bacadem\w*", low))) if clan else None
    if whisper and _any(_OFFERS, low):
        return ClanLine(OFFER, clan)
    if _any(_ASKS if whisper else _SEEKS, low):
        level = re.search(_LEVEL, low)
        return ClanLine(ASK if whisper else SEEK, clan, int(level.group(1)) if level else 0)
    return None


class Recruiter:
    """The lines of one player about clans."""

    ADS = ("Клан {clan} набирає людей {level}+, пишіть в пм", "Набір у клан {clan}, {level}+, пм",
           "Клан {clan} шукає активних гравців {level}+. пишіть", "клан {clan} набирає {level}+, качаємось разом, пм",
           "Клан {clan} бере людей від {level} рівня, пишіть в пм")
    ADS_ACADEMY = ("Клан {clan} набирає людей {level}+, академія для менших, пм",
                   "Набір у клан {clan}: {level}+ в основу, до 40 в академію, пм")
    SEEKS = ("шукаю клан, {level} {role}", "{level} {role} шукає клан", "візьміть в клан, {level} {role}",
             "шукаю активний клан. {level} {role}")
    ASKS = ("привіт, візьмете в клан? {level} {role}", "привіт! можна до вас у клан? я {level} {role}",
            "візьміть в клан, {level} {role}", "привіт, ще берете в клан? {level} {role}")
    OFFERS = ("привіт, не хочеш до нас у клан {clan}?", "слухай, йди до нас у клан {clan}, качаємось разом",
              "привіт! у нас клан {clan}, якраз набираємо. хочеш до нас?")
    TAKES = ("так, беремо! побачимось у місті, кину інвайт", "беремо. як будеш поруч, кину запрошення",
             "+ беремо, підходь до мене як зможеш, запрошу", "так, давай. зустрінемось і прийму")
    TAKES_AT = ("так, беремо! я в {town} на ринку, підходь", "беремо, я зараз в {town} біля ринку, чекаю",
                "+ підходь у {town} на ринок, кину інвайт")
    TAKES_ACADEMY = ("так, але спершу в академію: в основу беремо від {level}. побачимось, кину інвайт",
                     "беремо в академію, в основу від {level}. зустрінемось і прийму")
    NO_LEVEL = ("вибач, беремо від {level} рівня", "поки зарано, підростай до {level} і пиши",
                "у нас від {level}, пиши як докачаєшся")
    NO_ROOM = ("вибач, зараз місць нема", "зараз клан повний, напиши пізніше", "місць нема поки що, сорі")
    NO_THANKS = ("дякую, але я поки сам", "дякую, не зараз", "дякую за запрошення, але ні",
                 "я поки без клану побігаю, дякую")
    GLAD = ("о, давай! я {level} {role}", "так, хочу. {level} {role}", "давай, чому ні, я {level} {role}", "+ кидай, {level} {role}")
    WHAT_LEVEL = ("а який в тебе рівень?", "супер, який рівень?", "добре! який ти рівень?")
    ALLIES = ("привіт! {clan} збирає альянс {ally}, кидаю запрошення", "привіт, приєднуйтесь до альянсу {ally}, зараз запрошу",
              "привіт! хочемо вас в альянс {ally}, дивись запрошення")
    COMING = ("йду", "ок, зараз буду", "біжу", "добре, підходжу")
    LATER = ("ок, побачимось", "добре, чекаю", "ок, я в {town}", "домовились")
    HELLO = ("всім привіт!", "привіт, клан", "вітаю всіх, дякую що взяли", "привіт усім :)")
    WELCOME = ("вітаємо, {name}!", "{name}, привіт!", "о, поповнення. привіт, {name}", "ласкаво просимо, {name}")
    ONLINE = ("привіт усім", "всім привіт", "привіт, клан", "доброго вечора")
    BACK = ("привіт, {name}", "о, {name}, привіт", "{name}, вітаю")
    BYE_QUIET = ("народ, тут зовсім тихо, піду пошукаю активніший клан. дякую за все",
                 "вибачте, піду далі, тут нікого не буває. удачі всім", "дякую за все, але я піду. бувайте")
    BYE_ANGRY = ("все, з мене досить. бувайте", "я пішов, так не граються", "бувайте, мені тут не подобається")
    THANKS = ("дякую, {name}!", "{name}, дякую за внесок у клан", "о, {name} поповнив склад. дякую!")
    NEEDS_ADENA = ("збираємо на {level} рівень клану, бракує {amount}. хто може, киньте на склад клану",
                   "народ, до {level} рівня клану не вистачає {amount} адени, скидаємось на склад клану",
                   "на {level} лвл клану треба ще {amount}, кидайте на склад клану хто скільки може")
    #: a clan of level 0 has no warehouse: the adena goes to the leader's hands
    NEEDS_ADENA_HAND = ("збираємо на {level} рівень клану, бракує {amount}. хто може, киньте мені в трейд як побачимось",
                        "народ, до {level} рівня клану не вистачає {amount} адени. скидаємось, давайте мені трейдом",
                        "на {level} лвл клану треба ще {amount}, складу в нас поки нема, кидайте мені в трейд")
    #: a member that wants to hand its adena over and does not see the leader, and the leader's answers to it: a word that
    #: it goes to town, the word that it stands there, and the one of a leader that is in a party
    HAND_WHERE = ("ти де? хочу закинути адени на клан, можу трейдом", "де тебе знайти? закину адени на клан",
                  "ти в місті? є трохи адени на клан, кину в трейд")
    HAND_GOING = ("дякую! йду в місто, напишу як буду", "о, супер. зараз дійду до міста і напишу", "дяка! іду в місто, скажу де я")
    HAND_HERE = ("я в {town} на ринку, кидай трейд", "стою в {town} біля ринку, підходь", "я на ринку, {town}. чекаю кілька хвилин")
    HAND_LATER = ("дякую! зараз у паті, трохи пізніше", "супер, але я ще в паті. напиши за пів години")
    NEEDS_ITEM = ("на {level} рівень клану потрібен {item}. у кого є або хто виб'є, покладіть на склад клану",
                  "шукаємо {item} на {level} лвл клану, падає з Blood Queen в Долині Драконів. кладіть на склад клану",
                  "народ, для {level} рівня клану треба {item}. якщо в когось є, киньте на склад")
    WILL_GIVE = ("ок, закину", "зараз скину трохи", "+ скинусь", "добре, кину що можу", "закину як буду в місті")
    WILL_HUNT = ("гляну, може виб'ю", "спробую вибити", "ок, пошукаю", "як буде, покладу на склад")
    PUT = ("{what} на складі клану", "+ {what} на склад клану", "{what} вже на складі, забирай")
    Q_SYMBOLS = ("роблю квест на 4 рівень клану. треба троє 49+ до статуї біля Kalis (на північ від Орена), "
                 "символ потім мені в трейд",
                 "народ, квест на альянс: потрібні троє 49+ до статуї жертвоприношення. я стою поруч, біля Kalis",
                 "хто 49+ і вільний? треба троє до статуї біля Kalis для квесту на 4 лвл клану, символи мені")
    Q_GOING = ("+ йду до статуї", "йду до статуї, буду за кілька хвилин", "+ біжу до статуї")
    Q_HERBS = ("отруту випив, часу година. несіть трави, далі всі до Атреї на скрині, кров мені",
               "я під отрутою. треба три трави, потім Атрея і скрині, кров несіть мені")
    #: a line for each member: a long one the game cuts in two, in the middle of a name
    Q_HERB = ("{name} з {shaman}", "{name} з {shaman}, одна трава")
    #: a member: it has the herb, it cannot get at the shaman or to the statue; the leader: none of the three can
    Q_HAVE = ("є трава з {shaman}", "маю траву з {shaman}, чекаю на інших")
    Q_STUCK = ("з {shaman} не виходить, дай комусь іншому", "не можу взяти траву з {shaman}, хай хтось інший")
    Q_STUCK_STATUE = ("не можу дістатись до статуї, шукай когось замість мене", "до статуї ніяк не виходить, без мене")
    Q_NO_SYMBOL = ("я символу не давав, мені трава не випаде. пошли іншого", "не я: не давав символ статуї, хай іде хто давав")
    #: all three herbs are found: the finder of the first starts Athrea's game, whoever gave a symbol breaks the boxes
    Q_BOXES = ("усі три трави є! {name}, починай у Атреї, решта теж туди, б'ємо скрині", "три трави є. {name}, говори з Атреєю, всі до неї на скрині")
    #: a member died too often on a part of the quest for the fifth level
    Q_FELL = ("я вже {deaths} рази ліг, сам туди більше не йду. підемо разом, тоді кличте", "ліг {deaths} рази, далі сам не полізу. зберемо паті, буду")
    Q_NO_HERB = ("з травами цього разу не склалось. наберемо сильніших і ще раз", "без усіх трав антидоту не буде, спробуємо пізніше")
    Q_ANEW = ("отрута мене добила, починаємо квест на альянс спочатку", "не вижив під отрутою. квест на альянс заново")
    Q_OK = ("ок, пішов", "+ зрозумів", "ок, зроблю")
    Q_HUNT = {
        "wyrms": ("квест на 5 рівень клану: іду до Lutz і Fritz в Долину Драконів, там по два Blitz Wyrm. хто 55+, ходімо",
                  "треба поміч з Blitz Wyrm біля Lutz у Долині Драконів (квест на 5 лвл клану), хто 55+?"),
        "eggs": ("збираю яйця дрейків у Долині Драконів на 5 рівень клану, хто 55+ ходімо зі мною",
                 "Долина Драконів, яйця для квесту на 5 лвл клану. хто 55+, підходьте"),
        "giants": ("іду на Lesser Giant у Печеру Гігантів, квест на 5 рівень клану. хто 55+ зі мною?",
                   "Печера Гігантів, Lesser Giant для квесту клану, потрібна поміч 55+"),
        "graves": ("іду на Grave Guard на цвинтар Адена, квест на 5 рівень клану. хто 55+ зі мною?",
                   "цвинтар біля Адена: ключі з Grave Keymaster для квесту клану, хто 55+ ходімо")}
    Q_MUSTER = {
        "giants": ("збір в Адені біля гейткіпера, йдемо паті на велетнів у Печеру Гігантів. хто 55+? треба танк і хіл",
                   "народ, збір біля гейткіпера в Адені: квест на 5 лвл клану, паті на велетнів. 55+, без танка і хіла не підемо"),
        "graves": ("збір в Адені біля гейткіпера, йдемо паті на цвинтар за ключами. хто 55+? треба танк і хіл",
                   "народ, збір біля гейткіпера в Адені: квест на 5 лвл клану, паті на цвинтар. 55+, без танка і хіла не підемо")}
    Q_MUSTER_COMING = ("+ йду на збір, {role} {level}", "іду в Аден, {role} {level}", "+ зараз буду в Адені, {role} {level}")
    Q_SECOND = ("друге паті збирає {name}: {names}",)
    Q_LATER = ("збір скасовую, не вистачає людей. спробуємо пізніше", "збір скасовую, без танка і хіла там робити нічого. ще покличу")
    Q_ENOUGH = ("збір закінчено, тут усе зробили. дякую всім!", "все, збір закінчено, дякую! далі покличу")
    #: where the leader hunts, as the client's /loc shows it
    Q_HERE = ("я на {x} {y}, підходьте", "хто йде до мене: я біля {x} {y}", "я тут {x} {y}, тут і б'ю")
    Q_HERE_ONLY = ("я на {x} {y}, лишились тільки {monster}", "я тут {x} {y}, б'ємо тільки {monster}, решта вже є")
    Q_COMING = ("+ йду до тебе", "йду допомогти, зараз буду", "+ біжу допоможу")
    Q_DONE = ("квест зроблено, дякую всім! беру 4 рівень", "є Proof of Alliance. дякую, без вас ніяк")
    LEVEL_UP = ("клан тепер {level} рівня, вітаю всіх!", "є {level} рівень клану! дякую всім, хто скидався",
                "апнули клан до {level}, молодці")

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()

    def line(self, kind: str, **words) -> str:
        """A line of the kind (an attribute name in small letters: ``ads``, ``takes_at``, ``welcome``, ...)."""
        return self.rng.choice(getattr(self, kind.upper())).format(**words)

    def ad(self, clan: str, min_level: int, academy: bool = False) -> str:
        return self.line("ads_academy" if academy else "ads", clan=clan, level=max(min_level, 1))

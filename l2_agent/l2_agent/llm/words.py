"""
The words of the game as Ukrainian players say them, for the language model's lines: the :data:`GLOSSARY` its prompts show,
and what :class:`~l2_agent.society.chat_filter.ChatFilter` makes of a wrong word (:func:`mend`, :func:`odd_word`).

2026-12-28, six hours with qwen3.5:9b: of 5611 answers 301 were turned away for Latin letters and 64 for Russian words. Of the
2949 lines said a tenth had words no player knows ("рушні" for shots, "хіпни" for a heal, "еліксири", "лікар"), and 825 were
about MP or shots, most of them the examples of the prompt word for word.
"""

from __future__ import annotations

import re

#: a word and what it means; in the prompts, one line each
GLOSSARY = (("соски", "soulshots and spiritshots"), ("банки", "healing potions"), ("мп, мана", "mana"), ("хп", "health"),
            ("хіл", "the healer, or a heal"), ("хільни", "heal me"), ("баф, бафни", "a buff, buff me"), ("танк", "the tank"),
            ("дд", "a damage dealer"), ("пул, тягни", "to pull a monster"), ("моб, моби", "monsters"),
            ("агро", "a monster that attacks by itself"), ("рес, ресни", "to raise the dead"), ("респ", "monsters come back"),
            ("паті", "the party"), ("кач, качатись", "to hunt for levels"), ("фарм", "to hunt for loot"),
            ("дроп", "what a monster drops"), ("спот", "a place to hunt"), ("гк", "the gatekeeper"), ("лвл", "a level"),
            ("шмот", "gear"), ("точити", "to enchant"), ("го", "let's go"), ("афк", "away from the keyboard"),
            ("сек", "wait a moment"), ("дякс", "thanks"), ("гг", "well played"))


def glossary() -> str:
    return "; ".join(f"{word} = {meaning}" for word, meaning in GLOSSARY)


#: the game's words the model writes in Latin letters, as players here write them. Not the words of the ads (LFP, WTS): they
#: are read by them
CYRILLIC = {"mp": "мп", "hp": "хп", "cp": "цп", "ss": "соски", "shots": "соски", "soulshots": "соски", "buff": "баф",
            "buffs": "бафи", "heal": "хіл", "healer": "хіл", "tank": "танк", "dd": "дд", "dps": "дд", "lvl": "лвл", "pt": "паті",
            "party": "паті", "gg": "гг", "ok": "ок", "lol": "лол", "xd": "хд", "afk": "афк", "drop": "дроп", "spoil": "спойл",
            "mob": "моб", "mobs": "моби", "pm": "пм", "gk": "гк", "pvp": "пвп", "pk": "пк", "quest": "квест", "go": "го", "bb": "бб",
            "res": "рес", "aggro": "агро", "adena": "адена", "exp": "експа", "xp": "експа"}
#: a wrong word -> the right one, where there is but one
RIGHT = {"сосків": "сосок", "рушні": "соски", "щоти": "шоти", "хіпни": "хільни", "хіпніть": "хільніть", "хіпну": "хільну", "хілни": "хільни",
         "пати": "паті", "парти": "паті", "кончились": "закінчились", "кончилися": "закінчились", "кончаються": "закінчуються",
         "еликсирів": "банок", "еліксирів": "банок", "еліксири": "банки", "еліксирами": "банками", "фляшок": "банок",
         "флаконів": "банок", "фармить": "фармити", "купить": "купити", "дальше": "далі", "отворяй": "відкривай",
         "помрела": "померла", "пажалуста": "будь ласка", "пж": "плз", "щас": "зараз", "ладно": "добре", "нєт": "ні",
         "канєшно": "звісно", "харашо": "добре", "спасіба": "дякую", "чьо": "що"}
#: what no player says, by what it should be
ODD = ((re.compile(r"\b(хіпн?\w*|хілерськ\w*|лікар\w*|вилікую\w*|лікуват\w*|лікує\w*)\b"), "хіл, хільни"),
       (re.compile(r"\b(рушн\w+|пільк\w*|пільс\w*|постріл\w*)\b"), "соски"),
       (re.compile(r"\b(еліксир\w*|фля[шж]\w*|флакон\w*|флоск\w*|потел\w*|пігул\w*)\b"), "банки"),
       (re.compile(r"\b(ребафне[мт]ось|бафне[мт]ось)\b"), "бафаємось"),
       (re.compile(r"\b(поспершит\w*|скрайт\w*|піт'он\w*|пропав\s+мідів)\b"), "plain words"))
SWEARS = re.compile(r"\b(бля\w*|пизд\w*|ху[йєїя]\w*|єба\w*|їба\w*|нах[уі][йі]\w*)\b")
#: a line about MP, HP potions or shots: the party sees the bars, a player says it seldom
SUPPLIES = re.compile(r"\b(мп|мана|мани|ману|маною|банк\w+|сос(о)?к\w*|шот\w*|ліки|ліків|ліками)\b")
_WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")


def mend(text: str) -> str:
    """The line with the game's words in Cyrillic and the wrong words put right; names (a capital first letter) stay."""
    def right(m: re.Match) -> str:
        word, low = m[0], m[0].lower()
        if word.isascii():
            return CYRILLIC.get(low, word) if word == low or word.isupper() or low in ("xd", "ok", "gg") else word
        good = RIGHT.get(low)
        return word if good is None else good.capitalize() if word[0].isupper() else good

    return _WORD.sub(right, text)


def odd_word(text: str) -> str:
    """The problem with a word that no player says, "" without one."""
    low = text.lower()
    if SWEARS.search(low):
        return "a swear word; say it without"
    for pattern, instead in ODD:
        found = pattern.search(low)
        if found:
            return f"no player says «{found[0]}»; the word is: {instead}"
    return ""


def on_supplies(text: str) -> bool:
    return SUPPLIES.search(text.lower()) is not None

"""
Trade talk by rules: what a WTS / WTB line offers (:func:`parse_offer`) and the haggling of one deal
(:class:`Haggle`): a start price, concessions as the persona makes them, a limit it does not go past.

Lines come as players write them: "WTB SS D 2к", "продам нитки по 100", "Coal x20 3.5k", "скинеш до 90?", "ок, беру".
Items are found by the players' words (in Cyrillic or Latin letters, :func:`~.router.skeleton`) and by the names of
the goods the agent has. A number is a price per piece, a price for all or a count, by what fits the item's value.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from typing import Callable

from ..soulcrystal import names as crystal_names
from .router import skeleton

SOULSHOTS = {"": 1835, "d": 1463, "c": 1464, "b": 1465, "a": 1466, "s": 1467}
SPIRITSHOTS = {"": 2509, "d": 2510, "c": 2511, "b": 2512, "a": 2513, "s": 2514}
BLESSED = {"": 3947, "d": 3948, "c": 3949, "b": 3950, "a": 3951, "s": 3952}
CRYSTALS = {"d": 1458, "c": 1459, "b": 1460, "a": 1461, "s": 1462}
#: the grade of crystals as it is typed, before their word or after it; the Cyrillic "с" is C, as with the gear. "а", "в"
#: and "с" are words too ("кристали в Діоні"): a grade only where the line goes on with a number or ends
CRYSTAL = r"(?:крист\w*|кріст\w*|кріс|крис|cr[yi]st?\w*|kr[yi]st?\w*)"
CRYSTAL_GRADE = re.compile(rf"\b{CRYSTAL}[: -]*(?:([dcbasдб])(?!\w)|([авс])(?=\s*(?:$|[-\d,.!?;*]|[xх]\d|по\b|за\b|пм\b|грейд|grade|шт)))"
                           rf"|\b([dcbasдсбва])[- ]?(?:(?:grade|грейд\w*)[- ]?)?{CRYSTAL}")
CYRILLIC = str.maketrans("дсбва", "dcbba")
#: the players' words for items, on the skeleton; the more special first ("кісткове борошно" before "кістки")
WORDS: list[tuple[str, int]] = [
    (r"kistkov\w* boro\w*|coarse bone( powder)?|cbp", 1881),
    (r"metal\w* (nit|thread)\w*", 5549),
    (r"lak cistoti|varnish of purity|vop", 1887),
    (r"derevn\w* vuhil\w*|charcoal", 1871),
    (r"mifril\w* rud\w*|mi?thril ore|mifril|mithril", 1876),
    (r"orih\w* rud\w*|ori\w* ore", 1874),
    (r"kamin\w* cist\w*|stone of puriti|sop", 1875),
    (r"kistk\w*|kistok|animal bone|bone\w*", 1872),
    (r"shkur\w*|animal skin|skin\w*", 1867),
    (r"nitk\w*|nitok|thread\w*", 1868),
    (r"vuhil\w*|vuhla|coal", 1870),
    (r"zaliz\w* rud\w*|rud\w*|iron ore|ore", 1869),
    (r"stebl\w*|stem\w*", 1864),
    (r"lak\w*|varnish", 1865),
    (r"zamsh\w*|suede", 1866),
    (r"sribl\w*|silver( nuget)?", 1873),
    (r"stal\w*|steel", 1880),
    (r"shkir\w*|leather", 1882),
    (r"motuz\w*|cord\w*", 1884),
    (r"konopl\w*|(braided )?hemp", 1878),
    (r"adamant\w*", 1877),
    (r"asofe|asof", 4043),
    (r"thons|tons", 4044),
    (r"enria|enra|enri\w*", 4042),
    (r"(mold )?glue|klei", 4039),
    (r"(mold )?lubricant|mastil\w*", 4040),
    (r"(mold )?hardener|zatverd\w*", 4041),
    (r"(hems\w*|gem\w*):? d\b", 2130),
    (r"\b(hast\w*|haste)\b", 734),
    (r"\bmana\b|mana pot\w*|man\w* bank\w*", 728),
    (r"\b(soe|soi|scroll of escape|skrol\w*)\b", 736),
]
#: words that make another thing of the resource or the piece they stand beside: "Bone Helmet" is no bone, "Hard Leather
#: Shirt" no "Leather Shirt", "Recipe: Steel" no steel. Taken from the item table: what stands there in the names of
#: other items (without those a player may say of the goods themselves), and how players shorten them
OTHER_THING = """armor armour gloves gaiters boots shirt helmet helm shoes stockings tunic breastplate shield plate mail
 ring necklace earring belt cloak cap circlet gauntlets gaunts pants sandals coat robe hood leggings
 axe club staff blade dagger sword bow spear mace hammer knife dirk halberd katana arrow
 recipe spellbook fragment pattern design piece pouch purse head potion hard reinforced plated crafted banded scale
 sealed cursed puma lion manticore drake dragon draconic elven black mithril adamantite crystal""".split()
SHOTS = r"\b(bsps|bs|bss|sps|spiri(?:tsh|ch)ot\w*|blesed spiri(?:tsh|ch)ot\w*|soulshot\w*|s|soski|sosk\w*|shot\w*)\b:? ?(d|c|b|a|s|nh|ng|no hrade)?\b"
#: the trade side of a line
SELL_WORDS = r"\b(wts|selling|sell)\b|продам|продаю|продаєм|prodam|prodau"
BUY_WORDS = r"\b(wtb|buying|buy)\b|куплю|купляю|скуп|kuplu|kupl"
#: answers in the haggling, on the skeleton
YES = r"^(ok\w*|oki|okei|\+|go|davai|beru|vizmu|domovilis|zoden\w*|zodna|tak|aho|aha|deal|dil|ladno|norm)\b"
NO = r"^(ni|ne|no|nope|nea)\b|\bdoroho\b"
#: the player is done with it
END = r"\b(zabud\w*|ne treba|ne hocu|pas|vidbi\w*|otmena|cancel|nevazno)\b"
#: the other has no time for it, or takes leave. 2027-01-01 "пиши за 10 хв" was read as a price and "давай, бувай" as a yes: three of
#: five buyers believed they had a deal
BUSY = r"\bz inshim\b|\bpi[sz]hi (za|cerez) \d+ (hv|min)|\bpiznishe\b"
GOODBYE = r"\b(buvai\w*|do zustrici|meni cas|pohovorimo|spishemos\w*)\b"
CHEAPER = r"\b(skin\w*|desev\w*|znizk\w*|mens\w*|torh\w*|ustup\w*)\b"
ASK_PRICE = r"\b(pocim|po cim|skilki|cina|cinu|price|prais|hm)\b"
#: a number of the line: digits, a decimal part, k / kk (к / кк, m)
NUMBER = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*(kk|кк|k|к|m|м)?(?![a-zа-яіїєґ])")
COUNT_BEFORE = re.compile(r"[xх×*]\s*(\d+)")
COUNT_AFTER = re.compile(r"(\d+)\s*(шт|pcs|pc|штук|штуки|шт\.)")
EACH = re.compile(r"(?:по|@|each|за шт|/шт|за 1(?!\d)|за штуку)\s*(\d+(?:[.,]\d+)?)\s*(kk|кк|k|к|m|м)?")
#: no count and no price: "за 10 хв"
MINUTES = re.compile(r"\d+\s*(?:хв\w*|мин\w*|год\w*|min\w*|сек\w*)")
#: the same with the number first: "273 за шт"
EACH_BEFORE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(kk|кк|k|к|m|м)?\s*(?:за шт|/шт|за 1\b|each)")
#: the other's price said back and refused: "150? ні, 273"
ECHO = re.compile(r"^\s*\d+(?:[.,]\d+)?\s*(?:kk|кк|k|к|m|м)?\s*\?+\s*(?=(?:ні|нє|не|no)\b.*\d)")
#: a price is a price per piece when it lies this near the value (share), else a count or a price for all
PRICE_SPAN = (0.15, 6.0)


@dataclass
class Offer:
    """What one line of the chat offers or asks: the side, the item, how many, the price per piece."""

    side: str | None = None  # "wts" (the speaker sells), "wtb" (the speaker buys)
    item_id: int | None = None
    count: int | None = None
    price: int | None = None


def amount(digits: str, suffix: str | None) -> int:
    value = float(digits.replace(",", "."))
    suffix = (suffix or "").lower()
    if suffix in ("k", "к"):
        value *= 1000
    elif suffix in ("kk", "кк", "m", "м"):
        value *= 1_000_000
    return int(round(value))


def side_of(text: str) -> str | None:
    low = text.lower()
    if re.search(SELL_WORDS, low):
        return "wts"
    if re.search(BUY_WORDS, low):
        return "wtb"
    return None


_OTHER = frozenset(skeleton(w + end) for w in OTHER_THING for end in ("", "s"))


def _by_itself(line: str, start: int, end: int) -> bool:
    """Whether what the line (a skeleton) names from ``start`` to ``end`` is no part of a longer name."""
    before, after = re.search(r"([a-z]+)[ +-]*$", line[:start]), re.match(r"[ +-]*([a-z]+)", line[end:])
    if after is not None and after[1] in ("potion", "piece"):  # "haste potion", "bone, 1 piece" are the goods
        after = None
    return not (before is not None and before[1] in _OTHER or after is not None and after[1] in _OTHER)


#: "рецепт сс д", "Recipe: Soulshot: D-Grade", "рецепт Great Sword 60%"
RECIPE = re.compile(r"рецепт\w*|\brecip\w*|\brecept\w*|\bretsept\w*", re.IGNORECASE)
PERCENT = re.compile(r"\(?\b(\d{1,3})\s*%\)?")


def recipe_product(name: str) -> tuple[str, int]:
    """What a recipe makes, by the item's name, and how often it works in per cent."""
    percent = PERCENT.search(name)
    return PERCENT.sub("", name.split(":", 1)[-1]).strip(), int(percent[1]) if percent else 100


def _recipe_of(text: str, names: dict[int, str]) -> int | None:
    """Which of the recipes among ``names`` the text names; without a chance in it, the surest."""
    asked, body = PERCENT.search(text), RECIPE.sub(" ", PERCENT.sub(" ", text))
    s, shot, found = skeleton(body), item_of(body, {}), []
    for item_id, name in names.items():
        if not RECIPE.match(name):
            continue
        product, percent = recipe_product(name)
        full = skeleton(product)
        if asked and int(asked[1]) != percent or "package" in name.lower():
            continue
        if shot is not None and item_of(product, {}) == shot or full and re.search(rf"\b{re.escape(full)}\b", s):
            found.append((len(full), percent, item_id))
    return max(found)[2] if found else None


def item_of(text: str, names: dict[int, str] | None = None) -> int | None:
    """
    The item the text names: the shots and their grades, the given names, then the players' words. A word that is
    only a part of another thing's name names nothing: 142 adena were agreed on for a Bone Helmet by one who had bones
    to sell (2026-12-26).
    """
    if RECIPE.search(text):
        return _recipe_of(text, names or {})
    if (crystal := crystal_names.find(text)) is not None:
        return crystal[0]
    s = skeleton(text)
    shots = re.search(SHOTS, s)
    if shots:
        kind, grade = shots.group(1), (shots.group(2) or "d")
        grade = "" if grade in ("nh", "ng", "no hrade") else grade
        table = BLESSED if kind in ("bsps", "bs", "bss") or kind.startswith("blesed") else \
            SPIRITSHOTS if kind.startswith(("sps", "spiri")) else SOULSHOTS
        if kind != "s" or shots.group(2):  # a lone "s" is no soulshot
            return table[grade]
    for name_id, name in sorted((names or {}).items(), key=lambda kv: -len(kv[1])):
        full = skeleton(name)
        if full and any(_by_itself(s, *m.span()) for m in re.finditer(rf"\b{re.escape(full)}(?:e?s)?\b", s)):
            return name_id
    crystal = CRYSTAL_GRADE.search(text.lower())
    if crystal:
        return CRYSTALS[next(filter(None, crystal.groups())).translate(CYRILLIC)]
    for pattern, item_id in WORDS:
        if any(_by_itself(s, *m.span()) for m in re.finditer(rf"\b(?:{pattern})(?![a-z])", s)):
            return item_id
    return None


def numbers(text: str, value: float | None = None) -> tuple[int | None, int | None, int | None]:
    """(count, price per piece, price for all) of the text; ``value``: what one piece is worth, to tell them apart."""
    low = MINUTES.sub(" ", ECHO.sub("", crystal_names.without(text.lower())))
    count = price = total = None
    m = COUNT_BEFORE.search(low) or COUNT_AFTER.search(low)
    if m:
        count = int(m.group(1))
        low = low[:m.start()] + " " + low[m.end():]
    m = EACH.search(low) or EACH_BEFORE.search(low)
    if m:
        price = amount(m.group(1), m.group(2))
        low = low[:m.start()] + " " + low[m.end():]
    rest = [amount(d, k) for d, k in NUMBER.findall(low)]
    for n in rest:
        if price is None and (value is None or PRICE_SPAN[0] * value <= n <= PRICE_SPAN[1] * value):
            price = n
        elif count is not None and total is None and value and PRICE_SPAN[0] * value <= n / count <= PRICE_SPAN[1] * value:
            total = n
        elif count is None:
            count = n
        elif total is None:
            total = n
    if price is None and total is not None and count:
        price = int(round(total / count))
    return count, price, total


def parse_offer(text: str, names: dict[int, str] | None = None,
                value: Callable[[int], float] | None = None) -> list[Offer]:
    """The offers of a WTS / WTB line, one per item (``"WTS coal, нитки по 100"`` - two)."""
    side = side_of(text)
    body = re.sub(SELL_WORDS + "|" + BUY_WORDS, " ", text, flags=re.IGNORECASE)
    out = []
    for part in re.split(r"[,;/|]| і | та | and ", body):
        item_id = item_of(part, names)
        if item_id is None:
            continue
        if RECIPE.search(part):
            part = PERCENT.sub(" ", part)
        count, price, _ = numbers(part, value(item_id) if value else None)
        out.append(Offer(side, item_id, count, price))
    return out


def adena_text(price: int) -> str:
    """2500 -> "2.5к", 1000 -> "1к", 1200000 -> "1.2кк", 90 -> "90"."""
    if price >= 1_000_000:
        return f"{price / 1_000_000:.1f}".rstrip("0").rstrip(".") + "кк"
    if price >= 1000 and price % 100 == 0:
        return f"{price / 1000:.1f}".rstrip("0").rstrip(".") + "к"
    return str(price)


#: the words of the haggling; {price} {name} {count} {total}
LINES = {
    "offer_sell": ("є {count} шт {name}, по {price}", "{name} є, {count} шт, по {price}",
                   "маю {count} шт {name}, по {price}", "{name}, {count} шт, по {price} за штуку"),
    "offer_buy": ("візьму {name}, {count} шт по {price}", "{name}: {count} шт по {price} дам",
                  "{count} шт {name} по {price} заберу", "давай {count} шт {name} по {price}?"),
    "ask_price": ("почім {name}? треба {count} шт", "скільки хочеш за {name}? візьму {count} шт"),
    "how_many": ("скільки треба?", "скільки тобі?"),
    "counter_sell": ("{price} і забирай", "ну {price}, не менше", "давай {price}", "{price} - норм ціна"),
    "counter_buy": ("{price} максимум", "ну {price} дам", "давай {price}", "{price}, більше не дам"),
    "last": ("останнє: {price}", "{price} і все", "ну {price}, останнє слово"),
    "refuse": ("ні, так не піде", "не смішно", "ні, за стільки ні"),
    "give_up": ("ну як хочеш", "ок, тоді ні", "ну то шукай дешевше)", "ну ок, удачі"),
    "agreed": ("ок, {count} шт по {price}. підходь, кину трейд", "домовились, {count} шт по {price}, це {total}",
               "+, {count} шт по {price}. кидай трейд", "ок, {count} шт по {price}, трейдну"),
    "gone": ("відбій, вже нема", "сорі, відбій, вже нема в мене"),
    "price_is": ("{count} шт по {price}", "є {count} шт, по {price}", "по {price}, маю {count} шт"),
}


class Haggle:
    """
    One deal of an agent with a player over one item: the agent sells (``sells``) or buys. Its price starts at
    ``start`` and moves towards the player's by the persona's concessions, never past ``limit``.
    """

    def __init__(self, sells: bool, item_id: int, name: str, count: int, start: int, limit: int,
                 traits: dict[str, float], rng: random.Random | None = None, value: float = 0.0, have: int = 0):
        self.sells = sells
        self.item_id, self.name, self.count = item_id, name, max(int(count), 1)
        self.have = have or self.count
        self.price, self.limit = int(start), int(limit)
        if sells:
            self.price = max(self.price, self.limit)
        else:
            self.price = min(self.price, self.limit)
        self.value = value
        self.rng = rng or random.Random()
        a, e = traits.get("agreeableness", 0.5), traits.get("economy", 0.5)
        patience = 0.5 * traits.get("conscientiousness", 0.5) + 0.5 * traits.get("stability", 0.5)
        #: the share of the gap it gives up a round, the gap it lets go at once (of the price), the rounds it haggles
        self.give_in = min(max(0.2 + 0.35 * a - 0.15 * e, 0.1), 0.6)
        self.close_gap = 0.02 + 0.08 * (1.0 - patience)
        self.rounds_max = 2 + round(3 * patience)
        self.rounds = 0
        self.final = False
        self.their: int | None = None
        #: the player has said how many
        self.told = False
        self.status = "open"  # open, agreed, failed

    def _ok(self, their: int) -> bool:
        return their >= self.price if self.sells else their <= self.price

    def within(self, their: int) -> bool:
        return their >= self.limit if self.sells else their <= self.limit

    def _say(self, key: str) -> str:
        return self.rng.choice(LINES[key]).format(price=adena_text(self.price), name=self.name, count=self.count,
                                                  total=adena_text(self.price * self.count))

    def opening(self) -> str:
        return self._say("offer_sell" if self.sells else "offer_buy")

    def asks(self) -> str:
        """A buyer's first line: what it costs, and how many it wants."""
        return self._say("ask_price")

    def agree(self, price: int) -> str:
        self.price, self.status = int(price), "agreed"
        return self._say("agreed")

    def _concede(self, toward: int) -> str:
        """Move toward ``toward`` (the player's price or the limit) by the persona's share."""
        self.rounds += 1
        step = (self.price - toward) * self.give_in
        new = self.price - step
        new = max(new, self.limit) if self.sells else min(new, self.limit)
        self.price = int(round(new))
        if self.rounds >= self.rounds_max:
            self.final = True
            return self._say("last")
        return self._say("counter_sell" if self.sells else "counter_buy")

    def gone(self) -> str:
        """The goods are not there any more: the seller says so."""
        self.status = "failed"
        return self._say("gone")

    def hear(self, text: str) -> str | None:
        """The player's line in the haggling; the agent's answer (``None``: nothing to say to it)."""
        if self.status != "open":
            return None
        s = skeleton(text)
        count, price, _ = numbers(text, self.value or None)
        if re.search(BUSY, s) or price is None and re.search(GOODBYE, s):
            self.status = "failed"
            return ""
        price = price or None  # nothing is given away
        if count:
            self.count, self.told = min(count, self.have), True
            if not self.sells:
                self.have = self.count  # it has no more: "50 по 150" was agreed on over one piece of suede
        if price is not None:
            self.their = price
            if self._ok(price) or abs(self.price - price) <= self.close_gap * self.price and self.within(price):
                return self.agree(price)
            if self.within(price) and self.rounds >= self.rounds_max // 2:
                return self.agree(price)  # haggled enough: a price within its limit will do
            if self.final:
                self.status = "failed"
                return self._say("give_up")
            if not self.within(price):
                if self.rounds + 1 >= self.rounds_max:
                    self.status = "failed"
                    return self._say("refuse")
                return self._concede(self.limit)
            return self._concede(price)
        if re.search(END, s):
            self.status = "failed"
            return self._say("give_up")
        if re.search(YES, s):
            return self.agree(self.price)
        if re.search(CHEAPER, s):
            if self.final:
                return self._say("last")
            return self._concede(self.limit)
        if re.search(NO, s):
            if self.final or self.rounds and self.rng.random() > self.give_in:
                self.status = "failed"
                return self._say("give_up")
            return self._concede(self.limit)
        if re.search(ASK_PRICE, s) or "?" in text:
            return self._say("price_is")
        return None

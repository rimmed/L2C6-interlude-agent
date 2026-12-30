"""
The talk about work: a crafter tells what it makes out of others' goods ("крафчу Bone Breastplate, мати ваші, Dion"), a player
asks who makes a thing ("хто скрафтить Bone Breastplate?"), and the two agree on the fee in whispers. The work itself is done
through the craft store: the crafter opens it with the fee agreed on, and the server takes the goods and the fee.

Each agent talks from the ``market`` block of its status: ``crafts`` (what it makes: ``item_id``, ``name``, ``fee``),
``craft_open`` (it sits in its craft store) and ``seeks`` (what it wants made: ``item_id``, ``name``, ``most``, the most it pays,
``ready``, the goods are there, and ``ask``, it knows nobody who makes it now).
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass

from .haggle import CHEAPER, END, NO, NUMBER, YES, adena_text, amount, item_of, side_of
from .router import skeleton

#: on the skeleton: somebody wants a thing made; somebody makes things
ASKS = re.compile(r"\bhto\b.{0,30}\bs?kraft|\bs?kraft(ish?|it|ite|nesh?|ni)\b|\b(shuk\w+|potrib\w+|treba) (kraft\w*|hnom\w*)"
                  r"|\b(ned|lf|vtb|vho can) craft|\bcraft\w*\b.*\?")
OFFERS = re.compile(r"\bs?krafcu\b|\bkraftu\b|\bkraft\b|\bcraft(ing)?\b")
#: the fee in an offer ("скрафчу Bone Breastplate за 6.2к"), and how sure the recipe is
FEE = re.compile(r"(?:\bза|\bfee|\bробота)\s*(\d+(?:[.,]\d+)?)\s*(kk|кк|k|к|m|м)?")
PERCENT = re.compile(r"(\d{1,3})\s*%")

#: a crafter tells of its work, and a player asks for some, this often at most (seconds)
AD_EVERY_S, ASK_EVERY_S = (900.0, 1500.0), (1200.0, 2400.0)
#: the things named in one ad
NAMED = 3
#: a talk without a word this long is over
TALK_S = 300.0
#: the crafter goes down to this share of its fee: a soft one, one keen on money
LEAST = (0.7, 0.9)
#: from this economy on a customer tries for less, and at how much of the fee it begins
KEEN, TRIES = 0.6, 0.75
#: so many lines with a price one side writes; then it is yes or no
ROUNDS = 2
#: it sits in the store for a customer it agreed with (minutes)
SITS_MIN = 15

AD = ("крафчу {names}, мати ваші", "крафт {names}, матеріали ваші, пм", "скрафчу {names} з ваших матеріалів")
ASK = ("хто скрафтить {name}? мати мої", "шукаю крафтера на {name}, мати є", "хто крафтить {name}? пм")
OFFER = ("скрафчу {name} за {fee}, мати твої", "{name} скрафчу за {fee}, матеріали з тебе")
LESS = ("за {fee} зробиш?", "а за {fee} скрафтиш?", "давай за {fee}")
COUNTER = ("{fee}, менше ніяк", "ну давай за {fee}", "{fee} і роблю")
AGREED = ("ок, {fee}. сиджу в крамниці крафту, {town}", "домовились, {fee}. шукай мою крамницю крафту, {town}")
TAKES_NOW, TAKES_LATER = ("ок, йду", "домовились, зараз підійду"), ("ок, дозбираю мати й прийду", "добре, доберу матеріали і зайду")
TOO_DEAR = ("дорого, пас", "не, дорого", "та ні, дорого виходить")
AS_YOU_LIKE = ("ок, як хочеш", "ну ок", "як знаєш")


def craft_side(text: str) -> str:
    """``asks`` (wants a thing made), ``offers`` (makes things) or ``""``: no such line."""
    s = skeleton(text)
    if ASKS.search(s):
        return "asks"
    return "offers" if OFFERS.search(s) and side_of(text) is None else ""  # "куплю сталь на крафт" is trade


def fee_of(text: str) -> int | None:
    """The fee an offer names."""
    found = FEE.search(text.lower())
    return amount(*found.groups()) if found else None


def named_in(text: str, names: dict[int, str]) -> list[tuple[int, int | None]]:
    """The things of ``names`` in the line, each with the chance of its recipe in per cent when that is said."""
    out = []
    for part in re.split(r"[,;/|]", text):
        item_id, percent = item_of(PERCENT.sub(" ", part), names), PERCENT.search(part)
        if item_id in names and item_id not in [i for i, _ in out]:
            out.append((item_id, int(percent[1]) if percent else None))
    return out


@dataclass
class Work:
    """The talk of one agent with one player about one thing."""

    item_id: int
    name: str
    #: the agent's own word, and how far it goes
    fee: int
    limit: int
    #: the agent is the crafter
    makes: bool
    town: str
    last: float
    rounds: int = 0
    agreed: bool = False


class CraftTalk:
    """The talk about work of all the society's agents."""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self.talks: dict[tuple[str, str], Work] = {}
        self._ad_at: dict[str, float] = {}
        self._ask_at: dict[str, float] = {}

    @staticmethod
    def _market(link) -> dict:
        return link.status.get("market") or {}

    @staticmethod
    def _economy(link) -> float:
        return link.talker.trait("economy") if link.talker is not None else 0.5

    def _names(self, link) -> dict[int, str]:
        """What the agent makes or wants made."""
        market = self._market(link)
        return {int(e["item_id"]): str(e["name"]) for e in [*market.get("crafts", []), *([market["seeks"]] if market.get("seeks") else [])]}

    def active(self, link, player: str, now: float) -> Work | None:
        work = self.talks.get((link.name, player))
        if work is not None and now - work.last > TALK_S:
            del self.talks[(link.name, player)]
            return None
        return work

    def concerns(self, link, player: str, text: str, now: float) -> bool:
        """Whether a whisper is about work."""
        return self.active(link, player, now) is not None or bool(craft_side(text)) and bool(named_in(text, self._names(link)))

    # -- its own lines ---------------------------------------------------------------------------------------------------

    def _due(self, at: dict[str, float], link, now: float, every: tuple[float, float]) -> bool:
        due = at.get(link.name)
        if due is None:  # not all at once after the start
            at[link.name] = now + every[0] * self.rng.random()
        elif now >= due:
            at[link.name] = now + self.rng.uniform(*every)
            return True
        return False

    def shout(self, link, now: float) -> str | None:
        """A crafter on the market tells what it makes; who has the goods and knows no crafter asks for one."""
        market = self._market(link)
        crafts, seeks, town = market.get("crafts") or [], market.get("seeks") or {}, str(market.get("town") or "")
        if crafts and town and (market.get("on_market") or market.get("craft_open")) and self._due(self._ad_at, link, now, AD_EVERY_S):
            names = ", ".join(self._sure(c) for c in crafts[:NAMED])
            return f"{self.rng.choice(AD).format(names=names)}, {town}"
        if seeks.get("ask") and town and self._due(self._ask_at, link, now, ASK_EVERY_S):
            return f"{self.rng.choice(ASK).format(name=seeks['name'])}, {town}"
        return None

    @staticmethod
    def _sure(entry: dict) -> str:
        rate = int(entry.get("rate") or 100)
        return entry["name"] if rate >= 100 else f"{entry['name']} {rate}%"

    # -- the lines of others ---------------------------------------------------------------------------------------------

    def offers(self, links, player: str, text: str, now: float) -> list[tuple[object, str]] | None:
        """
        A line in the open: one of ``links`` who makes what is asked for answers. ``None``: the line is not about work. An ad of
        a crafter needs no answer, each agent remembers it by itself (``MarketDesk.hear``).
        """
        side = craft_side(text)
        if not side:
            return None
        able = []
        for link in links if side == "asks" else ():
            craft = self._craft(link, text)
            if craft is not None and self._market(link).get("town") and self.active(link, player, now) is None:
                able.append((link, craft))
        if not able:
            return []
        sitting = [a for a in able if self._market(a[0]).get("craft_open")]
        link, craft = min(sitting or able, key=lambda a: a[1]["fee"])
        return [(link, self._offer(link, player, craft, now))]

    def _craft(self, link, text: str) -> dict | None:
        crafts = {int(c["item_id"]): c for c in self._market(link).get("crafts") or []}
        named = named_in(text, {i: str(c["name"]) for i, c in crafts.items()})
        return crafts[named[0][0]] if named else None

    def _offer(self, link, player: str, craft: dict, now: float) -> str:
        fee, town = int(craft["fee"]), str(self._market(link).get("town") or "")
        least = LEAST[0] + (LEAST[1] - LEAST[0]) * self._economy(link)
        self.talks[(link.name, player)] = Work(int(craft["item_id"]), str(craft["name"]), fee, _round(fee * least), True, town, now)
        return f"{self.rng.choice(OFFER).format(name=self._sure(craft), fee=adena_text(fee))}, {town}"

    def whisper(self, link, player: str, text: str, now: float) -> str | None:
        """The answer to a whisper; ``None``: it is not about work, "": heard, nothing to say."""
        work, side = self.active(link, player, now), craft_side(text)
        if side == "asks" and (work is None or work.makes) and (craft := self._craft(link, text)) is not None \
                and fee_of(text) is None:
            return self._offer(link, player, craft, now)
        if work is None:
            return self._hears_offer(link, player, text, now) if side == "offers" else None
        work.last = now
        if work.agreed:
            return "" if side or re.search(YES, skeleton(text)) else None
        return self._as_crafter(link, player, work, text) if work.makes else self._as_customer(link, player, work, text)

    # -- the customer ----------------------------------------------------------------------------------------------------

    def _hears_offer(self, link, player: str, text: str, now: float) -> str | None:
        seeks, fee = self._market(link).get("seeks") or {}, fee_of(text)
        if not seeks or fee is None or not named_in(text, {int(seeks["item_id"]): str(seeks["name"])}):
            return None
        most = int(seeks.get("most") or 0)
        work = Work(int(seeks["item_id"]), str(seeks["name"]), 0, most, False, "", now)
        self.talks[(link.name, player)] = work
        if fee > most or self._economy(link) >= KEEN:
            work.fee, work.rounds = _round(min(fee * TRIES, most)), 1
            if work.fee >= fee * TRIES * TRIES:  # else they are too far apart for a talk
                return self.rng.choice(LESS).format(fee=adena_text(work.fee))
            del self.talks[(link.name, player)]
            return self.rng.choice(TOO_DEAR)
        return self._takes(link, work)

    def _as_customer(self, link, player: str, work: Work, text: str) -> str | None:
        fee, s = _amount(text), skeleton(text)
        if fee is None and re.search(YES, s):
            return self._takes(link, work)
        if fee is not None and fee <= work.limit:
            return self._takes(link, work)
        if fee is None and not re.search(NO, s) and not re.search(END, s):
            return None
        if fee is not None and work.rounds < ROUNDS and _round(work.limit) > work.fee:  # its last word
            work.rounds, work.fee = ROUNDS, _round(work.limit)
            return self.rng.choice(LESS).format(fee=adena_text(work.fee))
        del self.talks[(link.name, player)]
        return self.rng.choice(TOO_DEAR) if fee is not None else self.rng.choice(AS_YOU_LIKE)

    def _takes(self, link, work: Work) -> str:
        work.agreed = True
        return self.rng.choice(TAKES_NOW if (self._market(link).get("seeks") or {}).get("ready") else TAKES_LATER)

    # -- the crafter -----------------------------------------------------------------------------------------------------

    def _as_crafter(self, link, player: str, work: Work, text: str) -> str | None:
        fee, s = _amount(text), skeleton(text)
        if fee is None and re.search(END, s):
            del self.talks[(link.name, player)]
            return self.rng.choice(AS_YOU_LIKE)
        if fee is None and re.search(YES, s) or fee is not None and fee >= work.limit:
            work.fee, work.agreed = min(work.fee, fee or work.fee), True
            return self.rng.choice(AGREED).format(fee=adena_text(work.fee), town=work.town)
        if fee is None and not re.search(CHEAPER, s) and not re.search(NO, s):
            return f"{adena_text(work.fee)} за роботу, мати твої" if "?" in text else None
        work.rounds += 1
        work.fee = work.limit if work.rounds >= ROUNDS else _round((work.fee + work.limit) / 2)
        if work.rounds > ROUNDS:
            del self.talks[(link.name, player)]
            return self.rng.choice(AS_YOU_LIKE)
        return self.rng.choice(COUNTER).format(fee=adena_text(work.fee))

    def agreed(self, link, player: str) -> dict | None:
        """The command for the crafter that has just agreed: it opens its craft store with that fee."""
        work = self.talks.get((link.name, player))
        if work is None or not work.agreed or not work.makes:
            return None
        del self.talks[(link.name, player)]
        return {"kind": "shop_craft", "args": {"item_id": work.item_id, "fee": work.fee, "player": player, "minutes": SITS_MIN},
                "why": f"agreed in the chat: {work.name} for {work.fee}", "ttl": 600}


def _amount(text: str) -> int | None:
    found = NUMBER.search(PERCENT.sub(" ", text.lower()))
    return amount(*found.groups()) if found else None


def _round(fee: float) -> int:
    """Two digits and zeros, as a player writes it."""
    step = 10 ** max(len(str(int(fee))) - 2, 0)
    return int(fee // step * step)

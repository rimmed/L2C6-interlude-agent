"""
The trade talk of the society's agents: an answer to a player's WTS / WTB when one of them has the thing or wants it,
the haggling in whispers (:class:`~.haggle.Haggle`), the deal command when they agree, and now and then the agents'
own WTS / WTB in the trade chat (off by default, as LFP).

Each agent haggles with its own prices: the ``market`` block of its status (its goods with the price it asks and the
least it takes, its wants with its bid and the most it pays), from its own price book. A sly persona (low
Honesty-Humility) starts further from them.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass

from ..knowledge import GRADED_SHOTS
from ..market.deal import MEET_S, OFF, TRIP_WORTH
from ..market.places import TOWN_REACH, Landmark, beside, landmark_for, landmark_in, nearest_market, town_in
from ..soulcrystal import names as crystal_names
from .craft_talk import CraftTalk
from .haggle import RECIPE, Haggle, adena_text, item_of, numbers, parse_offer, recipe_product, side_of
from .recipe_talk import RecipeTalk
from .router import skeleton
from .soul_talk import SoulTalk

ADENA = 57
#: a haggling without a word this long is over
TALK_S = 300.0
#: an agent's own WTS / WTB in the trade chat at most this often (and only with goods worth it)
SHOUT_EVERY_S = (900.0, 1800.0)
SHOUT_WORTH = 1000
#: shots for sale are told of again after so long, or when there are so many more; a handful is not worth anybody's way
SHOTS_EVERY_S, SHOTS_MORE, SHOTS_LEAST = (600.0, 1200.0), 1000, 200
#: shots not found in the stores are asked for in whispers for so long, one seller after the other
MISSED_S, NEXT_SELLER_S = 180.0, 30.0
#: whispers answer an ad for so long
AD_S = 900.0
#: a deal agreed on is the only one until it is done or called off, or so long (the way there and the wait)
DEAL_S = 1500.0
#: what the others hear meanwhile: one who has agreed already (OFF is read by its side), one who only asks
CALL_OFF = ("відбій, вже домовився з іншим", "сорі, відбій, домовився з іншим")
#: what it says to a seller with too little for the way
TOO_FAR = ("далеко їхати за {count} шт, відбій", "сорі, відбій, заради {count} шт не поїду")
#: a haggling that came to nothing is remembered so long: a price it can take ends it well after all, others stay unanswered
ENDED_S = 180.0
BUSY = ("зараз трейджусь з іншим, напиши трохи пізніше", "сорі, вже з іншим домовився, пиши за 10 хв")
#: with less than this share of the goods left the deal is off; a few shots used up while they talk change only the count
STILL_THERE = 0.5
#: honesty below this starts further from its price (up to INFLATE_MOST over the ask / under the bid)
SLY_BELOW, INFLATE_MOST = 0.35, 0.3
#: how players here call the common things (the datapack's names are English)
UA_NAMES = {1864: "стебла", 1865: "лак", 1866: "замша", 1867: "шкури", 1868: "нитки", 1869: "руда", 1870: "вугілля",
            1871: "деревне вугілля", 1872: "кістки", 1873: "срібло", 1880: "сталь", 1882: "шкіра", 1884: "мотузки",
            1463: "сс д", 2510: "спс д", 3948: "бспс д", 1835: "сс нг", 1458: "кристали д", 1459: "кристали C",
            1460: "кристали B", 1461: "кристали A", 1462: "кристали S", 736: "соє"}
#: the seller offers another thing than the one asked for
NOT_THAT = ("та ні, мені {name}", "не те, я про {name}", "мені {name} треба, це не то")
#: the partner of a deal asks where the agent is, and what it answers ({place}: "біля гк")
WHERE = re.compile(r"\bде\s+(?:ти|ви|стоїш|чекаєш|зустр\w*|тебе|саме)\b|\b(?:ти|ви)\s+де\b|\bкуди\s+(?:йти|іти|піді\w+|підходи\w*)"
                   r"|\bwhere\b|\bde\s+ti\b|\bti\s+de\b", re.IGNORECASE)
I_AM = ("я {place}", "стою {place}", "{place}, чекаю")
I_COME = ("йду, буду {place}", "ще йду, зустрінемось {place}")
SHOUT_SELL = ("WTS {names}, пм", "продам {names}, пишіть", "WTS {names} недорого", "{names} - продам, пм")
#: how often the ad of one who has goods and lacks gear is about the gear
ASKS_FOR_GEAR = 0.5
SHOUT_BUY_ONE = ("WTB {names}, пм", "куплю {names}, пм ціну", "куплю {names}")
#: a crafter's ad for gear of a grade to break, and how others read it ("куплю D-речі на кристали", "wtb d gear")
SHOUT_SCRAP = ("куплю {grade}-речі на кристали, пм", "скупаю {grade}-речі на кристали", "WTB {grade}-речі на кристали, пм")
SCRAP = re.compile(r"\b([dcbasдсбав])[- ]?(?:grade|грейд\w*)?[- ]?(?:реч|шмот|спорядж|gear|items)")
CYRILLIC_GRADES = {"д": "D", "с": "C", "б": "B", "в": "B", "а": "A"}
SHOUT_BUY = ("WTB {names}, пм", "куплю {names}", "скупаю {names}, пишіть")


@dataclass
class Talk:
    """A haggling of one agent with one player."""

    agent: object  # the society's Link
    player: str
    haggle: Haggle
    last: float
    #: the market town the ad named: they meet there
    town: str = ""
    #: where in it: the seller names it when they agree
    place: Landmark | None = None


def _traits(link) -> dict[str, float]:
    talker = link.talker
    names = ("agreeableness", "conscientiousness", "stability", "honesty", "economy")
    return {n: talker.trait(n) for n in names} if talker is not None else {}


def inflate(honesty: float, rng: random.Random) -> float:
    """How much further a sly persona starts (0 for an honest one)."""
    if honesty >= SLY_BELOW:
        return 0.0
    return INFLATE_MOST * (SLY_BELOW - honesty) / SLY_BELOW * rng.uniform(0.6, 1.0)


def _worth(entry: dict | None) -> float:
    """What the whole of a good or a want is worth."""
    return float(entry.get("value") or entry.get("ask") or entry.get("bid") or 0) * int(entry["count"]) if entry else 0.0

#: a whisper of so few words with a price is about the one thing of the advert, when that is not too far from its value
PRICE_WORDS, PRICE_LIKE = 5, 0.3


class MarketTalk:
    """The trade talk of all the society's agents."""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        #: the talk about work: crafters and their customers
        self.crafts = CraftTalk(self.rng)
        #: recipes asked for, and offered to who asked
        self.recipes = RecipeTalk(self._called, self.rng)
        #: soul crystals asked for and swapped
        self.souls = SoulTalk(self.rng)
        self.talks: dict[tuple[str, str], Talk] = {}
        self.shout_at: dict[str, float] = {}
        #: (agent, seller) -> when it asked for shots no store had, and when it may ask the next one
        self._asked_sellers: dict[tuple[str, str], float] = {}
        self._asked_seller_at: dict[str, float] = {}
        #: agent -> shots it told of: item id -> (when to tell again, how many there were)
        self.shots_told: dict[str, dict[int, tuple[float, int]]] = {}
        #: agent -> when it may ask for shots again
        self.shots_asked: dict[str, float] = {}
        #: agent -> its own last ad: (side, town, when); a whisper after it is about these things
        self.advertised: dict[str, tuple[str, str, float]] = {}
        #: agent -> the one thing its advert named, and when: "4к норм?" is about that
        self.named: dict[str, tuple[int, float]] = {}
        #: hagglings that came to nothing: (agent, player) -> (the talk, when)
        self.ended: dict[tuple[str, str], tuple[Talk, float]] = {}
        #: agent -> where it meets the partner of that deal
        self.places: dict[str, Landmark] = {}
        #: agent -> the partner of the deal it has agreed on, and until when that may take
        self.deals: dict[str, tuple[str, float]] = {}

    # -- what the agents have ------------------------------------------------------

    @staticmethod
    def _market(link) -> dict:
        return link.status.get("market") or {}

    def _names(self, links) -> dict[int, str]:
        out = {}
        for link in links:
            for entry in self._market(link).get("goods", []) + self._market(link).get("wants", []):
                out[int(entry["item_id"])] = str(entry.get("name") or "")
        return out

    def _values(self, links):
        values = {}
        for link in links:
            for entry in self._market(link).get("goods", []) + self._market(link).get("wants", []):
                values[int(entry["item_id"])] = float(entry.get("value") or 0) or None
        return lambda item_id: values.get(item_id)

    @staticmethod
    def _entry(link, key: str, item_id: int) -> dict | None:
        return next((e for e in (link.status.get("market") or {}).get(key, []) if int(e["item_id"]) == item_id), None)

    def active(self, agent: str, player: str, now: float) -> Talk | None:
        talk = self.talks.get((agent, player))
        if talk is not None and (talk.haggle.status != "open" or now - talk.last > TALK_S):
            del self.talks[(agent, player)]
            return None
        return talk

    # -- one deal at a time -------------------------------------------------------

    def partner(self, link, now: float) -> str:
        """With whom the agent has a deal open, "": with nobody."""
        player, until = self.deals.get(link.name, ("", 0.0))
        if player and now < until:
            return player
        return next((str((d.get("args") or {}).get("player") or "") for d in link.status.get("directives") or []
                     if d.get("kind") == "deal"), "")

    def done(self, agent: str, player: str = "") -> None:
        """The deal of the agent (with ``player``) is over, however it ended."""
        if player in ("", self.deals.get(agent, ("",))[0]):
            self.deals.pop(agent, None)
            self.places.pop(agent, None)

    # -- hearing ----------------------------------------------------------------

    def concerns(self, link, player: str, text: str, now: float) -> bool:
        """Whether a whisper is about a trade: a haggling runs, or it asks for what the agent has advertised."""
        if self.active(link.name, player, now) is not None or self.crafts.concerns(link, player, text, now) \
                or self.souls.concerns(link, player, text, now):
            return True
        return self._meant(link, text, now) or any(
            o.item_id is not None and (o.side or self._advertised(link, now))
            for o in parse_offer(text, self._names([link]), self._values([link])))

    def _meant(self, link, text: str, now: float) -> int:
        """The thing of the agent's advert when a whisper tells nothing but a price; 0: it named several, or none."""
        item_id, at = self.named.get(link.name, (0, 0.0))
        if not item_id or not self._advertised(link, now) or self.advertised[link.name][2] != at:
            return 0
        value = self._values([link])(item_id) or 0
        price = numbers(text, value or None)[1] if len(text.split()) <= PRICE_WORDS else None
        return item_id if price is not None and value * PRICE_LIKE <= price <= value / PRICE_LIKE else 0

    def _advertised(self, link, now: float) -> str:
        side, _, at = self.advertised.get(link.name, ("", "", -1e9))
        return side if now - at < AD_S else ""

    @staticmethod
    def comes(link, town: str, worth: float) -> bool:
        """Whether an agent goes to ``town`` for a deal of ``worth`` adena: it is there, or the way pays."""
        market = link.status.get("market") or {}
        if not town or market.get("town") == town:
            return True
        return worth >= TRIP_WORTH and not link.status.get("party")

    def offers(self, links, player: str, text: str, now: float) -> list[tuple[object, str]]:
        """
        A player's WTS / WTB line: for each item one of ``links`` has (or wants), the agent that answers and its first
        line. Agents already haggling with the player are left alone.
        """
        work = self.crafts.offers(links, player, text, now)
        if work is not None:
            return work
        out, town = [], town_in(skeleton(text))
        swap = self.souls.offers([link for link in links if not self.partner(link, now) and self.comes(link, town, TRIP_WORTH)], player, text, town, now)
        if swap is not None:
            return swap
        scrap = self._scrap(links, player, text, now, town)
        if scrap is not None:
            return scrap
        for offer in parse_offer(text, self._names(links), self._values(links)):
            if offer.side is None or offer.item_id is None:
                continue
            key = "goods" if offer.side == "wtb" else "wants"
            for link in links:  # a new line of the player in the open is a new topic: older talks with it end
                if (link.name, player) in self.talks and not out:
                    del self.talks[(link.name, player)]
            able = [link for link in links if self._entry(link, key, offer.item_id) is not None
                    and self.active(link.name, player, now) is None and not self.partner(link, now) and link not in [o[0] for o in out]
                    and self.comes(link, town, _worth(self._entry(link, key, offer.item_id)))]
            if not able:
                continue
            link = self.rng.choices(able, [0.2 + _traits(lk).get("economy", 0.5) for lk in able])[0]
            text_out = self.start(link, player, offer.side, offer.item_id, offer.count, offer.price, now, town)
            if text_out:
                out.append((link, text_out))
        return out

    def _scrap(self, links, player: str, text: str, now: float, town: str) -> list[tuple[object, str]] | None:
        """The answer to a player who buys gear of a grade to break: one agent offers its cheapest. ``None``: no such ad."""
        asked = SCRAP.search(text.lower())
        if asked is None or side_of(text) != "wtb":
            return None
        grade = CYRILLIC_GRADES.get(asked[1], asked[1].upper())
        able = []
        for link in links:
            pieces = [g for g in self._market(link).get("goods", []) if g.get("grade") == grade]
            piece = min(pieces, key=lambda g: g["least"], default=None)
            if piece is not None and self.active(link.name, player, now) is None and not self.partner(link, now) \
                    and self.comes(link, town, _worth(piece)):
                able.append((link, piece))
        if not able:
            return []
        link, piece = min(able, key=lambda a: a[1]["least"])
        line = self.start(link, player, "wtb", int(piece["item_id"]), 1, None, now, town)
        return [(link, line)] if line else []

    def start(self, link, player: str, side: str, item_id: int, count: int | None, price: int | None,
              now: float, town: str = "") -> str | None:
        """Begin haggling: the player buys (``side`` "wtb") or sells; the agent's first line."""
        traits, sells = _traits(link), side == "wtb"
        entry = self._entry(link, "goods" if sells else "wants", item_id)
        if entry is None:
            return None
        up = inflate(traits.get("honesty", 0.5), self.rng)
        if sells:
            start, limit = int(entry["ask"] * (1.0 + up)), int(entry["least"])
            have = int(entry["count"])
            count = min(count or have, have)
        else:
            start, limit = int(entry["bid"] * (1.0 - up)), int(entry["most"])
            # as much as it wants and can pay
            have = min(int(entry["count"]), int(link.status.get("adena") or 1e12) // max(limit, 1))
            if have <= 0:
                return None
            count = min(count or have, have)
        name = self._called({**entry, "item_id": item_id})
        haggle = Haggle(sells, item_id, name, count, start, limit, traits, self.rng, float(entry.get("value") or 0),
                        have)
        self.talks[(link.name, player)] = Talk(link, player, haggle, now, town)
        if price is not None:
            answer = haggle.hear(str(price))
            if answer and haggle.status == "agreed":  # the first line names the thing: the player asked for several maybe
                return f"{name}: {answer}"
            if answer and haggle.status != "open":
                return answer
        if not sells and price is None:
            return haggle.asks()
        return haggle.opening()

    def speaks(self, link, player: str, text: str, now: float) -> bool:
        """
        Whether a line about a price to ``player`` is this talk's to say. The model said its own beside it: a price the
        agent had refused was agreed to, and one deal was closed at two prices (2026-12-26).
        """
        ended = self.ended.get((link.name, player), (None, -1e9))[1]
        return self.active(link.name, player, now) is not None or self.crafts.active(link, player, now) is not None or now - ended < ENDED_S \
            or self.partner(link, now) == player and numbers(text)[1] is not None

    def _after(self, link, player: str, text: str, now: float) -> str | None:
        """A word after a haggling that came to nothing; "": heard, and nothing to say."""
        talk, at = self.ended.get((link.name, player), (None, -1e9))
        if talk is None or now - at >= ENDED_S:
            self.ended.pop((link.name, player), None)
            return None
        h = talk.haggle
        price = numbers(text, h.value or None)[1]
        if price is None:
            return None
        if self._entry(link, "goods" if h.sells else "wants", h.item_id) is None or not h.within(price):
            return ""
        del self.ended[(link.name, player)]
        self.talks[(link.name, player)] = talk
        talk.last = now
        return h.agree(price)

    def _worth_the_way(self, link, talk: Talk) -> bool:
        """Whether what the player really has (or wants) pays the way to the town they meet in."""
        h = talk.haggle
        return h.status == "failed" or not (h.told or h.status == "agreed") \
            or self.comes(link, talk.town, max(h.value, h.price) * h.count)

    def whisper(self, link, player: str, text: str, now: float) -> str | None:
        """
        A whisper of the player to the agent: the haggling goes on, or a new trade line starts one. ``None``: it is not
        about a trade, "": it is, and there is nothing to say to it.
        """
        work = self.crafts.whisper(link, player, text, now) if self.active(link.name, player, now) is None else None
        if work is not None:
            return work
        talk, partner = self.active(link.name, player, now), self.partner(link, now)
        if OFF.search(text):  # it has agreed with somebody else
            self.talks.pop((link.name, player), None)
            return None
        if partner and partner != player and (talk is not None or self.concerns(link, player, text, now)):
            self.talks.pop((link.name, player), None)
            return self.rng.choice(CALL_OFF if talk is not None else BUSY)
        if talk is None and not partner and (swap := self.souls.whisper(link, player, text, now)) is not None:
            return swap
        if talk is None:
            if partner and WHERE.search(text):
                return self._whereabouts(link)
            if partner and (named := landmark_in(text, self._town(link))) is not None:  # the deal under way goes there
                self.places.setdefault(link.name, named)
                return ""
            if partner:  # about the deal under way: the trade window says the rest
                return "" if numbers(text)[1] is not None else None
            offers = parse_offer(text, self._names([link]), self._values([link]))
            for offer in offers:
                # "почім шкури?" after our "WTS шкури": the player buys
                ours = self._advertised(link, now)
                side = offer.side or {"wts": "wtb", "wtb": "wts"}.get(ours)
                if side and offer.item_id is not None:
                    town = self.advertised[link.name][1] if ours else ""
                    self.ended.pop((link.name, player), None)
                    count, price = offer.count, offer.price
                    if price is None and sum(o.item_id is not None for o in offers) == 1:  # "рецепт сс д: ок, 1 шт по 6к"
                        more, price, _ = numbers(text, self._values([link])(offer.item_id))
                        count = count or more
                    return self.start(link, player, side, offer.item_id, count, price, now, town)
            if meant := self._meant(link, text, now):
                side, town, _ = self.advertised[link.name]
                count, price, _ = numbers(text, self._values([link])(meant))
                return self.start(link, player, {"wts": "wtb", "wtb": "wts"}[side], meant, count, price, now, town)
            return self._after(link, player, text, now)
        talk.last = now
        h, goods = talk.haggle, self._market(link).get("goods")
        if h.sells and goods is not None:
            left = int((self._entry(link, "goods", h.item_id) or {}).get("count", 0))
            if left < h.count * STILL_THERE:
                return h.gone()  # sold to a merchant or to somebody else while they haggled
            h.have = min(h.have, left)  # it shot some of them meanwhile
            h.count = min(h.count, left)
        if not h.sells and numbers(text)[:2] != (None, None) and self._another(link, h, text):
            del self.talks[(link.name, player)]  # the price is of something else: no deal over it
            return self.rng.choice(NOT_THAT).format(name=h.name)
        answer = h.hear(text)
        if not h.sells and (named := landmark_in(text, talk.town or self._town(link))) is not None:
            talk.town, talk.place = named.town, named
        if not self._worth_the_way(link, talk):
            del self.talks[(link.name, player)]
            return self.rng.choice(TOO_FAR).format(count=h.count)
        if h.status == "failed":
            self.ended[(link.name, player)] = talk, now
        return answer

    @staticmethod
    def _town(link) -> str:
        """The market town the agent is in, or the nearest one."""
        x, y = (link.status.get("position") or (None, None))[:2]
        return str(MarketTalk._market(link).get("town") or "") if x is None else nearest_market(x, y)[0]

    def _another(self, link, h: Haggle, text: str) -> bool:
        """Whether the seller's line names another thing than the one the agent buys."""
        named = item_of(text, {**self._names([link]), **({} if h.item_id in UA_NAMES else {h.item_id: h.name})})
        return named is not None and named != h.item_id

    def names_place(self, link, player: str, text: str) -> str:
        """
        The line of a seller who has just agreed, with the landmark of the town where they meet ("…, біля гк, Dion");
        nothing is added for a player in sight, nor out of town over a handful.
        """
        talk = self.talks.get((link.name, player))
        x, y = (link.status.get("position") or (None, None))[:2]
        if talk is None or talk.haggle.status != "agreed" or not talk.haggle.sells or x is None \
                or player in (getattr(link, "near", None) or ()):
            return text
        h = talk.haggle
        town, _, distance = nearest_market(x, y)
        if not talk.town and (distance <= TOWN_REACH or h.price * h.count >= TRIP_WORTH):
            talk.town = town
        talk.place = landmark_for(talk.town, x, y)
        return f"{text}, {talk.place.beside}, {talk.town}" if talk.place is not None else text

    def _whereabouts(self, link) -> str:
        """The answer to "ти де?" of the partner of a deal: beside what it stands, or where it goes."""
        x, y = (link.status.get("position") or (None, None))[:2]
        at, to = beside(x, y) if x is not None else None, self.places.get(link.name)
        if at is not None:
            return self.rng.choice(I_AM).format(place=at.beside)
        return self.rng.choice(I_COME).format(place=to.beside) if to is not None else "ще йду"

    def agreed(self, link, player: str, now: float) -> dict | None:
        """The command when the talk of the agent with the player ended in an agreement: a deal, or work in its craft store."""
        if (work := self.crafts.agreed(link, player)) is not None:
            return work
        if (swap := self.souls.agreed(link, player)) is not None:
            self.deals[link.name] = (player, now + DEAL_S)
            self.places.pop(link.name, None)
            return swap
        talk = self.talks.get((link.name, player))
        if talk is None or talk.haggle.status != "agreed":
            return None
        h = talk.haggle
        self.deals[link.name] = (player, now + DEAL_S)
        del self.talks[(link.name, player)]
        self.places.pop(link.name, None)
        if talk.place is not None:
            self.places[link.name] = talk.place
        goods = [{"item_id": h.item_id, "count": h.count}]
        adena = [{"item_id": ADENA, "count": h.price * h.count}]
        give, take = (goods, adena) if h.sells else (adena, goods)
        return {"kind": "deal", "args": {"player": player, "give": give, "take": take,
                                         **({"wait_s": MEET_S, "town": talk.town} if talk.town else {}),
                                         **({"place": talk.place.beside} if talk.place is not None else {})},
                "why": f"agreed in the chat: {h.count} x {h.item_id} at {h.price}", "ttl": 600}

    # -- its own lines -------------------------------------------------------------

    def shout(self, link, now: float) -> str | None:
        """Now and then a WTS (or a trader's WTB) of the agent in the trade chat."""
        if not self.partner(link, now) and (shots := self._shots_ad(link, now)):
            return shots
        if not self.partner(link, now) and (asks := self._asks_for_shots(link, now)):
            return asks
        if not self.partner(link, now) and (work := self.crafts.shout(link, now)):
            return work
        if not link.status.get("party") and not self.partner(link, now) \
                and (asks := self.recipes.shout(link, str(self._market(link).get("town") or ""), now)):
            self.advertised[link.name] = ("wtb", str(self._market(link).get("town") or ""), now)
            self.named[link.name] = (self.recipes.asked[link.name], now)
            return asks
        if not link.status.get("party") and not self.partner(link, now) \
                and (asks := self.souls.shout(link, str(self._market(link).get("town") or ""), now)):
            if (item_id := self.souls.asked.get(link.name)) is not None:  # it buys: the haggling begins with the first whisper
                self.advertised[link.name], self.named[link.name] = ("wtb", str(self._market(link).get("town") or ""), now), (item_id, now)
            return asks
        due = self.shout_at.get(link.name)
        if due is None:
            self.shout_at[link.name] = now + self.rng.uniform(*SHOUT_EVERY_S) * self.rng.random()
            return None
        if now < due or self.partner(link, now):
            return None
        self.shout_at[link.name] = now + self.rng.uniform(*SHOUT_EVERY_S)
        market = self._market(link)
        town = str(market.get("town") or "")
        goods = [g for g in market.get("goods", []) if g.get("ask", 0) * g.get("count", 0) >= SHOUT_WORTH / 4]
        worth = sum(g["ask"] * g["count"] for g in goods)
        gear = [w for w in market.get("wants", []) if w.get("slot")]
        worth_way = max(worth, max((w["most"] for w in gear), default=0))
        if not town:  # out hunting: an ad names the town to meet in, or two who agreed never find each other
            if worth_way < TRIP_WORTH or link.status.get("party") or not link.status.get("position"):
                return None
            town = nearest_market(*link.status["position"][:2])[0]
        where = f", {town}"
        if gear and self.rng.random() < ASKS_FOR_GEAR:
            wish = self.rng.choice(gear[:3])
            self.advertised[link.name], self.named[link.name] = ("wtb", town, now), (int(wish["item_id"]), now)
            return self.rng.choice(SHOUT_BUY_ONE).format(names=wish["name"]) + where
        scrap = [w for w in market.get("wants", []) if w.get("scrap")]
        if scrap and self.rng.random() < ASKS_FOR_GEAR:
            self.advertised[link.name] = ("wtb", town, now)
            return self.rng.choice(SHOUT_SCRAP).format(grade=scrap[0]["scrap"]) + where
        crafts = [w for w in market.get("wants", []) if w.get("craft")]  # a crafter buys materials whatever it is like
        if crafts and self.rng.random() < ASKS_FOR_GEAR:
            return self._buys(link, crafts, town, now)
        if goods and worth >= SHOUT_WORTH:
            names = ", ".join(self._called(g) for g in goods[:3])
            self.advertised[link.name] = ("wts", town, now)
            return self.rng.choice(SHOUT_SELL).format(names=names) + where
        wants = [w for w in market.get("wants", []) if w.get("count", 0) >= 10]
        if wants and _traits(link).get("economy", 0.5) >= 0.8:
            return self._buys(link, wants, town, now)
        return None

    def _shots_ad(self, link, now: float) -> str | None:
        """
        Shots for sale in a town are told at once and by themselves: whoever is out of them goes where it heard of
        some. In the rehearsal of 2026-12-27 two of 52 ads named shots, both at the end, and 12 of 17 ways were in vain.
        """
        market = self._market(link)
        town = str(market.get("town") or "")
        told = self.shots_told.setdefault(link.name, {})
        counts = {int(g["item_id"]): int(g.get("count", 0)) for g in market.get("goods", [])}
        for item_id, (again, count) in list(told.items()):
            if counts.get(item_id, 0) < SHOTS_LEAST:  # sold out: the next ones are news, however many
                del told[item_id]
            else:
                told[item_id] = (again, min(count, counts[item_id]))
        if not town or not market.get("on_market"):  # it works out of the town yet: nobody would find it
            return None
        shots = [g for g in market.get("goods", []) if int(g["item_id"]) in GRADED_SHOTS and g.get("count", 0) >= SHOTS_LEAST]
        new = [g for g in shots if (last := told.get(int(g["item_id"]))) is None or now >= last[0]
               or g["count"] >= last[1] + SHOTS_MORE]
        if not new:
            return None
        for g in shots:
            told[int(g["item_id"])] = (now + self.rng.uniform(*SHOTS_EVERY_S), int(g["count"]))
        self.advertised[link.name] = ("wts", town, now)
        names = ", ".join(self._called(g) for g in sorted(shots, key=lambda g: -g["count"])[:3])
        return f"{self.rng.choice(SHOUT_SELL).format(names=names)}, {town}"

    def _asks_for_shots(self, link, now: float) -> str | None:
        """
        Who is out of the shots no merchant has asks for them in the trade chat; one of a party asks the party. 2026-12-28
        nobody did: 35 of 73 ended the hour without, and a crafter sat on 8763 of them.
        """
        item_id = int((link.status.get("supplies") or {}).get("asks_for") or 0)
        want = next((w for w in self._market(link).get("wants", []) if int(w["item_id"]) == item_id), None)
        if not item_id or want is None or link.status.get("party") or not link.status.get("position") \
                or now < self.shots_asked.get(link.name, 0.0):
            return None
        self.shots_asked[link.name] = now + self.rng.uniform(*SHOTS_EVERY_S)
        town = str(self._market(link).get("town") or "") or nearest_market(*link.status["position"][:2])[0]
        self.advertised[link.name] = ("wtb", town, now)
        return f"{self.rng.choice(SHOUT_BUY).format(names=self._called(want))}, {town}"

    @staticmethod
    def _called(entry: dict) -> str:
        item_id, name = int(entry["item_id"]), str(entry.get("name") or entry["item_id"])
        if item_id in crystal_names.STAGE_OF:
            return crystal_names.called(item_id)
        if item_id in GRADED_SHOTS:  # "B-grade" alone says nothing to anybody
            return UA_NAMES.get(item_id) or name
        if RECIPE.match(name):  # "D-Grade" alone says nothing either; "рецепт замша" is not that of High Grade Suede
            (product, percent), shot = recipe_product(name), item_of(recipe_product(name)[0], {})
            return "рецепт " + (shot in GRADED_SHOTS and UA_NAMES.get(shot) or product) + (f" {percent}%" if percent < 100 else "")
        return UA_NAMES.get(item_id) or name.split(":")[-1].strip()

    def asks_seller(self, link, now: float) -> tuple[str, str] | None:
        """
        It came for shots and found them in no store: who told of them in the chat is asked, one after the other. The seller and
        the whisper that begins the haggling.
        """
        missed = self._market(link).get("missed") or {}
        if not missed or self.partner(link, now) or link.status.get("party") or now - missed["at"] >= MISSED_S \
                or now < self._asked_seller_at.get(link.name, 0.0):
            return None
        for seller in missed["sellers"]:
            if now - self._asked_sellers.get((link.name, seller), -AD_S) < AD_S or self.active(link.name, seller, now) is not None:
                continue
            line = self.start(link, seller, "wts", int(missed["item_id"]), None, None, now, str(self._market(link).get("town") or ""))
            if line is None:  # it wants none any more
                return None
            self._asked_sellers[link.name, seller] = now
            self._asked_seller_at[link.name] = now + NEXT_SELLER_S
            return seller, line
        return None

    def news(self, link, now: float) -> tuple[str, str] | None:
        """The agent has a thing somebody asked for: the buyer and the whisper that begins the haggling."""
        if self.partner(link, now) or (found := self.recipes.news(
                link, now, lambda buyer: self.active(link.name, buyer, now) is not None)) is None:
            return None
        entry, line = found
        buyer = str(entry["for"])
        name, ask = self._called(entry), int(entry["ask"])
        self.talks[(link.name, buyer)] = Talk(link, buyer, Haggle(
            True, int(entry["item_id"]), name, 1, ask, int(entry["least"]), _traits(link), self.rng, float(entry.get("value") or 0)),
            now, str(entry.get("town") or ""))
        return buyer, line

    def _buys(self, link, wants: list[dict], town: str, now: float) -> str:
        names = ", ".join(self._called(w) for w in self.rng.sample(wants, min(3, len(wants))))
        self.advertised[link.name] = ("wtb", town, now)
        return f"{self.rng.choice(SHOUT_BUY).format(names=names)}, {town}"


def deal_words(result: dict, rng: random.Random) -> str | None:
    """What the agent says after a deal: thanks, or a warning about a cheat."""
    status = result.get("status")
    if status == "done":
        return rng.choice(("дякую, приємно мати справу", "дяк)", "+, дякую", "дякую, звертайся"))
    if status == "cheated":
        return rng.choice(("ти шо, недоклав. не піде", "так не чесно, скасовую", "кидалово, ні"))
    if status == "no_partner":
        return rng.choice(("ти де? не бачу тебе", "не дочекався, пиши як будеш поруч"))
    return None


__all__ = ["MarketTalk", "adena_text", "deal_words"]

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
from dataclasses import dataclass

from .haggle import Haggle, adena_text, parse_offer

ADENA = 57
#: a haggling without a word this long is over
TALK_S = 300.0
#: an agent's own WTS / WTB in the trade chat at most this often (and only with goods worth it)
SHOUT_EVERY_S = (900.0, 1800.0)
SHOUT_WORTH = 1000
#: honesty below this starts further from its price (up to INFLATE_MOST over the ask / under the bid)
SLY_BELOW, INFLATE_MOST = 0.35, 0.3
#: how players here call the common things (the datapack's names are English)
UA_NAMES = {1864: "стебла", 1865: "лак", 1866: "замша", 1867: "шкури", 1868: "нитки", 1869: "руда", 1870: "вугілля",
            1871: "деревне вугілля", 1872: "кістки", 1873: "срібло", 1880: "сталь", 1882: "шкіра", 1884: "мотузки",
            1463: "сс д", 2510: "спс д", 3948: "бспс д", 1835: "сс нг", 1458: "кристали д", 736: "соє"}
SHOUT_SELL = ("WTS {names}, пм", "продам {names}, пишіть", "WTS {names} недорого", "{names} - продам, пм")
SHOUT_BUY = ("WTB {names}, пм", "куплю {names}", "скупаю {names}, пишіть")


@dataclass
class Talk:
    """A haggling of one agent with one player."""

    agent: object  # the society's Link
    player: str
    haggle: Haggle
    last: float


def _traits(link) -> dict[str, float]:
    talker = link.talker
    names = ("agreeableness", "conscientiousness", "stability", "honesty", "economy")
    return {n: talker.trait(n) for n in names} if talker is not None else {}


def inflate(honesty: float, rng: random.Random) -> float:
    """How much further a sly persona starts (0 for an honest one)."""
    if honesty >= SLY_BELOW:
        return 0.0
    return INFLATE_MOST * (SLY_BELOW - honesty) / SLY_BELOW * rng.uniform(0.6, 1.0)


class MarketTalk:
    """The trade talk of all the society's agents."""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self.talks: dict[tuple[str, str], Talk] = {}
        self.shout_at: dict[str, float] = {}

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

    # -- hearing ----------------------------------------------------------------

    def offers(self, links, player: str, text: str, now: float) -> list[tuple[object, str]]:
        """
        A player's WTS / WTB line: for each item one of ``links`` has (or wants), the agent that answers and its first
        line. Agents already haggling with the player are left alone.
        """
        out = []
        for offer in parse_offer(text, self._names(links), self._values(links)):
            if offer.side is None or offer.item_id is None:
                continue
            key = "goods" if offer.side == "wtb" else "wants"
            for link in links:  # a new line of the player in the open is a new topic: older talks with it end
                if (link.name, player) in self.talks and not out:
                    del self.talks[(link.name, player)]
            able = [link for link in links if self._entry(link, key, offer.item_id) is not None
                    and self.active(link.name, player, now) is None and link not in [o[0] for o in out]]
            if not able:
                continue
            link = self.rng.choices(able, [0.2 + _traits(lk).get("economy", 0.5) for lk in able])[0]
            text_out = self.start(link, player, offer.side, offer.item_id, offer.count, offer.price, now)
            if text_out:
                out.append((link, text_out))
        return out

    def start(self, link, player: str, side: str, item_id: int, count: int | None, price: int | None,
              now: float) -> str | None:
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
            have = 0
            count = count or int(entry["count"])
        name = UA_NAMES.get(item_id) or str(entry.get("name") or item_id).split(":")[-1].strip()
        haggle = Haggle(sells, item_id, name, count, start, limit, traits, self.rng, float(entry.get("value") or 0),
                        have)
        self.talks[(link.name, player)] = Talk(link, player, haggle, now)
        if price is not None:
            answer = haggle.hear(str(price))
            if answer:
                return answer
        if not sells and price is None:
            return self.rng.choice(("почім {name}?", "скільки хочеш за {name}?", "почім?")).format(name=name)
        return haggle.opening()

    def whisper(self, link, player: str, text: str, now: float) -> str | None:
        """A whisper of the player to the agent: the haggling goes on, or a new trade line starts one."""
        talk = self.active(link.name, player, now)
        if talk is None:
            for offer in parse_offer(text, self._names([link]), self._values([link])):
                if offer.side and offer.item_id is not None:
                    return self.start(link, player, offer.side, offer.item_id, offer.count, offer.price, now)
            return None
        talk.last = now
        return talk.haggle.hear(text)

    def agreed(self, link, player: str) -> dict | None:
        """The deal command when the haggling of the agent with the player ended in an agreement."""
        talk = self.talks.get((link.name, player))
        if talk is None or talk.haggle.status != "agreed":
            return None
        h = talk.haggle
        del self.talks[(link.name, player)]
        goods = [{"item_id": h.item_id, "count": h.count}]
        adena = [{"item_id": ADENA, "count": h.price * h.count}]
        give, take = (goods, adena) if h.sells else (adena, goods)
        return {"kind": "deal", "args": {"player": player, "give": give, "take": take},
                "why": f"agreed in the chat: {h.count} x {h.item_id} at {h.price}", "ttl": 600}

    # -- its own lines -------------------------------------------------------------

    def shout(self, link, now: float) -> str | None:
        """Now and then a WTS (or a trader's WTB) of the agent in the trade chat."""
        due = self.shout_at.get(link.name)
        if due is None:
            self.shout_at[link.name] = now + self.rng.uniform(*SHOUT_EVERY_S) * self.rng.random()
            return None
        if now < due:
            return None
        self.shout_at[link.name] = now + self.rng.uniform(*SHOUT_EVERY_S)
        market = self._market(link)
        goods = [g for g in market.get("goods", []) if g.get("ask", 0) * g.get("count", 0) >= SHOUT_WORTH / 4]
        worth = sum(g["ask"] * g["count"] for g in goods)
        if goods and worth >= SHOUT_WORTH:
            names = ", ".join(UA_NAMES.get(int(g["item_id"])) or str(g["name"]).split(":")[-1].strip() for g in goods[:3])
            return self.rng.choice(SHOUT_SELL).format(names=names)
        wants = [w for w in market.get("wants", []) if w.get("count", 0) >= 10]
        if wants and _traits(link).get("economy", 0.5) >= 0.8:
            names = ", ".join(UA_NAMES.get(int(w["item_id"])) or str(w["name"]).split(":")[-1].strip()
                              for w in self.rng.sample(wants, min(3, len(wants))))
            return self.rng.choice(SHOUT_BUY).format(names=names)
        return None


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

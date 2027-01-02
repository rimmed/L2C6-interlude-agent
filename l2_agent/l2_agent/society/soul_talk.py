"""
The talk about soul crystals: who wants one for its weapon asks for it in the trade chat ("куплю синій SA кристал 5 за 120к, Giran"),
and who has one of another colour offers to swap ("міняю червоний SA кристал 5 на синій SA кристал 5, Giran"). Buying is haggled over
like anything else (:mod:`.market_talk`), a swap is agreed here: one line, one answer, one yes.

Read from the ``market`` block of the status: the ``wants`` marked ``soul``, the ``goods`` and the ``swaps``.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass

from ..soulcrystal import names
from .haggle import NO, adena_text, amount
from .router import skeleton

#: a player asks or offers this often at most (seconds); so long an offer to swap holds
ASK_EVERY_S, OFFER_S = (1500.0, 2700.0), 600.0
#: a swap may cost it so much of what it gets
LOSES = 0.12
ASK = ("куплю {name} за {price}, {town}", "WTB {name} {price}, пм, {town}", "шукаю {name}, дам {price}, {town}")
SWAP = ("міняю {give} на {take}{extra}, {town}", "обміняю {give} на {take}{extra}, пм, {town}")
TAKES = ("є {give}, міняю на твій {take}{extra}", "маю {give}, давай на твій {take}{extra}")
AGREES = ("ок, міняємось", "+, давай", "згода")
SORRY = ("вже не треба, сорі", "сорі, вже обміняв")
#: who adds the adena: the speaker, the other one
MINE, YOURS = " + {price} від мене", " + {price} від тебе"
_SWAP = re.compile(r"(?:\b(?:об|по)?мін[яі]\w*|\bобмін\w*|\bwtt\b|\bswap\b|\bменя\w*)", re.IGNORECASE)
_EXTRA = re.compile(r"(\d+(?:[.,]\d+)?)\s*(кк|kk|к|k|m|м)?\s*від (мене|тебе)", re.IGNORECASE)


@dataclass(frozen=True)
class Swap:
    """What a line offers: ``give`` of the speaker for ``take``; ``adena`` the speaker adds (under 0: the other)."""

    give: int
    take: int
    adena: int = 0


def parse(text: str) -> Swap | None:
    """The swap of a line: two crystals, the speaker's first ("є X, міняю на твій Y" as well)."""
    first = names.find(text) if _SWAP.search(text) else None
    second = names.find(text[first[1][1]:]) if first is not None else None
    if second is None or first[0] == second[0]:
        return None
    extra = _EXTRA.search(text)
    adena = amount(extra[1], extra[2]) * (1 if extra[3].lower() == "мене" else -1) if extra is not None else 0
    return Swap(first[0], second[0], adena)


def _extra(adena: int) -> str:
    return "" if not adena else (MINE if adena > 0 else YOURS).format(price=adena_text(abs(adena)))


class SoulTalk:
    """The crystal lines of all the society's agents."""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self._ask_at: dict[str, float] = {}
        #: agent -> the swap it told of, in which town, when
        self.offered: dict[str, tuple[Swap, str, float]] = {}
        #: (agent, player) -> the swap as the agent sees it, the town, when: it has said yes and waits for the other's
        self._waits: dict[tuple[str, str], tuple[Swap, str, float]] = {}
        #: (agent, player) -> what it has agreed on
        self._agreed: dict[tuple[str, str], tuple[Swap, str]] = {}
        #: agent -> the crystal it asked for last
        self.asked: dict[str, int] = {}

    @staticmethod
    def _market(link) -> dict:
        return link.status.get("market") or {}

    # -- its own lines ---------------------------------------------------------------------------------------------------

    def shout(self, link, town: str, now: float) -> str | None:
        """Now and then: the swap it would like, or the crystal it buys."""
        market = self._market(link)
        wants, swaps = [w for w in market.get("wants", []) if w.get("soul") and w.get("bid", 0) > 0], market.get("swaps") or []
        self.asked.pop(link.name, None)
        if not town or not wants and not swaps:
            return None
        due = self._ask_at.get(link.name)
        if due is None or now < due:
            if due is None:  # not all at once after the start
                self._ask_at[link.name] = now + ASK_EVERY_S[0] * self.rng.random()
            return None
        self._ask_at[link.name] = now + self.rng.uniform(*ASK_EVERY_S)
        if swaps and (not wants or self.rng.random() < 0.6):
            s = self.rng.choice(swaps)
            swap = Swap(int(s["give"]), int(s["take"]), -int(s.get("adena") or 0))
            self.offered[link.name] = swap, town, now
            return self.rng.choice(SWAP).format(give=names.called(swap.give), take=names.called(swap.take), extra=_extra(swap.adena), town=town)
        want = wants[0]
        self.asked[link.name] = int(want["item_id"])
        return self.rng.choice(ASK).format(name=names.called(want["item_id"]), price=adena_text(want["bid"]), town=town)

    # -- hearing ---------------------------------------------------------------------------------------------------------

    def _takes(self, link, heard: Swap) -> bool:
        """Whether the agent swaps: it has a spare one of what the other wants and is after what he gives."""
        market = self._market(link)
        values = {int(e["item_id"]): float(e.get("value") or 0) for e in [*market.get("goods", []), *market.get("wants", [])]}
        values |= {int(s["take"]): float(s.get("value") or 0) for s in market.get("swaps") or []}
        after = {int(w["item_id"]) for w in market.get("wants", []) if w.get("soul")} | {int(s["take"]) for s in market.get("swaps") or []}
        if heard.give not in after or not any(int(g["item_id"]) == heard.take for g in market.get("goods", [])):
            return False
        gets, gives = values.get(heard.give, 0.0), values.get(heard.take, 0.0)
        return gets + heard.adena - gives >= -LOSES * gets and -heard.adena <= int(link.status.get("adena") or 0)

    def offers(self, links, player: str, text: str, town: str, now: float) -> list[tuple[object, str]] | None:
        """A line in the open: the agent that takes the swap and its whisper; ``None``: the line is about no swap."""
        heard = parse(text)
        if heard is None:
            return None
        able = [link for link in links if self._takes(link, heard)]
        if not able:
            return []
        link = self.rng.choice(able)
        mine = Swap(heard.take, heard.give, -heard.adena)
        self._waits[link.name, player] = mine, town, now
        return [(link, self.rng.choice(TAKES).format(give=names.called(mine.give), take=names.called(mine.take), extra=_extra(mine.adena)))]

    def concerns(self, link, player: str, text: str, now: float) -> bool:
        return self._waiting(link.name, player, now) is not None or parse(text) is not None

    def _waiting(self, agent: str, player: str, now: float) -> tuple[Swap, str] | None:
        swap, town, at = self._waits.get((agent, player), (None, "", -1e9))
        return (swap, town) if swap is not None and now - at < OFFER_S else None

    def whisper(self, link, player: str, text: str, now: float) -> str | None:
        """An answer to its offer, or the yes to its answer; ``None``: it is about no swap."""
        waiting, heard = self._waiting(link.name, player, now), parse(text)
        if waiting is not None and heard is None:
            del self._waits[link.name, player]
            if re.search(NO, skeleton(text)) or not self._has(link, waiting[0].give):
                return ""
            if re.search(r"^(ok\w*|\+|davai|zhoda|zodna|zhoden\w*|tak|da|go|minai\w*|minau|aha|yes)\b|^\+", skeleton(text)):
                self._agreed[link.name, player] = waiting
                return self.rng.choice(("йду", "ок, йду", "+"))
            return None
        if heard is None:
            return None
        offered, town, at = self.offered.get(link.name, (None, "", -1e9))
        if offered is not None and now - at < OFFER_S and (heard.give, heard.take) == (offered.take, offered.give) and -heard.adena == offered.adena:
            if not self._has(link, offered.give):
                return self.rng.choice(SORRY)
            del self.offered[link.name]
            self._agreed[link.name, player] = offered, town
            return self.rng.choice(AGREES)
        if self._takes(link, heard):
            self._agreed[link.name, player] = Swap(heard.take, heard.give, -heard.adena), str(self._market(link).get("town") or "")
            return self.rng.choice(AGREES)
        return self.rng.choice(SORRY)

    def _has(self, link, item_id: int) -> bool:
        return any(int(g["item_id"]) == item_id for g in self._market(link).get("goods", []))

    def agreed(self, link, player: str) -> dict | None:
        """The command when a swap was agreed on."""
        found = self._agreed.pop((link.name, player), None)
        if found is None:
            return None
        swap, town = found
        give, take = [{"item_id": swap.give, "count": 1}], [{"item_id": swap.take, "count": 1}]
        if swap.adena:
            (give if swap.adena > 0 else take).append({"item_id": 57, "count": abs(swap.adena)})
        return {"kind": "deal", "args": {"player": player, "give": give, "take": take, **({"wait_s": 420, "town": town} if town else {})},
                "why": f"a swap agreed in the chat: {swap.give} for {swap.take}", "ttl": 600}


__all__ = ["SoulTalk"]

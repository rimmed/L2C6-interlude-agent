"""
The talk about recipes: a crafter asks for one it lacks in the trade chat, with its price ("куплю рецепт сс д за 9к, Dion"),
and who got one later whispers to who asked ("вибив рецепт сс д, продам за 9к. ще треба?"). The haggling after that is the
market talk's (:mod:`.market_talk`).

Read from the ``market`` block of the status: the ``wants`` marked ``recipe`` and the ``goods`` with a buyer (``for``).
"""

from __future__ import annotations

import random

from .haggle import adena_text

#: a crafter asks this often at most (seconds), and offers a thing to the same buyer again only after so long
ASK_EVERY_S, TOLD_S = (1500.0, 2700.0), 6 * 3600.0

ASK = ("куплю {name} за {price}, {town}", "куплю {name} за {price}. виб'єш - пиши, {town}", "WTB {name} {price}, пм, {town}")
NEWS = ("вибив {name}, продам за {price}. ще треба?", "продам {name} за {price}, ти шукав", "є {name}, продам за {price}, береш?")


class RecipeTalk:
    """The recipe lines of all the society's agents; ``called``: how a player calls the thing of a market entry."""

    def __init__(self, called, rng: random.Random | None = None):
        self.called = called
        self.rng = rng or random.Random()
        self._ask_at: dict[str, float] = {}
        #: agent -> the recipe it asked for last
        self.asked: dict[str, int] = {}
        #: (agent, buyer, item id) -> when it told
        self._told: dict[tuple[str, str, int], float] = {}

    def shout(self, link, town: str, now: float) -> str | None:
        """Now and then the recipe it wants most, by the price it pays."""
        wants = [w for w in (link.status.get("market") or {}).get("wants", []) if w.get("recipe") and w.get("bid", 0) > 0]
        if not wants or not town:
            return None
        due = self._ask_at.get(link.name)
        if due is None or now < due:
            if due is None:  # not all at once after the start
                self._ask_at[link.name] = now + ASK_EVERY_S[0] * self.rng.random()
            return None
        self._ask_at[link.name] = now + self.rng.uniform(*ASK_EVERY_S)
        want = self.rng.choices(wants, [w["bid"] for w in wants])[0]
        self.asked[link.name] = int(want["item_id"])
        return self.rng.choice(ASK).format(name=self.called(want), price=adena_text(want["bid"]), town=town)

    def news(self, link, now: float, busy=lambda _buyer: False) -> tuple[dict, str] | None:
        """
        It has what somebody asked for: the entry of its goods and the line to its buyer (``for``).
        ``busy``: whether it haggles with that one already, about whatever.
        """
        for entry in (link.status.get("market") or {}).get("goods", []):
            buyer = str(entry.get("for") or "")
            key = (link.name, buyer, int(entry["item_id"]))
            if buyer and not busy(buyer) and now - self._told.get(key, -TOLD_S) >= TOLD_S:
                self._told[key] = now
                return entry, self.rng.choice(NEWS).format(name=self.called(entry), price=adena_text(entry["ask"]))
        return None

"""
Shots for the others of the party. No merchant has them, so one goes to the players' market and brings them for all: what
the others asked for in the party chat (:mod:`.supplies`) is bought beside its own, and handed over in the trade window
when it is back. It outlives the mode of play, which is another one after the trip.

2026-12-28, an hour without shots at the merchants: 70 % of the time without them was in parties.
"""

from __future__ import annotations

import time

from .supplies import ASK, ITEMS

#: a request in the chat is remembered so long, by who asked and by who would bring some
ASKED_S = 1800.0
#: pieces for each who asked: 20-40 minutes of a fighter
FOR_EACH = 800
#: ... and at least so many are handed over at once
LEAST = 50


class PartyErrand:
    """What the others of the party asked for, and what was bought for them."""

    def __init__(self, session):
        self.session = session
        self._heard_at = time.time()
        #: who asked -> (item, when)
        self.asked: dict[str, tuple[int, float]] = {}
        #: item -> pieces bought for the others and not handed over yet
        self.bought: dict[int, int] = {}
        #: its own last request: (item, when)
        self.own: tuple[int, float] = (0, 0.0)

    def listen(self, now: float) -> None:
        for line in list(getattr(self.session, "chat", ())):
            if line["time"] <= self._heard_at:
                continue
            self._heard_at = line["time"]
            ask = ASK.search(str(line["text"])) if line["channel"] == "party" and not line["own"] else None
            if ask:
                self.asked[str(line["name"])] = ITEMS[ask[1]], line["time"]
        self.asked = {who: (item, at) for who, (item, at) in self.asked.items() if now - at < ASKED_S}

    def _members(self) -> set[str]:
        party = self.session.party
        return {str(m.get("name") or "") for m in party.members.values()} if party is not None else set()

    def wanted(self, now: float) -> dict[int, int]:
        """What to buy for those of the party who asked: item id -> pieces."""
        self.listen(now)
        out: dict[int, int] = {}
        for who, (item, _) in self.asked.items():
            if who in self._members():
                out[item] = out.get(item, 0) + FOR_EACH
        return {item: n - self.bought.get(item, 0) for item, n in out.items() if n > self.bought.get(item, 0)}

    def got(self, item: int, count: int) -> None:
        if count > 0:
            self.bought[item] = self.bought.get(item, 0) + count

    def gift(self, near: set[str], now: float) -> tuple[str, int, int] | None:
        """(who, item, pieces) to hand over next to one of ``near``; ``None``: nothing, or none of them asked."""
        self.listen(now)
        for item, left in list(self.bought.items()):
            left = min(left, self.session.item_count(item))
            waiting = [who for who, (i, _) in self.asked.items() if i == item]
            here = next((who for who in waiting if who in near), None)
            if left < LEAST:
                del self.bought[item]
            elif here is not None:
                count = left // len(waiting)
                del self.asked[here]
                self.bought[item] = left - count
                return here, item, count
        return None

"""In which market town a thing was seen or offered for sale by players, and where a look for it was in vain."""

from __future__ import annotations

from .places import MARKETS

#: so many towns, the nearest ones, are in reach for a look at the stores
LOOKED_IN = 4
#: so near to its square it stands in a town
HERE = 5000.0

#: a store seen or an offer heard this long ago says little about now (who has shots tells of them every 10-20 minutes;
#: 2026-12-27 three went to Gludio for some sold out long ago); a town without it is left alone as long
SOLD_S, EMPTY_S = 1800.0, 2700.0
#: how long news of a thing brings a player to a town: at first, and at least. Each trip that comes too late halves it, one
#: that finds the thing doubles it, up to ``SOLD_S``. 2026-12-31: a store with shots of grade D was empty after a minute,
#: its news held for half an hour: 2291 of 2339 trips in vain, 71 hours of the agents
TRUST_S, TRUST_LEAST_S = 600.0, 120.0
#: who told of it this long ago may still have some
HEARD_S = 900.0


class WhereSold:
    """The memory of one player for one session."""

    def __init__(self):
        self._sold: dict[tuple[int, str], float] = {}
        self._empty: dict[tuple[int, str], float] = {}
        #: (item id, seller) -> when it was heard to sell it
        self._sellers: dict[tuple[int, str], float] = {}
        #: item id -> how long news of it is good for, as this player has found
        self._trust: dict[int, float] = {}

    def seen(self, item_id: int, town: str, now: float, seller: str = "") -> None:
        if seller:
            self._sellers[item_id, seller] = now
        if town in MARKETS:
            self._sold[item_id, town] = max(now, self._sold.get((item_id, town), 0.0))

    def in_vain(self, item_id: int, town: str, now: float) -> None:
        if self._sold.get((item_id, town), 0.0) > self._empty.get((item_id, town), 0.0):  # it had come for the news
            self._trust[item_id] = max(self.trust(item_id) / 2, TRUST_LEAST_S)
        self._empty[item_id, town] = now

    def found(self, item_id: int) -> None:
        """The trip for it was worth the way."""
        self._trust[item_id] = min(self.trust(item_id) * 2, SOLD_S)

    def trust(self, item_id: int) -> float:
        """Seconds that news of it is good for."""
        return self._trust.get(item_id, TRUST_S)

    def known(self, item_id: int, now: float) -> list[str]:
        """The towns it is sold in as far as the player knows, the latest news first."""
        towns = [(at, town) for (i, town), at in self._sold.items()
                 if i == item_id and now - at < self.trust(item_id) and at > self._empty.get((i, town), 0.0)]
        return [town for _, town in sorted(towns, reverse=True)]

    def sellers(self, item_id: int, now: float) -> set[str]:
        """The players that sell it as far as the player knows."""
        return {name for (i, name), at in self._sellers.items() if i == item_id and now - at < SOLD_S}

    def heard(self, item_id: int, now: float) -> list[str]:
        """Who told of it or sold it of late, the latest first."""
        found = [(at, name) for (i, name), at in self._sellers.items() if i == item_id and now - at < HEARD_S]
        return [name for _, name in sorted(found, reverse=True)]

    def pick(self, item_id: int, x: float, y: float, now: float) -> str:
        """
        The town to look for it in: the nearest it is known to be sold in; without news the one it stands in, once in a
        while, and ``""`` elsewhere: nobody travels from market to market on the off chance. 2026-12-30: with shadow weapons
        in hand 172 of 250 agents made 394 trips for shots of grade D in 85 minutes, 325 of them without any news, and
        bought 6 times; their parties waited and killed a third less.
        """
        known = self.known(item_id, now)
        if known:
            return min(known, key=lambda town: MARKETS[town].distance(x, y))
        return next((town for town, square in MARKETS.items() if square.distance(x, y) <= HERE
                     and now - self._empty.get((item_id, town), -EMPTY_S) >= EMPTY_S), "")

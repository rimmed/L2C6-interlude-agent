"""In which market town a thing was seen or offered for sale by players, and where a look for it was in vain."""

from __future__ import annotations

from .places import MARKETS

#: without any news of the thing it is looked for in so many towns, the nearest ones
LOOKED_IN = 4

#: a store seen or an offer heard this long ago says little about now (who has shots tells of them every 10-20 minutes;
#: 2026-12-27 three went to Gludio for some sold out long ago); a town without it is left alone as long
SOLD_S, EMPTY_S = 1800.0, 2700.0


class WhereSold:
    """The memory of one player for one session."""

    def __init__(self):
        self._sold: dict[tuple[int, str], float] = {}
        self._empty: dict[tuple[int, str], float] = {}
        #: (item id, seller) -> when it was heard to sell it
        self._sellers: dict[tuple[int, str], float] = {}

    def seen(self, item_id: int, town: str, now: float, seller: str = "") -> None:
        if seller:
            self._sellers[item_id, seller] = now
        if town in MARKETS:
            self._sold[item_id, town] = max(now, self._sold.get((item_id, town), 0.0))

    def in_vain(self, item_id: int, town: str, now: float) -> None:
        self._empty[item_id, town] = now

    def known(self, item_id: int, now: float) -> list[str]:
        """The towns it is sold in as far as the player knows, the latest news first."""
        towns = [(at, town) for (i, town), at in self._sold.items()
                 if i == item_id and now - at < SOLD_S and at > self._empty.get((i, town), 0.0)]
        return [town for _, town in sorted(towns, reverse=True)]

    def sellers(self, item_id: int, now: float) -> set[str]:
        """The players that sell it as far as the player knows."""
        return {name for (i, name), at in self._sellers.items() if i == item_id and now - at < SOLD_S}

    def pick(self, item_id: int, x: float, y: float, now: float) -> str:
        """
        The town to look for it in: the nearest it is known to be sold in, else the nearest one that was not looked at
        of late; ``""``: it was in all of them in vain, until somebody offers it.
        """
        known = self.known(item_id, now)
        if known:
            return min(known, key=lambda town: MARKETS[town].distance(x, y))
        near = sorted(MARKETS, key=lambda town: MARKETS[town].distance(x, y))[:LOOKED_IN]
        left = [town for town in near if now - self._empty.get((item_id, town), -EMPTY_S) >= EMPTY_S]
        return left[0] if left else ""

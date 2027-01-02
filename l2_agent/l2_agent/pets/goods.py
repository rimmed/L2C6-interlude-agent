"""What the Fairy Stone of "Little Wing" is made of, as the market asks for it: no merchant has coal, charcoal or silver nuggets."""

from __future__ import annotations

import math
from collections.abc import Callable

from .quests import STONE_GOODS, PetQuests

#: it pays so much over the value of a thing it needs only a few of, and no more than this share of its adena for them
OVER_WORTH, SPENDS = 1.5, 0.05


class PetGoods:
    """
    ``wanted``: whether the player is after a hatchling. ``value``: what a thing is worth between players. ``merchant``: whether
    one near by has it: then it is no matter for the market.
    """

    def __init__(self, quests: PetQuests, wanted: Callable[[], bool], value: Callable[[int], float],
                 merchant: Callable[[int], bool]):
        self.quests = quests
        self.wanted = wanted
        self.value = value
        self.merchant = merchant

    def _lacks(self) -> dict[int, int]:
        return self.quests.lacks() if self.wanted() else {}

    def keeps(self) -> dict[int, int]:
        """Item id -> how many of the bag are not for sale."""
        return dict(STONE_GOODS) if self.wanted() and self.quests.needs_goods() else {}

    def wants(self) -> dict[int, tuple[int, int]]:
        """Item id -> (how many, the most it pays for one)."""
        out, purse = {}, self.quests.session.adena * SPENDS
        for item, count in self._lacks().items():
            most = math.ceil(self.value(item) * OVER_WORTH)
            if not self.merchant(item) and 0 < count * most <= purse:
                out[item] = (count, most)
                purse -= count * most
        return out

    def hopes(self) -> dict[int, int]:
        """Item id -> what one is worth to it on a hunt."""
        return {i: math.ceil(self.value(i) * OVER_WORTH) for i in self._lacks()}


__all__ = ["PetGoods"]

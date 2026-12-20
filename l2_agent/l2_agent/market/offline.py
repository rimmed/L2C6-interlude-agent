"""
The offline store (stage 3 of the plan): put up a store and leave the game so that it stays (the server keeps it:
``OfflineTradeEnable``, ``RestoreOffliners``), come back later for the adena and new goods.

Not done yet: the class only marks the place in the package.
"""

from __future__ import annotations


class OfflineShop:
    """Stage 3."""

    def __init__(self, shop):
        self.shop = shop

    def leave(self) -> bool:
        raise NotImplementedError("the offline store is stage 3 of the plan")

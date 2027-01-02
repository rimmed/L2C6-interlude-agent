"""
The enchant scrolls of the Merchant of Mammon: which one to buy, what to save Ancient Adena for, and whether the Blank Scrolls of
quest 385 (catacombs and necropolises) are kept for him or sold.
"""

from __future__ import annotations

from collections.abc import Callable

#: what he asks (multisell 311132501): Ancient Adena, Blank Scrolls; the weapon and the armor scrolls of D, C, B, A
PRICES = {956: (6000, 12), 952: (15000, 30), 948: (80000, 160), 730: (240000, 480),
          955: (50000, 100), 951: (110000, 220), 947: (500000, 1000)}
ANCIENT_ADENA, BLANK_SCROLL = 5575, 5965
#: further than this from the price (times what it has) nobody saves for
IN_REACH = 4.0


class MammonWish:
    """
    ``worth``: item id -> what the next one is worth to the character (:meth:`.sources.ScrollSources.item_worth`). Ancient
    Adena changes one to one into adena, so a scroll is bought for what it is worth over that and over the Blank Scrolls.
    """

    def __init__(self, session, worth: Callable[[int], float]):
        self.session = session
        self.worth = worth

    def net(self, item_id: int) -> float:
        """What the scroll brings over its price."""
        aa, blanks = PRICES[item_id]
        return self.worth(item_id) - aa - blanks * 0.5 * self.session.knowledge.item_price(BLANK_SCROLL)

    def _liked(self) -> list[int]:
        """Those worth their price, the best first."""
        return sorted((i for i in PRICES if self.net(i) > 0), key=lambda i: -self.net(i))

    def affords(self, item_id: int) -> bool:
        aa, blanks = PRICES[item_id]
        return self.session.item_count(ANCIENT_ADENA) >= aa and self.session.item_count(BLANK_SCROLL) >= blanks

    def buys(self) -> list[int]:
        """What it would buy of him now, the best first."""
        return [i for i in self._liked() if self.affords(i)]

    def saves(self) -> int:
        """The Ancient Adena it does not change: the price of what it has the Blank Scrolls and a hope of the rest for."""
        have, blanks = self.session.item_count(ANCIENT_ADENA), self.session.item_count(BLANK_SCROLL)
        return max((aa for i in self._liked() for aa, need in (PRICES[i],)
                    if blanks and aa <= IN_REACH * max(have, 1) and need <= IN_REACH * blanks), default=0)

    # -- as the other wishes -----------------------------------------------------------------------------------------

    def keeps(self) -> dict[int, int]:
        """The Blank Scrolls stay while there is a scroll to get for them; else they are goods for who wants them."""
        have = self.session.item_count(BLANK_SCROLL)
        most = max((PRICES[i][1] for i in self._liked()), default=0)
        return {BLANK_SCROLL: min(have, most)} if have and most else {}

    def wants(self) -> dict[int, tuple[int, int]]:
        """Blank Scrolls of others, by who has the Ancient Adena for a scroll already."""
        have = self.session.item_count(BLANK_SCROLL)
        for item_id in self._liked():
            aa, blanks = PRICES[item_id]
            lacks = blanks - have
            if lacks > 0 and self.session.item_count(ANCIENT_ADENA) >= aa:
                price = self.session.knowledge.item_price(BLANK_SCROLL)
                most = int(min(price, price * 0.5 + self.net(item_id) / blanks, self.session.adena * 0.2 / lacks))
                if most > 0.5 * price:
                    return {BLANK_SCROLL: (lacks, most)}
        return {}

    def hopes(self) -> dict[int, int]:
        """Where the Blank Scrolls drop the Seven Signs lead it, no wish for a ground."""
        return {}

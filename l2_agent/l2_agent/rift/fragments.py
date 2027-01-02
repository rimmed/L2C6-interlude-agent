"""
The Dimensional Fragments of one character: what a trip into the Rift costs each member. They come of quest 634 in the
necropolises and catacombs, and players may trade them: who wants to go gathers or buys them, who does not sells its own.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from l2_client import packets

from ..knowledge import Point
from .book import FRAGMENT, RiftBook, Tier

log = logging.getLogger(__name__)

#: "In Search of Fragments of Dimension", of any Dimension Keeper; one of them stands in each dungeon
QUEST, KEEPERS, LEAST_LEVEL = 634, range(31494, 31508), 20
#: a keeper this far from where one comes in is of another dungeon
SAME_DUNGEON = 8000.0
#: who likes the Rift keeps enough for so many trips and sells the rest; who buys wants them for one
KEEPS_TRIPS, SPENDS = 3, 0.15
#: what one is worth, adena for each level: a minute of a hunt gives about one beside the experience (an estimate)
WORTH_PER_LEVEL = 16
#: what it pays over that at the most
OVER_WORTH = 1.2


class FragmentStock:
    """``wanted``: whether the player would like to go. Its ``keeps`` and ``wants`` are what the market asks."""

    def __init__(self, session, book: RiftBook, wanted: Callable[[], bool]):
        self.session = session
        self.book = book
        self.wanted = wanted

    @property
    def have(self) -> int:
        return self.session.item_count(FRAGMENT)

    def tier(self) -> Tier | None:
        """The part of the Rift it gathers for: the one of its level, or the next one."""
        level = self.session.char.level
        return next((t for t in self.book.tiers if level <= t.levels[1]), None) if level >= LEAST_LEVEL else None

    def lacking(self) -> int:
        """How many it is short of for the next trip."""
        tier = self.tier()
        return max(tier.fragments - self.have, 0) if tier is not None else 0

    def worth(self) -> float:
        """What it reckons one to be worth, as no merchant deals in them."""
        return float(WORTH_PER_LEVEL * self.session.char.level)

    # -- for the market ---------------------------------------------------------------------------------------------------

    def keeps(self) -> dict[int, int]:
        """Item id -> how many of the bag are not for sale."""
        tier = self.tier()
        return {FRAGMENT: tier.fragments * KEEPS_TRIPS if tier is not None and self.wanted() else 0}

    def wants(self) -> dict[int, tuple[int, int]]:
        """Item id -> (how many, the most it pays for one): once it is old enough to go and likes to."""
        lacking, tier = self.lacking(), self.tier()
        if not lacking or self.session.char.level < tier.levels[0] or not self.wanted():
            return {}
        purse = self.session.adena * SPENDS
        count = min(lacking, int(purse // max(self.worth(), 1.0)))
        return {FRAGMENT: (count, int(self.worth() * OVER_WORTH))} if count else {}

    # -- the quest ----------------------------------------------------------------------------------------------------------

    def pull(self) -> float:
        """What the fragments add to the wish to hunt in a dungeon."""
        return 0.15 if self.lacking() and self.wanted() else 0.0

    def take_quest(self, traveller, talker, inside: Point) -> bool:
        """In a dungeon, near the place one comes in at: the quest of its Dimension Keeper; it never ends."""
        s = self.session
        if QUEST in s.quests or s.char.level < LEAST_LEVEL:
            return QUEST in s.quests
        spots = {n: p for n in KEEPERS if (p := s.knowledge.nearest_spawn(n, inside.x, inside.y)) is not None}
        near = min(spots, key=lambda n: spots[n].distance(inside.x, inside.y), default=None)
        if near is None or spots[near].distance(inside.x, inside.y) > SAME_DUNGEON:
            return False
        page = traveller.visit(near, by_foot=True)
        for link in (r"^Script$", r"Q00634_\w+$", r"Q00634_\w+ 02\.htm$"):
            if (found := talker.choose(page, link)) is not None:  # the list of quests comes only with more than one
                page = talker.follow(found) or page
        asked = time.time()
        s.send(packets.build_request_quest_list())
        s.wait_until(lambda: s.quests_at >= asked and QUEST in s.quests, 3.0)
        log.info("The quest of the fragments: %s", "taken" if QUEST in s.quests else "not taken")
        return QUEST in s.quests


__all__ = ["FragmentStock"]

"""
Which pet a player goes for: what it likes (:class:`.taste.PetTaste`), how far off it is, what it has already. And by which egg it
gets the hatchling it likes, as the egg sets the odds only.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .book import PetBook
from .control import PetControl
from .quests import BIG_ADVENTURE, EGGS, FLUTES, GET_A_PET, LITTLE_WING, WOLF_COLLAR, Egg
from .taste import HATCHLINGS, WOLF, PetTaste

#: its quest asks for this level
LEVELS = {WOLF: 15, **dict.fromkeys(HATCHLINGS, 35)}
#: a strider comes of a hatchling of this level, for a player of that level
STRIDER_FROM, RIDER_FROM = 55, 45
#: a hatchling liked so much less than the best of its kind is not the one it wanted, as long as it has hardly grown; of so many
#: it puts up with the last
UNLOVED, ATTACHED, TRIES = 0.3, 3, 3
#: each level to wait for it takes this off; each one past what the wolf suits as well, for it begins at level 15
WAIT, OUTGROWN, SUITS_TO = 0.012, 0.012, 22
#: another pet beside the one it has is this much less tempting
SECOND = 0.25
#: adena for so many hours of food are to be there before it gets a mouth to feed, in a fight for this part of the time
FOOD_H, FIGHTS = 5.0, 0.6


@dataclass(frozen=True)
class Pick:
    """What it would go for: the kind, its quest, and how much it likes it."""

    sort: str
    quest: int
    likes: float


class PetChoice:
    """One character's choice. ``price``: what a merchant takes for a thing; ``hard``: whether the way to an NPC is too hard yet."""

    def __init__(self, session, taste: PetTaste, book: PetBook | None = None, price: Callable[[int], float] = lambda item: 0.0,
                 hard: Callable[[int], bool] = lambda npc: False):
        self.session = session
        self.taste = taste
        self.book = book or PetControl.of(session).book
        self.price = price
        self.hard = hard

    def owns(self) -> tuple[bool, bool]:
        """Whether it has a wolf, and a hatchling it likes or what became of one."""
        own = [i for i in self.session.char.items if self.book.called_by(i["item_id"]) is not None]
        dragons = [i for i in own if i["item_id"] != WOLF_COLLAR]
        return len(dragons) < len(own), len(dragons) >= TRIES or not all(map(self.unloved, dragons))

    def unloved(self, flute: dict) -> bool:
        """A hatchling it got by the odds of the egg and would give away for another."""
        sort, likes = FLUTES.get(flute["item_id"]), self.taste.likes
        return sort is not None and int(flute.get("enchant") or 0) <= LEVELS[sort] + ATTACHED \
            and max(map(likes, HATCHLINGS)) - likes(sort) >= UNLOVED

    def best(self) -> Pick | None:
        """What it likes best of all it has not got, now or when it has grown; ``None``: it has what it wants."""
        level, (wolf, dragon) = self.session.char.level, self.owns()
        if dragon:
            return self._strider(level)
        sorts = HATCHLINGS if wolf else (WOLF, *HATCHLINGS)
        return max((Pick(s, GET_A_PET if s == WOLF else LITTLE_WING, self._likes(s, level) - SECOND * wolf) for s in sorts),
                   key=lambda p: p.likes)

    def _strider(self, level: int) -> Pick | None:
        """What a grown hatchling may become; Cronos takes nobody with two flutes in the bag."""
        flutes = [i for i in self.session.char.items if i["item_id"] in FLUTES]
        if level < RIDER_FROM or len(flutes) != 1 or int(flutes[0].get("enchant") or 0) < STRIDER_FROM:
            return None
        return Pick(FLUTES[flutes[0]["item_id"]], BIG_ADVENTURE, self.taste.rides())

    def _likes(self, sort: str, level: int) -> float:
        late = OUTGROWN * max(level - SUITS_TO, 0) if sort == WOLF else 0.0
        return self.taste.likes(sort) - WAIT * max(LEVELS[sort] - level, 0) - late

    def egg(self) -> Egg:
        """The one whose hatchlings it likes best on the average, of the mothers it can reach."""
        likes = {sort: self.taste.likes(sort) for sort in HATCHLINGS}
        able = [e for e in EGGS if not self.hard(e.mother)] or EGGS
        return max(able, key=lambda e: sum(e.chance(s) * (likes[s] - 0.5) for s in HATCHLINGS))

    def feeds(self, pick: Pick) -> bool:
        """Whether it has the adena to feed it for a while."""
        item = WOLF_COLLAR if pick.sort == WOLF else 3500 + HATCHLINGS.index(pick.sort)
        kind = self.book.called_by(item)
        if kind is None:
            return False  # the knowledge service is late
        hungry = self.book.food_an_hour(kind, kind.first_level, FIGHTS) * FOOD_H
        food = kind.foods[0]
        return self.session.adena >= hungry / max(self.book.fills(food), 1) * self.price(food)


__all__ = ["LEVELS", "Pick", "PetChoice"]

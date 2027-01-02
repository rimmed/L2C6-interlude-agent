"""
The food of a pet: how much its owner carries for it, how much of that lies in the pet's own bag. It eats by itself under 55 % of its
food, out of its own bag alone, and hits at half its speed until it has; at nothing it obeys no more and may leave for good.
"""

from __future__ import annotations

from math import ceil

from .book import PetKind
from .control import PetControl

#: hours of food a careless and a careful owner carries; half of the time is a fight
HOURS, FIGHTS = (0.5, 3.0), 0.5
#: bought again under this share of it; the pet gets its part when it has less than this share of it
SHORT, PASS_ON = 0.4, 0.25
#: the part that lies in the pet's bag: a rider's mount eats out of its owner's
ITS_PART = 0.6
#: a pet that is sent back must still have so much, and one without food is, under this
FED_LEAST, FED_LOW = 42.0, 60.0


class Feeding:
    """Sees to the food of the pet of one character. ``care``: the conscientiousness of its owner."""

    def __init__(self, control: PetControl, care: float = 0.5):
        self.control = control
        self.care = care

    def pieces(self, kind: PetKind, level: int, food: int | None = None) -> int:
        """How many pieces its owner wants to have on a way out."""
        hours = HOURS[0] + (HOURS[1] - HOURS[0]) * self.care
        fills = self.control.book.fills(food or kind.foods[0]) or 1
        return ceil(self.control.book.food_an_hour(kind, level, FIGHTS) * hours / fills)

    def owners(self, kind: PetKind) -> int:
        """How many pieces lie in the bag of its owner."""
        return sum(self.control.session.item_count(f) for f in kind.foods)

    def left(self, kind: PetKind) -> int:
        """... and with those the pet has."""
        return self.owners(kind) + (sum(map(self.control.bag.count, kind.foods)) if self.control.kind == kind else 0)

    def short(self, kind: PetKind, level: int) -> int:
        """How many are to be bought, 0: there is enough for now."""
        full, left = self.pieces(kind, level), self.left(kind)
        return full - left if left < full * SHORT else 0

    def tick(self) -> bool:
        """In a calm moment: food into its bag, a starved one is made to eat. ``True``: there was something to do."""
        control, kind = self.control, self.control.kind
        if kind is None:
            return False
        bag = control.bag
        lies = next((f for f in kind.foods if bag.count(f)), None)
        if control.fed == 0.0 and lies is not None:  # it does not eat by itself any more
            control.use(lies)
            return True
        part = max(ceil(self.pieces(kind, control.pet.get("level", 1)) * ITS_PART), 1)
        have = sum(map(bag.count, kind.foods))
        food = next((f for f in kind.foods if control.session.item_count(f)), None)
        if food is None or have >= max(part * PASS_ON, 1):
            return False
        control.give(food, part - have)
        return True

    def goes_hungry(self) -> bool:
        """Nobody has anything for it: into its collar while it can still be sent there."""
        control, kind = self.control, self.control.kind
        return kind is not None and not self.left(kind) and control.fed is not None and FED_LEAST <= control.fed < FED_LOW

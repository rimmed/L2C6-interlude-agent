"""What the pet carries: a bag of its own, apart from its owner's. It eats and drinks only out of this one."""

from __future__ import annotations

#: how many kinds of things it holds (NPC.ini, MaximumSlotsForPet)
SLOTS = 12


class PetBag:
    """The bag of the pet that is out, as the server last told it; empty without one."""

    def __init__(self, session):
        self.session = session

    @property
    def items(self) -> list[dict]:
        return getattr(self.session.char, "pet_items", None) or []

    def item(self, object_id: int) -> dict | None:
        return next((i for i in self.items if i["object_id"] == object_id), None)

    def items_of(self, item_id: int) -> list[dict]:
        return [i for i in self.items if i["item_id"] == item_id]

    def count(self, item_id: int) -> int:
        return sum(int(i["count"]) for i in self.items_of(item_id))

    @property
    def worn(self) -> list[dict]:
        return [i for i in self.items if i["equipped"]]

    @property
    def free_slots(self) -> int:
        return max(0, SLOTS - len(self.items))

    @property
    def free_load(self) -> int | None:
        """The weight that still goes in, ``None``: not told yet."""
        pet = self.session.char.pet or {}
        return max(0, pet["max_load"] - pet["load"]) if "max_load" in pet else None

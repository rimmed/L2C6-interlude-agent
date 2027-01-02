"""The weapon and the armour of a pet: it wears the best there is for it, in its bag or its owner's, and gets a better piece when there is adena for it."""

from __future__ import annotations

from .book import PetGear, PetKind
from .control import PetControl

#: a piece costs at most this share of its owner's spare adena
SHARE = 0.1


class PetOutfit:
    """What the pet of one character wears."""

    def __init__(self, control: PetControl):
        self.control = control

    def _best(self, kind: PetKind, weapon: bool, has) -> PetGear | None:
        return max((g for g in kind.gear if g.weapon == weapon and has(g.item)), key=lambda g: g.strength, default=None)

    def tick(self) -> bool:
        """In a calm moment: one step towards what it should wear. ``True``: there was one."""
        control, kind = self.control, self.control.kind
        if kind is None:
            return False
        bag, count = control.bag, control.session.item_count
        for weapon in (True, False):
            best = self._best(kind, weapon, lambda i: bag.count(i) or count(i))
            if best is None:
                continue
            its = bag.items_of(best.item)
            if not its:
                return control.give(best.item)
            if not any(i["equipped"] for i in its):
                return control.use(best.item)
            old = next((g.item for g in kind.gear if g.weapon == weapon and g is not best and bag.count(g.item)), None)
            if old is not None:
                return control.take(old)  # for the merchant
        return False

    def kept(self, kind: PetKind) -> set[int]:
        """Of what its owner carries for it, what is not to be sold: the best pieces the pet does not have yet."""
        bag, count = self.control.bag, self.control.session.item_count
        best = (self._best(kind, weapon, lambda i: bag.count(i) or count(i)) for weapon in (True, False))
        return {g.item for g in best if g is not None}

    def wanted(self, kind: PetKind, spare: int, price, sold) -> int | None:
        """The piece to buy (``price``: what one costs, ``sold``: whether a merchant here has it), ``None``: none."""
        bag, count = self.control.bag, self.control.session.item_count
        for weapon in (True, False):
            has = self._best(kind, weapon, lambda i: bag.count(i) or count(i))
            can = self._best(kind, weapon, lambda i: 0 < price(i) <= spare * SHARE and sold(i))
            if can is not None and can.strength > (has.strength if has else 0):
                return can.item
        return None

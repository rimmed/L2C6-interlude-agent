"""Which pet comes along: of those whose collar the character has, one that it can order about and has food for, the oldest."""

from __future__ import annotations

from .control import PetControl
from .feeding import Feeding

#: a pet so many levels above its owner does not use its skills for it (``RequestActionUse.java``)
ABOVE = 20
#: the bag is looked through this often
LOOK_EVERY_S = 5.0


class PetGrowth:
    """Chooses among the pets of one character."""

    def __init__(self, control: PetControl, feeding: Feeding):
        self.control = control
        self.feeding = feeding
        self._seen: tuple[float, list] = (-1e9, [])

    def own(self, now: float) -> list:
        """As :meth:`.control.PetControl.own`, looked up now and then only."""
        if not 0.0 <= now - self._seen[0] < LOOK_EVERY_S:
            self._seen = (now, self.control.own())
        return self._seen[1]

    def level(self, collar: dict, kind) -> int:
        """The level of the pet of a collar: its enchantment, 0 on one never called."""
        return max(int(collar.get("enchant") or 0), kind.first_level)

    def picks(self, now: float) -> tuple[dict, object] | None:
        """The collar to call and its kind, ``None``: none comes along."""
        most = self.control.session.char.level + ABOVE
        fit = [(self.level(c, k), c["object_id"], c, k) for c, k in self.own(now)
               if self.level(c, k) <= most and self.feeding.owners(k)]
        return max(fit, key=lambda f: f[:2])[2:] if fit else None

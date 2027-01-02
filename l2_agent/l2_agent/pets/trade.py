"""
Pets between players: a collar, a flute or a bugle goes with the pet and its level. Who has a dragon sells the wolf of its youth, who
rolled a hatchling it cares nothing for sells that, and who wants one may find it in a store before it goes for the quest.

The server lets no collar go while any pet of its owner is out, or has a thing in the bag all of them share (``Item.isAvailable``).
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from .book import PetKind
from .choice import LEVELS, PetChoice
from .control import PetControl
from .growth import ABOVE
from .quests import BIG_ADVENTURE, BUGLES, FLUTES, WOLF_COLLAR
from .taste import WOLF
from .wish import PetWish

log = logging.getLogger(__name__)

#: hours of play the way to a young one takes, by what calls it, and adena a player of level 1 makes in an hour: estimates
HOURS = {WOLF_COLLAR: 1.0, **dict.fromkeys(FLUTES, 3.0), **dict.fromkeys(BUGLES.values(), 3.0)}
ADENA_AN_HOUR = 2400.0
#: experience an hour a player of level 1 makes (326 000 at 39, a night of 410 agents), and the part of the raiser's hours a buyer pays
EXP_AN_HOUR, RAISED_PAID = 8400.0, 0.4
#: a buyer pays this share of the worth, and as much more when its wish is at its strongest; no more than this share of its adena
PAYS, KEEN, SPENDS = 0.8, 0.6, 0.35


class PetTrade:
    """One character's dealings in pets."""

    def __init__(self, control: PetControl, choice: PetChoice, wish: PetWish):
        self.control = control
        self.session = control.session
        self.choice = choice
        self.wish = wish

    # -- the worth --------------------------------------------------------------------------------------------------

    def worth(self, item: int, level: int = 0) -> float:
        """Adena for the pet of an ``item`` at a level, 0: it is no pet's. The plain item is a pet of its first level."""
        kind = self.control.book.called_by(item)
        if kind is None or item not in HOURS:
            return 0.0
        flute = next((f for f, bugle in BUGLES.items() if bugle == item), None)
        young = self.worth(flute, kind.first_level) if flute else 0.0  # a strider was a hatchling once
        return young + HOURS[item] * ADENA_AN_HOUR * kind.first_level + self._raised(kind, level)

    def _raised(self, kind: PetKind, level: int) -> float:
        book, out = self.control.book, 0.0
        for at in range(kind.first_level, level):
            here, after = book.level(kind, at), book.level(kind, at + 1)
            if here is None or after is None:
                break
            hours = max(after.exp - here.exp, 0) / (EXP_AN_HOUR * at)  # its share is lost to its owner
            out += hours * ADENA_AN_HOUR * at
        return RAISED_PAID * out

    def pluses(self, item: int, plus: int) -> float:
        """What the level adds to the worth of the plain item."""
        return max(self.worth(item, plus) - self.worth(item), 0.0)

    # -- to sell ----------------------------------------------------------------------------------------------------

    def spare(self) -> set[int]:
        """The collars (object ids) it would part with."""
        own = self.control.own()
        dragons = [(c, k) for c, k in own if k.item != WOLF_COLLAR and k.item in HOURS]
        liked = [c for c, _ in dragons if not self.choice.unloved(c)]
        out = {c["object_id"] for c, k in own if k.item == WOLF_COLLAR} if liked else set()
        striders = [c for c, k in dragons if k.rides]
        for collar, kind in dragons:
            if kind.item in FLUTES and (striders or self.choice.unloved(collar)):
                out.add(collar["object_id"])
        return out

    def collars(self) -> set[int]:
        return {c["object_id"] for c, _ in self.control.own()}

    def ready(self) -> bool:
        """Before one goes: all of them in, and their common bag empty. Whether the server will let it go."""
        control = self.control
        if control.riding or self.session.char.pet and control.pet is None:
            return False
        if control.pet is None:  # only a pet that is out tells what lies in the bag
            collar = next(iter(control.own()), None)
            if collar is None or not control.call(collar[0]["object_id"]):
                return False
        for thing in list(control.bag.items):
            if thing["equipped"]:
                control.use(thing["item_id"])
            control.take(thing["item_id"], thing["count"])
        return not control.bag.items and control.send_back()

    # -- to buy -----------------------------------------------------------------------------------------------------

    def limit(self, item: int, plus: int = 0) -> int:
        """The most it pays for the pet of this item at this level, 0: it does not want it."""
        kind = self.control.book.called_by(item)
        pick = self.wish.wants() if kind is not None else None
        if pick is None or pick.quest == BIG_ADVENTURE or not self.wish.grown(pick) or not self.choice.feeds(pick):
            return 0
        sort = WOLF if item == WOLF_COLLAR else FLUTES.get(item)
        if sort != pick.sort or max(plus, kind.first_level) > self.session.char.level + ABOVE or self.session.char.level < LEVELS[sort]:
            return 0
        keen = PAYS + KEEN * max(self.wish.strength(pick) - 0.5, 0.0) * 2.0
        return int(min(self.worth(item, plus) * keen, self.session.adena * SPENDS))


def reckoner(trade: PetTrade, others: Callable[[int], float]) -> Callable[[int], float]:
    """What a thing no merchant deals in is worth: a pet, or what ``others`` say."""
    return lambda item: trade.worth(item) or others(item)


__all__ = ["PetTrade", "reckoner"]

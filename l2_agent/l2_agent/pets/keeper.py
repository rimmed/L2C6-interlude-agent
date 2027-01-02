"""
Keeps the character's pet out, fed, healed and dressed, and leads it in a fight: :class:`.feeding.Feeding`, :class:`.care.PetCare`,
:class:`.outfit.PetOutfit`, :class:`.tactics.PetTactics` and :class:`.growth.PetGrowth` decide, :class:`.control.PetControl` does it.

There is one place for a servitor and a pet: who fights with servitors keeps those (:func:`companion`).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from ..mind.companion import LOGIN_S, Companion
from ..servitors import BEAST_SOULSHOT, CLASSES
from .care import SCROLLS, PetCare
from .control import PetControl
from .feeding import Feeding
from .growth import PetGrowth
from .outfit import PetOutfit
from .rider import Rider
from .tactics import PetTactics

log = logging.getLogger(__name__)

#: between two looks at the pet in a fight, and two chores in a calm moment; a chore that did not work is left for so long
LOOK_S, CHORE_S, CHORE_LATER_S = 0.5, 2.0, 60.0
#: after a call that brought nothing, from the third in a row on much later
RETRY_S, RETRIES, RETRY_LONG_S = 5.0, 3, 120.0
BRING_S = 20.0
#: food and a scroll may cost this share of the spare adena
SHARE = 0.25
#: a player of so much teamplay leaves a pet so many levels under its own in its collar in a party
POLITE, TOO_YOUNG = 0.55, 12


class PetKeeper(Companion):
    """
    The pet of one character. ``care`` and ``risk``: the conscientiousness and the daring of its player, ``joy``: how much it likes
    to ride, ``polite``: its teamplay (0-1).
    """

    def __init__(self, session, care: float = 0.5, risk: float = 0.5, joy: float = 0.5,
                 polite: float = 0.5):
        super().__init__(session)
        self.control = PetControl.of(session)
        self.feeding = Feeding(self.control, care)
        self.care = PetCare(self.control, risk)
        self.outfit = PetOutfit(self.control)
        self.tactics = PetTactics(self.control, self.care, risk)
        self.growth = PetGrowth(self.control, self.feeding)
        self.rider = Rider(self.growth, self.feeding, joy)
        #: the pet as its player sees it (:class:`.life.PetLife`), ``None``: nobody does
        self.life = None
        #: a raid or a trip into the Rift, where a pet only gets in the way: it stays in while ``on``
        self.outing = None
        self.polite = polite
        self._failed = 0
        self._looked_at = self._chore_at = 0.0
        #: chore -> not again before
        self._later: dict[str, float] = {}

    # -- whether ----------------------------------------------------------------------------------------------------

    def keeps(self) -> bool:
        """Not beside servitors: those of the class, or one a quest asks for."""
        servitors = getattr(self.session, "servitor_keeper", None)
        return self.session.char.class_id not in CLASSES and not getattr(servitors, "duty", False)

    def welcome(self) -> bool:
        """
        Whether it suits the party, if there is one: none on a raid or in the Rift, and who plays for the party spares it one that is
        much too young for the place.
        """
        party = getattr(self.session, "party", None)
        if party is None or not party.members:
            return True
        if getattr(self.outing, "on", False):
            return False
        one = self._one()
        return one is None or self.polite < POLITE or one[1] > self.session.char.level - TOO_YOUNG

    def wants(self, now: float) -> bool:
        s = self.session
        return bool(self._began) and now - self._began >= LOGIN_S and now >= self._retry_at and not s.char.pet and not self.control.riding \
            and not s.world.sitting and now >= s.world.cast_until and self.keeps() and self.welcome() and self.growth.picks(now) is not None

    # -- the upkeep -------------------------------------------------------------------------------------------------

    def tick(self, now: float, calm: bool) -> bool:
        self._began = self._began or now
        s, control = self.session, self.control
        if s.world.dead:
            return False
        calm = calm and not self._hit(now)
        if self.life is not None and self.life.tick(now, calm):
            return True
        if calm and self.rider.tick():
            return True
        if control.riding:
            return False
        pet = control.pet
        if pet is None:
            return calm and self.wants(now) and self._call(now)
        if pet.get("dead"):
            return self.care.raises(now, calm)
        self.care.alive()
        if now - self._looked_at < LOOK_S:
            return False
        self._looked_at = now
        self._load(pet, now)
        self.care.drinks(now)
        if not calm:
            self.tactics.tick(now)
            return False
        control.follow(True)
        return self._chores(now)

    def bring(self, stand_up: Callable[[], None], timeout: float = BRING_S) -> bool:
        s, deadline = self.session, time.time() + timeout
        while self.pet() is None and time.time() < deadline and not s.world.dead:
            now = time.time()
            self._began = self._began or now
            if not self.keeps() or not self.welcome() or self.growth.picks(now) is None or now < self._retry_at:
                break
            if s.world.sitting:
                stand_up()
                if s.world.sitting:
                    break
            self.tick(now, calm=True)
            s.pump(0.1)
        return self.pet() is not None

    def _call(self, now: float) -> bool:
        collar, kind = self.growth.picks(now)
        if self.control.call(collar["object_id"]):
            self._failed = 0
            log.info("The pet is here: %s, level %s", kind.name, self.control.pet.get("level"))
        else:
            self._failed += 1
            self._retry_at = time.time() + (RETRY_S if self._failed < RETRIES else RETRY_LONG_S)
        return True

    def _chores(self, now: float) -> bool:
        """One thing at a time between the fights. ``True``: its owner is at it, the hunt goes on right after."""
        if now - self._chore_at < CHORE_S:
            return False
        if not self.keeps() or not self.welcome() or self.feeding.goes_hungry():
            return self._chore("send back", now, self.control.send_back)
        return self.care.heals(now) or self._chore("feed", now, self.feeding.tick) or self._chore("potions", now, self.care.stocks) \
            or self._chore("dress", now, self.outfit.tick)

    def _chore(self, name: str, now: float, do: Callable[[], bool]) -> bool:
        if now < self._later.get(name, 0.0):
            return False
        before = self._state()
        if not do() and self._state() == before:
            if name == "dress":
                self._later[name] = now + CHORE_LATER_S / 2
            return False
        self._chore_at = now
        if self._state() == before:  # the server did not do it
            self._later[name] = now + CHORE_LATER_S
        return True

    def _state(self) -> tuple:
        return self.control.pet is None, self.control.fed == 0.0, tuple((i["object_id"], i["count"], i["equipped"]) for i in self.control.bag.items)

    # -- the shops --------------------------------------------------------------------------------------------------

    def _one(self) -> tuple | None:
        """The pet to buy for: the one that is out, else the oldest (kind, level)."""
        control, now = self.control, time.time()
        if control.kind is not None:
            return control.kind, control.pet.get("level", 1)
        fit = [(self.growth.level(c, k), k) for c, k in self.growth.own(now)] if self.keeps() else ()
        return max(fit, key=lambda f: f[0])[::-1] if fit else None

    def kept(self) -> set[int]:
        """What no merchant gets: the collars, the food and the gear of the pets, a scroll for them."""
        out: set[int] = set()
        for collar, kind in self.control.own():
            out |= {collar["item_id"], BEAST_SOULSHOT, *kind.foods, *SCROLLS} | self.outfit.kept(kind)
        return out

    def things(self) -> set[int]:
        """What is no goods for the market: every collar and food, the gear of the pets it has."""
        kinds = self.control.book.kinds
        return {k.item for k in kinds} | {f for k in kinds for f in k.foods} | {g.item for _, k in self.control.own() for g in k.gear}

    def short(self) -> bool:
        """Its food runs out: a reason to go to a shop."""
        one = self._one()
        return one is not None and self.feeding.short(*one) > 0

    def order(self, spare: int, price: Callable[[int], int], sold: Callable[[int], bool]) -> dict[int, int]:
        """What to buy for it with ``spare`` adena (``price`` of an item, ``sold``: whether a merchant here has it), item id -> count."""
        one = self._one()
        if one is None:
            return {}
        kind, level = one
        out, purse = {}, int(spare * SHARE)
        food = next((f for f in kind.foods if sold(f)), None)
        if food is not None and (short := self.feeding.short(kind, level)):
            count = min(short, purse // max(price(food), 1))
            if count > 0:
                out[food] = count
                purse -= count * price(food)
        if not any(map(self.session.item_count, SCROLLS)) and sold(SCROLLS[0]) and price(SCROLLS[0]) <= purse:
            out[SCROLLS[0]] = 1
        piece = self.outfit.wanted(kind, spare, price, sold)
        if piece is not None:
            out[piece] = 1
        return out


def companion(session, servitors: type[Companion]) -> Companion:
    """Who sees to the creature at the character's side: the keeper of its pet when it has one and no servitor, else ``servitors``."""
    keeper = getattr(session, "pet_keeper", None)
    return keeper if keeper is not None and (keeper.keeps() or keeper.control.pet is not None) else servitors.of(session)

"""
What a character carries is looked over before it goes hunting, as a player does in town: shots, healing potions,
Scrolls of Escape and of Resurrection, mana potions, the weight. What is short is bought; the windows beside it
(buffers) are looked over too and get theirs by trade (:mod:`l2_agent.escort`).

How much is enough (:class:`Norm`) follows from the role, how long the hunt is to last, whether it is in a dungeon
(there is no quick way back from there) and the player's care. In town the character fills up when it is under
``leave``; out on the ground only under ``back``, which is worth the way home. A careless player takes less, but nobody
leaves with less than the least, unless its adena do not reach.

The amounts a minute are estimates (a fighter's shots counted in the party games of December 2026 were far higher at a
full pull); the character's own rate replaces them when it is known.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass

from . import servitors
from .equipment import BAG_SLOTS, ESCAPE_LEVEL, HEALING_LEVEL, HEALING_POTION, Equipment, arrows_of, shots_left
from .regions import is_mage
from .roles import role_of
from .trade import TAX
from .travel import SCROLL_OF_ESCAPE

log = logging.getLogger(__name__)

SHOTS, ARROW, HEALING, ESCAPE, RAISE, MANA = "shots", "arrows", "healing", "escape", "raise", "mana"
LESSER_HEALING, GREATER_HEALING = 1060, 1539
#: Scroll of Resurrection (sold), the event's and the Blessed one
RAISE_SCROLLS = (737, 9157, 3936)
#: Mana Drug and Mana Potion: no merchant has them, only players
MANA_POTIONS = (728, 726)
#: a summoner asks the players for the crystals of so many hours when it has less than half of them
CRYSTAL_HOURS = 3.0
#: a scroll that raises others is of use from this level on (and in a party)
RAISE_LEVEL = 20
#: shots a minute by role until the character's own rate is known
SHOTS_A_MIN = {"tank": 25.0, "dps": 30.0, "spoiler": 30.0, "healer": 8.0}
MAGE_SHOTS_A_MIN = 12.0
#: a counted rate over this is a burst, not an hour of play
RATE_MOST = 100.0
#: an archer's arrows a minute; one takes 8-10 soulshots of the grades D and C, 1-3 of the better ones
ARROWS_A_MIN = 15.0
#: healing potions a minute by role
POTIONS_A_MIN = {"tank": 0.4, "dps": 0.35, "spoiler": 0.4, "healer": 0.15}
#: a hunt lasts about this long, and a dungeon asks for this much more
HUNT_MIN, DUNGEON_SHARE = 60.0, 1.5
#: shares of the full stock: under the first a character in town fills up, under the second it goes home for more
LEAVE_SHARE, BACK_SHARE = 0.5, 0.1
#: the bag may be this full of its weight after the purchase: over half a character regenerates and moves worse
LOAD_MOST = 0.48
#: fewer shots than this are as good as none
NO_SHOTS = 50
#: this heavy, or with this share of the slots taken, the loot is to be sold before leaving
LOAD_LEAVE, SLOTS_LEAVE = 0.5, 0.7
#: what is left after the shops have taken all they could is carried along, up to this (from two thirds on one walks slowly).
#: 2026-12-27: a warlock with the shots and the gear of its lost level in the bag did not leave the town for it
LOAD_BORNE, LOAD_MORE = 0.64, 0.05
#: at most this share of the spare adena goes to shots, the rest is for the others
SHOTS_SHARE = 0.6
#: purchases that may fail one after another, and how long it then goes without
TRIES, AGAIN_S = 2, 900.0


@dataclass(frozen=True)
class Norm:
    """How many of one thing: under ``leave`` nobody leaves town, under ``back`` it goes home, ``full`` is bought."""

    back: int
    leave: int
    full: int


@dataclass(frozen=True)
class Lack:
    """One thing the character is short of; ``item`` is what to buy (0: no merchant has it)."""

    what: str
    item: int
    have: int
    need: int
    full: int
    price: int = 0
    #: the character has the adena for at least what it needs
    affordable: bool = True

    @property
    def stops(self) -> bool:
        """Whether the character stays in town for it."""
        return bool(self.item) and self.affordable

    def brief(self) -> dict:
        return {"what": self.what, "have": self.have, "need": self.need, "stops": self.stops}


class HuntCheck:
    """The look into the bag before a hunt, for one character (and its windows through ``escort``)."""

    def __init__(self, session, equipment: Equipment, care: float = 0.5, escort=None):
        self.session = session
        self.equipment = equipment
        self.care = care
        self.escort = escort
        #: shots a minute as the character's play counted them, ``None``: not known
        self.rate = None
        #: buys shots of the players near (item id, how many) and tells how many it got; ``None``: nobody trades here
        self.players: Callable[[int, int], int] | None = None
        self._players_at = -1e9
        self._failed_at = -1e9
        self._fails = 0
        #: the load it had after the last visit to the shops, when that was too much: its own things
        self._borne = 0.0
        self._windows_at = -1e9  # when it last bought for its windows

    # -- how much ----------------------------------------------------------------------------------------------------

    @property
    def role(self) -> str:
        return role_of(self.session.char.class_id)

    def norms(self, dungeon: bool = False, party: bool = False, minutes: float = HUNT_MIN) -> dict[str, Norm]:
        """What to carry for a hunt of ``minutes``."""
        s, role, level = self.session, self.role, self.session.char.level
        if level < ESCAPE_LEVEL:  # a beginner has the village beside it and no adena
            return {HEALING: Norm(2, 5, 20)}
        long = minutes * (DUNGEON_SHARE if dungeon else 1.0)
        taste = 0.7 + 0.6 * self.care  # a careful player carries nearly twice what a careless one does

        def norm(a_min: float, least: int) -> Norm:
            full = max(int(math.ceil(a_min * long * taste)), 2 * least)
            return Norm(max(int(full * BACK_SHARE), 1), max(int(full * LEAVE_SHARE), least), full)

        mage = is_mage(s.char.class_id)
        shots = MAGE_SHOTS_A_MIN if mage and role != "healer" else SHOTS_A_MIN[role]
        if self.rate:
            shots = min(self.rate, RATE_MOST)
        elif arrows_of(s) is not None:
            shots = RATE_MOST
        out = {SHOTS: norm(shots, 100), HEALING: norm(POTIONS_A_MIN[role], 5),
               ESCAPE: Norm(0, 2 if dungeon else 1, 3)}
        if arrows_of(s) is not None:
            out[ARROW] = norm(ARROWS_A_MIN, 200)
        if party and level >= RAISE_LEVEL:
            out[RAISE] = Norm(0, 1, 2 if role == "healer" else 1 + round(self.care))
        if dungeon and (role == "healer" or mage):
            out[MANA] = Norm(0, 2, 5)
        return out

    def _have(self, what: str) -> int:
        count = self.session.item_count
        if what == SHOTS:
            return shots_left(self.session, self.equipment._shot_item())
        if what == ARROW:
            return count(arrows_of(self.session))
        items = {HEALING: (LESSER_HEALING, HEALING_POTION, GREATER_HEALING), ESCAPE: (SCROLL_OF_ESCAPE,),
                 RAISE: RAISE_SCROLLS, MANA: MANA_POTIONS}[what]
        return sum(count(i) for i in items)

    def _item(self, what: str) -> int:
        """What to buy for it, 0: nothing (no weapon in hand, or no merchant sells it)."""
        if what == SHOTS:
            shot = self.equipment._shot_item()
            return shot if shot and self.equipment.has_merchant(shot) else 0
        if what == ARROW:
            arrows = arrows_of(self.session)
            return arrows if self.equipment.has_merchant(arrows) else 0
        if what == HEALING:
            return HEALING_POTION if self.session.char.level >= HEALING_LEVEL else LESSER_HEALING
        return {ESCAPE: SCROLL_OF_ESCAPE, RAISE: RAISE_SCROLLS[0]}.get(what, 0)

    # -- the look ----------------------------------------------------------------------------------------------------

    def lacks(self, dungeon: bool = False, party: bool = False, minutes: float = HUNT_MIN,
              in_town: bool = True) -> list[Lack]:
        """What the character is short of, the most needed first."""
        s, out = self.session, []
        spare = max(s.adena - self.equipment.cfg.reserve - self.equipment.kept, 0)
        norms = self.norms(dungeon, party, minutes)
        for what in (HEALING, ARROW, SHOTS, ESCAPE, RAISE, MANA):
            norm = norms.get(what)
            if norm is None:
                continue
            have, need = self._have(what), norm.leave if in_town else norm.back
            if have >= need:
                continue
            item = self._item(what)
            if what == SHOTS and not self.equipment._shot_item():
                continue  # nothing in hand that takes shots
            price = max(math.ceil(s.knowledge.item_price(item) * TAX), 1) if item else 0
            cost = price * (need - have)
            out.append(Lack(what, item, have, need, norm.full, price, cost <= spare))
            if item and cost <= spare:
                spare -= cost
        return out

    def burdened(self) -> bool:
        """Whether the bag is too heavy or too full to leave with."""
        char = self.session.char
        load = self._load()
        storage = getattr(self.session, "storage", None) or {}
        slots = sum(1 for i in char.items if not i.get("equipped")) / (storage.get("inventory") or BAG_SLOTS)
        return load > self._most() or slots > SLOTS_LEAVE

    def _most(self) -> float:
        """The load it leaves the town with."""
        return max(LOAD_LEAVE, min(self._borne + LOAD_MORE, LOAD_BORNE))

    def _load(self) -> float:
        char = self.session.char
        return float(getattr(char, "cur_load", 0) or 0) / max(float(getattr(char, "max_load", 0) or 0), 1.0)

    def ready(self, **place) -> bool:
        """Nothing keeps the character in town (what it has no adena for, or no merchant sells, does not)."""
        if place.get("in_town", True) and self.burdened():
            return False  # out on the ground the shop's own need looks after the bag
        return not any(lack.stops for lack in self.lacks(**place))

    def from_players(self, **place) -> dict[int, int]:
        """What it is short of and no merchant sells (item id -> count): to be had from other players only."""
        items = {MANA: MANA_POTIONS[0], SHOTS: self.equipment._shot_item()}
        out = {items[lack.what]: lack.full - lack.have for lack in self.lacks(dungeon=True, **place)
               if lack.what in items and not lack.item}
        for item, need in servitors.crystals(self.session, CRYSTAL_HOURS).items():
            have = self.session.item_count(item)
            if have < need / 2 and not self.equipment.has_merchant(item):
                out[item] = need - have
        return out

    @property
    def unshot(self) -> bool:
        """The weapon in hand takes shots and there are none to speak of: every blow does half."""
        shot = self.equipment._shot_item()
        return bool(shot) and shots_left(self.session, shot) < NO_SHOTS

    def only_players_have_shots(self) -> bool:
        """It is out of shots and no merchant of the area has them."""
        return self.unshot and not self._item(SHOTS)

    def shots_of_players(self, now: float, **place) -> int:
        """Shots from the players' stores before a merchant's; asked for again only after :data:`AGAIN_S`."""
        lack = next((x for x in self.lacks(**place) if x.what == SHOTS), None)
        if self.players is None or lack is None or now - self._players_at < AGAIN_S:
            return 0
        self._players_at = now
        return self.players(self.equipment._shot_item(), lack.full - lack.have)

    # -- the shopping -------------------------------------------------------------------------------------------------

    def order(self, **place) -> dict[int, int]:
        """What to buy: first the least of everything, then what adena and weight allow up to the full stock."""
        s = self.session
        spare = max(s.adena - self.equipment.cfg.reserve - self.equipment.kept, 0)
        char = s.char
        top = float(getattr(char, "max_load", 0) or 0)
        room = max(LOAD_MOST, self._most() if self._borne else 0.0) * top - float(getattr(char, "cur_load", 0) or 0) if top else math.inf
        wanted: dict[int, int] = {}
        lacks = [lack for lack in self.lacks(**place) if lack.item]

        def take(lack: Lack, count: int, purse: float) -> None:
            nonlocal spare, room
            weight = _weight(lack.item)
            count = min(count, int(min(purse, spare) // lack.price), int(room // weight) if room < math.inf else count)
            if count > 0:
                wanted[lack.item] = wanted.get(lack.item, 0) + count
                spare -= count * lack.price
                room -= count * weight

        for lack in lacks:
            take(lack, lack.need - lack.have, spare)
        if self.escort is not None and lacks_nothing_vital(lacks, wanted):
            item, count = self._item(HEALING), self.escort.potions_wanted()
            if count:  # its windows' potions, handed over by trade
                price = max(math.ceil(s.knowledge.item_price(item) * TAX), 1)
                take(Lack(HEALING, item, 0, 0, 0, price), count, spare)
        for lack in lacks:
            left = lack.full - lack.have - wanted.get(lack.item, 0)
            take(lack, left, spare * SHOTS_SHARE if lack.what == SHOTS else spare)
        return wanted

    def prepare(self, now: float, hold: set[int] | None = None, stash: set[int] | None = None, **place) -> bool:
        """
        Sell what weighs, buy what is short, hand the windows theirs; whether the character may leave. When it did not
        work :data:`TRIES` times it leaves with what it has for :data:`AGAIN_S`: a town without a grocer must not keep
        it for ever.
        """
        if self.escort is not None:
            self.escort.supply()
        if self.equipment.arms is not None:
            self.equipment.arms.drop_by()  # another weapon takes other shots
        self.shots_of_players(now, **place)
        windows = self.escort is not None and now - self._windows_at >= AGAIN_S and self.escort.potions_wanted() > 0
        if self.ready(**place) and not windows:
            self._fails = 0
            return True
        if self._fails >= TRIES:
            if now - self._failed_at < AGAIN_S:
                return True
            self._fails = 0
        if windows:
            self._windows_at = now
        if self.burdened():
            self.equipment.supply(self.care, gear=False, hold=hold, stash=stash)
            self._borne = load if (load := self._load()) > LOAD_LEAVE else 0.0
        self.equipment.stock(self.order(**place))
        if self.escort is not None:  # the scrolls and potions it has just bought for them
            self.escort.supply()
        done = self.ready(**place)
        self._fails = 0 if done else self._fails + 1
        if not done:
            self._failed_at = now
            log.info("Not ready for the hunt: %s", [lack.brief() for lack in self.lacks(**place)] or "the bag is full")
        return done

    def brief(self, **place) -> dict:
        """For the status: what the society tells the party when it is asked."""
        return {"ready": self.ready(**place), "lacks": [lack.brief() for lack in self.lacks(**place)],
                "burdened": self.burdened()}


def lacks_nothing_vital(lacks: list[Lack], wanted: dict[int, int]) -> bool:
    """Whether the order covers the least of all the character needs itself."""
    return all(wanted.get(lack.item, 0) >= lack.need - lack.have for lack in lacks if lack.affordable)


def _weight(item_id: int) -> float:
    """What one of the bought things weighs (the item data): scrolls 120, potions 5, shots and arrows about 3."""
    return 120.0 if item_id in (SCROLL_OF_ESCAPE, *RAISE_SCROLLS) else \
        5.0 if item_id in (LESSER_HEALING, HEALING_POTION, GREATER_HEALING) else 3.0

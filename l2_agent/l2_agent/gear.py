"""
What a piece of gear is worth to one character: whether its class and level wear it, how strong it is, how much better
than the piece worn now. The same rating dresses the character (:mod:`.equipment`) and tells what it would buy from a
player (:mod:`.market.gear_wish`).
"""

from __future__ import annotations

import math
from collections.abc import Callable

from . import buffsets
from .enchant import rules
from .regions import BOW, FISTS, ONE_HANDED, TWO_HANDED, trait_of, weapon_kind

#: a weapon of another kind is worth this share of its strength to a class with a kind of its own: its skills want that
FOREIGN = 0.5
#: the fighters' starting classes and those of the first transfer
EARLY = {0, 1, 4, 7, 18, 19, 22, 31, 32, 35, 44, 45, 47, 53, 54, 56}
#: who learnt a light armor mastery and no heavy one takes heavy armor for none (its evasion and speed go)
LIGHT_MASTERY, HEAVY_MASTERY = {227, 233}, {231, 232}
#: who learnt it buys a shield; one in the bag any fighter wears beside a one-handed weapon
SHIELD_MASTERY = 153
#: the arrows a bow of each grade shoots
ARROWS = {"": 17, "D": 1341, "C": 1342, "B": 1343, "A": 1344, "S": 1345}
_SLOTS = {"rhand": "weapon", "lrhand": "weapon", "rear;lear": "ear", "rfinger;lfinger": "finger", "onepiece": "chest"}
#: slots with a place for two pieces
PAIRS = ("ear", "finger")

#: the grades in order, and the level each is worn from without a penalty (Interlude)
GRADES = ("", "D", "C", "B", "A", "S")
GRADE_LEVEL = {"": 1, "D": 20, "C": 40, "B": 52, "A": 61, "S": 76}
#: arrows by the grade of the bow; the server puts them on by itself
ARROWS = {"": 17, "D": 1341, "C": 1342, "B": 1343, "A": 1344, "S": 1345}


def is_shadow(entry) -> bool:
    """Whether an inventory entry is a shadow item: it has a time left (minutes worn), any other item says -1."""
    return int(entry.get("mana", -1)) >= 0


def plus_of(entry) -> int:
    """How far an inventory entry is enchanted."""
    return int(entry.get("enchant") or 0)


def grade_of(item) -> str:
    """The grade of an item's row, "": none."""
    grade = item.get("crystal_type")
    return grade if isinstance(grade, str) and grade in GRADE_LEVEL else ""


#: gear a grade above the level that so few levels more allow is kept: it was worn until a death took the level
SOON = 2
#: ... and at most this share of the adena goes to one piece worn until then: armor and jewels, a weapon
STOPGAP = (0.04, 0.1)

#: a weapon this much stronger than the worn one comes before what the adena is saved for
FAR_BEHIND = 1.5


class GearRater:
    """Rates gear for one character."""

    def __init__(self, session):
        self.session = session
        #: the kind of weapon it goes for whatever else is in the bag (``BOW``, ``POLE``); "": by its masteries
        self.favourite = ""
        #: how much stronger the special ability it has makes a weapon (its row), a factor; ``None``: it knows nothing of abilities
        self.ability: Callable[[dict], float] | None = None
        #: what was found for a state of the bag (:meth:`_once`)
        self._found: dict[str, tuple[tuple, object]] = {}

    def _once(self, name: str, find):
        """
        ``find()``, asked again only when the bag, the level or the skills have changed: a hunter alone asks several times a
        second whether it needs a shop. 2026-12-30: with a shadow weapon in hand that took a tenth of a core for each agent.
        """
        char = self.session.char
        state = (getattr(char, "level", None), char.class_id, len(char.skills), self.favourite,
                 tuple((i["item_id"], i.get("object_id"), bool(i.get("equipped")), is_shadow(i), plus_of(i))
                       for i in char.items))
        found = self._found.get(name)
        if found is None or found[0] != state:
            found = self._found[name] = state, find()
        return found[1]

    def bag(self) -> list[dict]:
        """The entries of the inventory it judges by."""
        return self.session.char.items

    def lasting(self) -> LastingRater:
        """The same character without its shadow weapon: what it still has when that one is used up."""
        return LastingRater(self)

    @property
    def mage(self) -> bool:
        return trait_of(self.session.char.class_id).mystic

    def own_weapons(self) -> tuple[str, ...]:
        """The kinds of weapon the character fights with (:class:`~.regions.ClassTrait`); a mystic's: none."""
        if self.favourite == FISTS:  # bought when there are none yet: until then any other is better than none
            return (FISTS,)
        if self.favourite and any((row := self.session.knowledge.item(i["item_id"])) is not None
                                  and self._favourite(row) for i in self.bag()):
            return (self.favourite,)
        learnt = {sk.get("id") for sk in self.session.char.skills}
        own = trait_of(self.session.char.class_id).own(learnt)
        # before the second class one of two hands that it has is as good to who has no use for a shield (a Warrior changed
        # its Berserker Blade for a Squire's Sword)
        either = own == (ONE_HANDED,) and self.session.char.class_id in EARLY and SHIELD_MASTERY not in learnt
        return (*own, TWO_HANDED) if either else own

    def strength(self, item, plus: int = 0) -> float:
        """:func:`_strength` to this character, at ``plus``: a weapon not of its own kind counts for :data:`FOREIGN` of it."""
        strength = _strength(item, self.mage, plus)
        if item["type"] == "Weapon" and not self.mage and weapon_kind(item) not in self.own_weapons():
            strength *= FOREIGN
        if self.ability is not None and item["type"] == "Weapon":
            strength *= self.ability(item)
        return strength

    def far_better(self, item, worn: dict[str, float] | None = None) -> bool:
        """A weapon :data:`FAR_BEHIND` times as strong as the worn one."""
        worn = self.worn() if worn is None else worn
        return _slot(item) == "weapon" and self.strength(item) > FAR_BEHIND * worn.get("weapon", 0.0)

    def allowed(self, item, ahead: int = 0) -> bool:
        """
        Whether the level is enough for the item's grade: with one piece over it the server
        leaves 22 % of the speed of blows, spells and feet and of the experience. ``ahead``: with so many levels more.
        """
        level = getattr(self.session.char, "level", None)
        return level is None or int(level) + ahead >= GRADE_LEVEL[grade_of(item)]

    def _waits(self, item) -> bool:
        """Whether it is a piece to be worn again at the next levels, not now."""
        return not self.allowed(item) and self.suits(item, SOON)

    def waiting(self) -> dict[str, set[int]]:
        """
        Slot -> the items it has for it and may wear again some levels later: not sold, and no more than
        :meth:`stopgap` paid until then. 2026-12-27: a warlock died from level 61 to 60 and put its staff and robe up for sale.
        """
        return self._once("waiting", self._waiting)

    def _waiting(self) -> dict[str, set[int]]:
        out: dict[str, set[int]] = {}
        for i in self.bag():
            row = self.session.knowledge.item(i["item_id"])
            if row is not None and row["type"] in ("Weapon", "Armor") and self._waits(row):
                out.setdefault(_slot(row), set()).add(i["item_id"])
        return out

    def stopgap(self, item, adena: float) -> float | None:
        """
        The most it pays for ``item`` while a better piece for its place waits in the bag for the level, ``None``: none
        does. 2026-12-27 a warlock with 67 million put on what costs a beginner nothing and killed one monster.
        """
        slot = _slot(item)
        return STOPGAP[slot == "weapon"] * adena if slot in self.waiting() else None

    def gain(self, item, worn: dict[str, float] | None = None, plus: int = 0) -> float:
        """How much stronger ``item`` (at ``plus``) is than what it would replace (:func:`_strength`)."""
        worn = self.worn() if worn is None else worn
        now = worn.get(_slot(item), 0.0)
        if item["bodypart"] == "onepiece" and not self._one_piece_worn():
            now += worn.get("legs", 0.0)  # it takes the gaiters off as well
        return self.strength(item, plus) - now

    def better(self, item, worn: dict[str, float] | None = None, plus: int = 0) -> float:
        """:func:`better` (at ``plus``) over the worn piece; 0 for what it would not wear or what is not stronger."""
        if not self.suits(item):
            return 0.0
        worn = self.worn() if worn is None else worn
        gain = self.gain(item, worn, plus)
        return better(item, gain, worn) if gain > 0 else 0.0

    def best_in_bag(self) -> dict[str, dict]:
        """The strongest piece of the bag for each slot where it beats the worn one: slot -> the inventory entry."""
        k, worn = self.session.knowledge, self.worn()
        best: dict[str, tuple[float, dict]] = {}
        for item in self.bag():
            row = k.item(item["item_id"]) if not item.get("equipped") else None
            if row is None or not self.suits(row):
                continue
            slot, plus = _slot(row), plus_of(item)
            strength = self.strength(row, plus)
            # armor of one piece takes the gaiters off as well (2026-12-28: a Maestro put the leather it had made for sale
            # on in the place of its breastplate and its gaiters)
            if self.gain(row, worn, plus) > 0 and strength > best.get(slot, (0.0, None))[0]:
                best[slot] = (strength, item)
        return {slot: item for slot, (_, item) in best.items()}

    def to_wear(self) -> set[int]:
        """
        The items of :meth:`best_in_bag` and those of :meth:`waiting`: not for sale. They are still in the bag when a
        quest wants another weapon in hand, or when the server did not let them be put on.
        """
        return self._once("to_wear", self._to_wear)

    def _to_wear(self) -> set[int]:
        return {item["item_id"] for item in self.best_in_bag().values()}.union(*self.waiting().values())

    def above_level(self) -> list[dict]:
        """
        The worn pieces of a grade the level does not allow (any more): one of them slows and weakens the character as a
        whole. A weapon only when the bag has another one.
        """
        k, items = self.session.knowledge, self.bag()
        rows = [(i, row) for i in items if (row := k.item(i["item_id"])) is not None]
        armed = any(row["type"] == "Weapon" and self.suits(row) for _, row in rows)
        return [i for i, row in rows if i.get("equipped") and not self.allowed(row) and (armed or row["type"] != "Weapon")]

    def _one_piece_worn(self) -> bool:
        k = self.session.knowledge
        return any((row := k.item(i["item_id"])) is not None and row["bodypart"] == "onepiece"
                   for i in self.bag() if i.get("equipped"))

    def suits(self, item, ahead: int = 0) -> bool:
        """:func:`_fits`, of a grade the level (or one ``ahead``) allows; the weapon of who knows dances is a pair of dual swords only."""
        mage = self.mage
        if not self.allowed(item, ahead):
            return False
        dances = any(sk.get("id") in buffsets.DANCES for sk in self.session.char.skills)  # none without dual swords
        if dances and item["type"] == "Weapon":
            return item["weapon_type"] == "DUAL" and item["for_npc"] is not True
        learnt, bag = {sk.get("id") for sk in self.session.char.skills}, self.bag()
        if item["type"] == "Weapon" and not mage:
            # a rogue put its dagger away for a Squire's Sword, a monk its fists (and offered them for sale); without
            # such a weapon in the bag any other is better than none
            own = self.own_weapons()
            if weapon_kind(item) in own and self._shoots(item):
                return item["for_npc"] is not True and (  # of two hands and one it buys the latter
                    own != (ONE_HANDED, TWO_HANDED) or weapon_kind(item) == ONE_HANDED
                    or any(i["item_id"] == item["item_id"] for i in bag))
            # who only means to become a monk keeps its sword until it has fists worth it
            if self.favourite != FISTS and any((row := self.session.knowledge.item(i["item_id"])) is not None and row["type"] == "Weapon"
                   and weapon_kind(row) in own and self.allowed(row) and self._shoots(row) for i in bag):
                return False
        if item["armor_type"] == "HEAVY" and learnt & LIGHT_MASTERY and not learnt & HEAVY_MASTERY:
            return False  # a rogue put a Bronze Breastplate on and its Puma Skin Shirt up for sale
        if item["bodypart"] == "lhand":  # it would take a weapon of two hands off
            hands = [row["bodypart"] for i in bag if i.get("equipped")
                     and (row := self.session.knowledge.item(i["item_id"])) is not None and row["type"] == "Weapon"]
            if mage or dances or "lrhand" in hands or SHIELD_MASTERY not in learnt \
                    and not any(i["item_id"] == item["item_id"] for i in bag):
                return False
        return _fits(item, mage)

    def _favourite(self, item) -> bool:
        """A weapon of the favourite kind that it can use: a bow with its arrows."""
        return item["type"] == "Weapon" and weapon_kind(item) == self.favourite and item["for_npc"] is not True \
            and self.allowed(item) and self._shoots(item)

    def _shoots(self, weapon) -> bool:
        """Whether there are arrows for it, if it is a bow: without them it is a stick."""
        arrows = ARROWS[grade_of(weapon)]
        return weapon_kind(weapon) != BOW or any(i["item_id"] == arrows for i in self.bag())

    def worn(self) -> dict[str, float]:
        """The strength worn in each slot; of two earrings or rings the weaker one, 0 while a place is free."""
        return dict(self._once("worn", self._worn))

    def _worn(self) -> dict[str, float]:
        k = self.session.knowledge
        worn: dict[str, list[float]] = {}
        for i in self.bag():
            # A worn piece the agent would not choose (a bow without arrows) counts as an empty slot.
            row = k.item(i["item_id"]) if i.get("equipped") else None
            if row is not None and self.suits(row):
                worn.setdefault(_slot(row), []).append(self.strength(row, plus_of(i)))
                if row["bodypart"] == "onepiece":  # covers the legs too: gaiters would take it off
                    worn.setdefault("legs", []).append(self.strength(row, plus_of(i)))
        return {slot: 0.0 if slot in PAIRS and len(all_) < 2 else min(all_) for slot, all_ in worn.items()}


class LastingRater(GearRater):
    """
    Rates gear as if the character had no shadow weapon: that one lasts an hour and a half, so it keeps nobody from
    wishing for a weapon of its own. With one in hand the best other weapon of the bag counts as worn.
    """

    def __init__(self, rater: GearRater):
        self.rater = rater
        #: the bag :meth:`reserve` looks through at the moment
        self._looks_at: list[dict] | None = None
        super().__init__(rater.session)

    @property
    def favourite(self) -> str:
        return self.rater.favourite

    @favourite.setter
    def favourite(self, _kind: str) -> None:
        """It is the character's (:class:`GearRater` sets its default)."""

    @property
    def ability(self) -> Callable[[dict], float] | None:
        return self.rater.ability

    @ability.setter
    def ability(self, _factor) -> None:
        """The character's as well."""

    def bag(self) -> list[dict]:
        if self._looks_at is not None:
            return self._looks_at
        items = self.session.char.items
        return self._once("bag", self._without_shadows) if any(is_shadow(i) for i in items) else items

    def _without_shadows(self) -> list[dict]:
        items = self.session.char.items
        reserve = self.reserve() if any(is_shadow(i) and i.get("equipped") for i in items) else None
        return [{**i, "equipped": 1} if i is reserve else i for i in items if not is_shadow(i)]

    def reserve(self) -> dict | None:
        """The strongest weapon of its own in the bag, worn or not; ``None``: it has none it would use."""
        self._looks_at = [i for i in self.session.char.items if not is_shadow(i)]
        try:
            rows = [(self.strength(row, plus_of(i)), i) for i in self._looks_at
                    if (row := self.session.knowledge.item(i["item_id"])) is not None and row["type"] == "Weapon" and self.suits(row)]
        finally:
            self._looks_at = None
        return max(rows, key=lambda r: r[0], default=(0.0, None))[1]

    def _to_wear(self) -> set[int]:
        reserve = self.reserve() if any(is_shadow(i) for i in self.session.char.items) else None
        return super()._to_wear() | ({reserve["item_id"]} if reserve is not None else set())


def _slot(item) -> str:
    return _SLOTS.get(item["bodypart"], item["bodypart"])


def _fits(item, mage: bool) -> bool:
    """Whether the agent would wear ``item``: armor of the body slots, its archetype's weapons."""
    if item["for_npc"] is True:
        return False  # a pet's
    if item["type"] == "Weapon":
        if mage:
            return bool(item["is_magic_weapon"])
        return weapon_kind(item) == ONE_HANDED
    if mage and item["armor_type"] in ("LIGHT", "HEAVY"):
        return False  # only a robe goes with the mystics' armor mastery
    return item["type"] == "Armor" and item["bodypart"] not in ("hair", "hairall", "underwear", "back", "alldress")


def _strength(item, mage: bool, plus: int = 0) -> float:
    """``plus``: how far the piece is enchanted."""
    stats = item["stats"] if isinstance(item["stats"], dict) else {}
    if item["type"] == "Weapon":
        return float(stats.get("mAtk" if mage else "pAtk", 0.0) or 0.0) + rules.added(item, plus, mage)
    if item["bodypart"] == "lhand" and item["price"] == item["price"]:
        return float(item["price"] or 0.0) / 2000.0  # the knowledge has no shield defence: the dearer the better
    return float((stats.get("pDef", 0.0) or 0.0) + (stats.get("mDef", 0.0) or 0.0)) + rules.added(item, plus, mage)


def better(item, gain: float, worn: dict[str, float]) -> float:
    """How much more damage a character with ``worn`` deals or stops with a piece ``gain`` stronger (a log ratio)."""
    if _slot(item) == "weapon":
        return 1.5 * math.log(1.0 + gain / max(worn.get("weapon", 0.0), 6.0))
    return math.log(1.0 + gain / (60.0 + sum(v for slot, v in worn.items() if slot != "weapon")))

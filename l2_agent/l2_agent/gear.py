"""
What a piece of gear is worth to one character: whether its class and level wear it, how strong it is, how much better
than the piece worn now. The same rating dresses the character (:mod:`.equipment`) and tells what it would buy from a
player (:mod:`.market.gear_wish`).
"""

from __future__ import annotations

import math

from . import buffsets
from .regions import is_mage

#: weapon types a fighter of the starting classes uses: it buys one-handed ones only, but takes a two-handed one it has
#: (a Gladiator changed its Berserker Blade for a Squire's Sword); no bow or spear unless that is its ``favourite``
FIGHTER_WEAPONS = {"SWORD", "BLUNT"}
#: who learnt it fights with a dagger when it has one
DAGGER_MASTERY = 209
#: who learnt a mastery fights with its weapon when it has one
OWN_WEAPON = {DAGGER_MASTERY: "DAGGER", 210: "DUALFIST"}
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
#: gear so many levels above the character's own is kept for later
LEVELS_BACK = 2


def grade_of(item) -> str:
    """The grade of an item's row, "": none."""
    grade = item.get("crystal_type")
    return grade if isinstance(grade, str) and grade in GRADE_LEVEL else ""


class GearRater:
    """Rates gear for one character."""

    def __init__(self, session):
        self.session = session
        #: the kind of weapon it goes for whatever else is in the bag (``BOW``, ``POLE``); "": by its masteries
        self.favourite = ""

    @property
    def mage(self) -> bool:
        return is_mage(self.session.char.class_id)

    def allowed(self, item) -> bool:
        """Whether the level is enough for the item's grade: over it the server takes speed and accuracy away."""
        level = getattr(self.session.char, "level", None)
        return level is None or int(level) >= GRADE_LEVEL[grade_of(item)]

    def gain(self, item, worn: dict[str, float] | None = None) -> float:
        """How much stronger ``item`` is than what it would replace (:func:`_strength`)."""
        worn = self.worn() if worn is None else worn
        now = worn.get(_slot(item), 0.0)
        if item["bodypart"] == "onepiece" and not self._one_piece_worn():
            now += worn.get("legs", 0.0)  # it takes the gaiters off as well
        return _strength(item, self.mage) - now

    def better(self, item, worn: dict[str, float] | None = None) -> float:
        """:func:`better` over the worn piece; 0 for what it would not wear or what is not stronger."""
        worn = self.worn() if worn is None else worn
        gain = self.gain(item, worn) if self.suits(item) else 0.0
        return better(item, gain, worn) if gain > 0 else 0.0

    def best_in_bag(self) -> dict[str, dict]:
        """The strongest piece of the bag for each slot where it beats the worn one: slot -> the inventory entry."""
        k, mage, worn = self.session.knowledge, self.mage, self.worn()
        best: dict[str, tuple[float, dict]] = {}
        for item in self.session.char.items:
            row = k.item(item["item_id"]) if not item.get("equipped") else None
            if row is None or not self.suits(row):
                continue
            slot, strength = _slot(row), _strength(row, mage)
            if strength > worn.get(slot, 0.0) and strength > best.get(slot, (0.0, None))[0]:
                best[slot] = (strength, item)
        return {slot: item for slot, (_, item) in best.items()}

    def to_wear(self) -> set[int]:
        """
        The items of :meth:`best_in_bag`: not for sale. They are still in the bag when a quest wants another weapon in
        hand, or when the server did not let them be put on.
        """
        return {item["item_id"] for item in self.best_in_bag().values()} | self._soon()

    def _soon(self) -> set[int]:
        """Gear of a grade that a level or two more allow: deaths took them away, and they come back."""
        level = int(getattr(self.session.char, "level", None) or 0)
        rows = [self.session.knowledge.item(i["item_id"]) for i in self.session.char.items]
        return {int(row["item_id"]) for row in rows if row is not None and row["type"] in ("Weapon", "Armor")
                and level < GRADE_LEVEL[grade_of(row)] <= level + LEVELS_BACK and _fits(row, self.mage)} if level else set()

    def above_level(self) -> list[dict]:
        """
        The worn pieces of a grade the level does not allow (any more): one of them slows and weakens the character as a
        whole. A weapon only when the bag has another one.
        """
        k, items = self.session.knowledge, self.session.char.items
        rows = [(i, row) for i in items if (row := k.item(i["item_id"])) is not None]
        armed = any(row["type"] == "Weapon" and self.suits(row) for _, row in rows)
        return [i for i, row in rows if i.get("equipped") and not self.allowed(row) and (armed or row["type"] != "Weapon")]

    def _one_piece_worn(self) -> bool:
        k = self.session.knowledge
        return any((row := k.item(i["item_id"])) is not None and row["bodypart"] == "onepiece"
                   for i in self.session.char.items if i.get("equipped"))

    def suits(self, item) -> bool:
        """:func:`_fits`, of a grade the level allows; the weapon of who knows dances is a pair of dual swords only."""
        mage = self.mage
        if not self.allowed(item):
            return False
        dances = any(sk.get("id") in buffsets.DANCES for sk in self.session.char.skills)  # none without dual swords
        if dances and item["type"] == "Weapon":
            return item["weapon_type"] == "DUAL" and item["for_npc"] is not True
        learnt, bag = {sk.get("id") for sk in self.session.char.skills}, self.session.char.items
        if item["type"] == "Weapon" and not mage:
            if self.favourite and any((row := self.session.knowledge.item(i["item_id"])) is not None
                                      and self._favourite(row) for i in bag):
                return self._favourite(item)
            # a rogue put its dagger away for a Squire's Sword, a monk its fists (and offered them for sale); without
            # such a weapon in the bag any other is better than none
            own = [kind for skill, kind in OWN_WEAPON.items() if skill in learnt]
            if own and any((row := self.session.knowledge.item(i["item_id"])) is not None and row["weapon_type"] in own
                           for i in bag):
                return item["weapon_type"] in own and item["for_npc"] is not True
            if item["bodypart"] == "lrhand" and item["weapon_type"] in FIGHTER_WEAPONS and item["for_npc"] is not True:
                # who knows shields keeps its hand free for one
                return SHIELD_MASTERY not in learnt and any(i["item_id"] == item["item_id"] for i in bag)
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
        return item["type"] == "Weapon" and item["weapon_type"] == self.favourite and item["for_npc"] is not True \
            and self.allowed(item) and (self.favourite != "BOW" or self.session.item_count(ARROWS[grade_of(item)]) > 0)

    def worn(self) -> dict[str, float]:
        """The strength worn in each slot; of two earrings or rings the weaker one, 0 while a place is free."""
        k, mage = self.session.knowledge, self.mage
        worn: dict[str, list[float]] = {}
        for i in self.session.char.items:
            # A worn piece the agent would not choose (a bow without arrows) counts as an empty slot.
            row = k.item(i["item_id"]) if i.get("equipped") else None
            if row is not None and self.suits(row):
                worn.setdefault(_slot(row), []).append(_strength(row, mage))
                if row["bodypart"] == "onepiece":  # covers the legs too: gaiters would take it off
                    worn.setdefault("legs", []).append(_strength(row, mage))
        return {slot: 0.0 if slot in PAIRS and len(all_) < 2 else min(all_) for slot, all_ in worn.items()}


def _slot(item) -> str:
    return _SLOTS.get(item["bodypart"], item["bodypart"])


def _fits(item, mage: bool) -> bool:
    """Whether the agent would wear ``item``: armor of the body slots, its archetype's weapons."""
    if item["for_npc"] is True:
        return False  # a pet's
    if item["type"] == "Weapon":
        if mage:
            return bool(item["is_magic_weapon"])
        return item["weapon_type"] in FIGHTER_WEAPONS and item["bodypart"] == "rhand"
    if mage and item["armor_type"] in ("LIGHT", "HEAVY"):
        return False  # only a robe goes with the mystics' armor mastery
    return item["type"] == "Armor" and item["bodypart"] not in ("hair", "hairall", "underwear", "back", "alldress")


def _strength(item, mage: bool) -> float:
    stats = item["stats"] if isinstance(item["stats"], dict) else {}
    if item["type"] == "Weapon":
        return float(stats.get("mAtk" if mage else "pAtk", 0.0) or 0.0)
    if item["bodypart"] == "lhand" and item["price"] == item["price"]:
        return float(item["price"] or 0.0) / 2000.0  # the knowledge has no shield defence: the dearer the better
    return float((stats.get("pDef", 0.0) or 0.0) + (stats.get("mDef", 0.0) or 0.0))


def better(item, gain: float, worn: dict[str, float]) -> float:
    """How much more damage a character with ``worn`` deals or stops with a piece ``gain`` stronger (a log ratio)."""
    if _slot(item) == "weapon":
        return 1.5 * math.log(1.0 + gain / max(worn.get("weapon", 0.0), 6.0))
    return math.log(1.0 + gain / (60.0 + sum(v for slot, v in worn.items() if slot != "weapon")))

"""What a character of a grade C to S wears and carries, one thing of it a grade weaker so that it wants to buy one."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path

from ...gear import ARROWS, GRADE_LEVEL
from ...regions import BOW, DAGGER, DUAL, FISTS, ONE_HANDED, POLE, TWO_HANDED, trait_of
from ...servitors import CLASSES, CRYSTAL_C

HEAVY, LIGHT, ROBE = "HEAVY", "LIGHT", "MAGIC"
#: the staff of who casts, beside the kinds of weapon of the fighters
STAFF = "STAFF"
#: who wears light armor of the second classes and what they become: rogues, archers, tyrants
LIGHT_CLASSES = frozenset((8, 9, 23, 24, 36, 37, 48, 92, 93, 101, 102, 108, 109, 114))
#: who fights with a shield: the tanks, the singers of swords and the dwarves
SHIELDED = frozenset((5, 6, 20, 21, 33, 55, 57, 90, 91, 99, 100, 106, 117, 118))
WEAPON, CHEST, NECK = "weapon", "chest", "neck"
GREATER_HEALING, SCROLL_OF_ESCAPE, MANA_POTION, ADENA = 1539, 736, 728, 57
SOULSHOT = {"C": 1464, "B": 1465, "A": 1466, "S": 1467}
SPIRITSHOT = {"C": 3949, "B": 3950, "A": 3951, "S": 3952}  # blessed
#: shots at most, and arrows; an archer's bow of the grade C takes 9 soulshots at once
SHOTS, ARCHER_SHOTS, ARROW_COUNT = 5000, 12000, 3000
#: crystals C of a summoner: a servitor of theirs eats 15-49 an hour; one that lives on crystals A is learned at level 79
CRYSTALS = 200
#: a crafter has what it fires itself and no more: its shelf it is to fill by its own work
CRAFTER_SHOTS = 1000
#: all of the adena of a buyer; every second one has half of it
PURSE = {"C": 11_000_000, "B": 22_000_000, "A": 68_000_000, "S": 122_000_000}
#: what a bag may weigh of its limit: over half of it a character regenerates and moves worse
LOAD_SHARE = 0.45


@dataclass(frozen=True)
class Grade:
    """The gear of a grade: chest (and legs), helmet, gloves, boots by the kind of armor, weapons, shield, jewels."""

    levels: tuple[int, int]
    armor: dict[str, tuple[int, ...]]
    weapons: dict[str, int]
    shield: int
    #: necklace, earring, ring
    jewels: tuple[int, int, int]
    #: what the crafters of the grade make, and the piece a buyer of it wears instead: the kind of weapon and the weapon,
    #: the kind of armor and (what it takes off, what it puts on), the necklace
    weaker_weapon: tuple[str, int]
    weaker_chest: tuple[str, tuple[int, ...], tuple[int, ...]]
    weaker_neck: int


GRADES = {
    "C": Grade((40, 51), {HEAVY: (356, 2414, 2462, 2438), LIGHT: (401, 2414, 2461, 2437), ROBE: (442, 473, 2414, 2463, 603)},
               {ONE_HANDED: 135, TWO_HANDED: 5286, POLE: 299, DUAL: 2582, FISTS: 266, DAGGER: 228, BOW: 286, STAFF: 204},
               2497, (119, 857, 888),
               (TWO_HANDED, 70), (ROBE, (442, 473), (437, 470)), 913),  # Flamberge, Robe of Seal, Necklace of Mermaid
    "B": Grade((52, 60), {HEAVY: (358, 2380, 2416, 5718, 5734), LIGHT: (2391, 2416, 5719, 5735),
                          ROBE: (2398, 2403, 2416, 5720, 5736)},
               {ONE_HANDED: 79, TWO_HANDED: 78, POLE: 97, DUAL: 2626, FISTS: 268, DAGGER: 234, BOW: 287, STAFF: 210},
               110, (926, 864, 895),
               (FISTS, 4233), (HEAVY, (358,), (355,)), 915),  # Pata, Blue Wolf Breastplate, Necklace of Black Ore
    "A": Grade((61, 75), {HEAVY: (2383, 2419, 5774, 5786), LIGHT: (2395, 2419, 5775, 5787), ROBE: (2409, 2419, 5776, 5788)},
               {ONE_HANDED: 2500, TWO_HANDED: 81, POLE: 305, DUAL: 5706, FISTS: 270, DAGGER: 236, BOW: 289, STAFF: 213},
               2498, (924, 862, 893),
               (ONE_HANDED, 142), (LIGHT, (2395,), (2390,)), 936),  # Meteor Shower, Leather of Nightmare, Majestic Necklace
    "S": Grade((76, 78), {HEAVY: (6373, 6374, 6378, 6375, 6376), LIGHT: (6379, 6382, 6380, 6381), ROBE: (6383, 6386, 6384, 6385)},
               {ONE_HANDED: 6364, TWO_HANDED: 6372, POLE: 6370, DUAL: 6580, FISTS: 6371, DAGGER: 6367, BOW: 6368, STAFF: 6366},
               6377, (920, 858, 889),
               (ONE_HANDED, 80), (LIGHT, (6379,), (2393,)), 933),  # Forgotten Blade, Draconic Leather, Tateossian Necklace
}


def grade_for(level: int) -> str:
    """The best grade a character of the level wears."""
    return [g for g, least in GRADE_LEVEL.items() if level >= least][-1]


def armor_of(class_id: int) -> str:
    return ROBE if trait_of(class_id).mystic else LIGHT if class_id in LIGHT_CLASSES else HEAVY


def weapon_of(class_id: int) -> str:
    trait = trait_of(class_id)
    return STAFF if trait.mystic else trait.weapons[0]


@dataclass(frozen=True)
class Kit:
    """The things of one character by its class and grade; ``weaker``: which of them is of the grade below."""

    class_id: int
    grade: str
    weaker: str = ""

    @staticmethod
    def may_lack(class_id: int, grade: str) -> list[str]:
        """What the crafters of the grade make for the class: one of these is weaker in its kit."""
        g = GRADES[grade]
        return [what for what, fits in ((WEAPON, weapon_of(class_id) == g.weaker_weapon[0]),
                                        (CHEST, armor_of(class_id) == g.weaker_chest[0]), (NECK, True)) if fits]

    def worn(self) -> list[int]:
        """The pieces to put on, earring and ring twice."""
        g = GRADES[self.grade]
        kind, (neck, ear, ring) = weapon_of(self.class_id), g.jewels
        armor, weapon = list(g.armor[armor_of(self.class_id)]), g.weapons[kind]
        if self.weaker and self.weaker not in self.may_lack(self.class_id, self.grade):
            raise ValueError(f"class {self.class_id} of the grade {self.grade} has no use for a weaker {self.weaker}")
        if self.weaker == WEAPON:
            weapon = g.weaker_weapon[1]
        elif self.weaker == CHEST:
            _, off, on = g.weaker_chest
            armor = [*on, *(i for i in armor if i not in off)]
        elif self.weaker == NECK:
            neck = g.weaker_neck
        return [*armor, weapon, *([g.shield] if self.class_id in SHIELDED else []), neck, ear, ear, ring, ring]

    def supplies(self) -> dict[int, int]:
        """What it carries beside its gear; the shots come last, as many as there is room for."""
        out = {GREATER_HEALING: 50, SCROLL_OF_ESCAPE: 10}
        if trait_of(self.class_id).mystic:
            out[MANA_POTION] = 20
        if self.class_id in CLASSES:
            out[CRYSTAL_C] = CRYSTALS
        if weapon_of(self.class_id) == BOW:
            out[ARROWS[self.grade]] = ARROW_COUNT
        return out

    def shots(self) -> tuple[int, int]:
        """The shot of its weapon and how many at most (a weaker weapon takes those of its own grade)."""
        grade = self.grade
        if self.weaker == WEAPON:
            grade = {"C": "D", "B": "C", "A": "B", "S": "A"}[grade]
        if trait_of(self.class_id).mystic:
            return SPIRITSHOT[grade], SHOTS
        return {"D": 1463, **SOULSHOT}[grade], ARCHER_SHOTS if weapon_of(self.class_id) == BOW and grade == "C" else SHOTS


@cache
def weights() -> dict[int, int]:
    """What every item weighs, by the server's own data."""
    import xml.etree.ElementTree as ET  # noqa: PLC0415

    data = Path(__file__).resolve().parents[4] / "L2J_Mobius" / "L2J_Mobius_CT_0_Interlude" / "dist" / "game" / "data"
    return {int(item.get("id")): int(s.get("val")) for f in sorted((data / "stats" / "items").glob("*.xml"))
            for item in ET.parse(f).getroot().iter("item") for s in item.iter("set") if s.get("name") == "weight"}


@dataclass(frozen=True)
class Load:
    """The weight of a bag against its limit: what of it goes to the warehouse, how many shots still fit."""

    limit: int
    share: float = LOAD_SHARE

    @staticmethod
    def weight(items: dict[int, int]) -> int:
        return sum(weights().get(i, 0) * n for i, n in items.items())

    @property
    def most(self) -> float:
        return self.share * self.limit

    def room(self, items: dict[int, int], item_id: int, most: int) -> int:
        """How many of ``item_id`` fit beside ``items``, in hundreds, ``most`` at most."""
        left = self.most - self.weight({i: n for i, n in items.items() if i != item_id})
        return max(min(most, int(left / max(weights().get(item_id, 0), 1)) // 100 * 100), 0)

    def to_store(self, items: dict[int, int], may: set[int], beside: dict[int, int] | None = None) -> set[int]:
        """
        The heaviest stacks of ``may`` that have to go so that the rest, with ``beside`` still to come, is under the share
        (a stack goes whole).
        """
        over, out = self.weight(items) + self.weight(beside or {}) - self.most, set()
        for item_id in sorted(may & set(items), key=lambda i: self.weight({i: items[i]}), reverse=True):
            if over <= 0:
                break
            out.add(item_id)
            over -= self.weight({item_id: items[item_id]})
        return out

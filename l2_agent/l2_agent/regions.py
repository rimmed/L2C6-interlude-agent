"""
The starting regions of the five races: where a new character begins, who sends it through the tutorial (the
Newbie Helper and the guild master of quest 255 / 999), which gatekeeper takes it on at level 15 and where to.

The NPC ids and the tutorial items come from ``quests/Q00999_T0Tutorial``; the areas are rectangles around each
village that hold its hunting grounds up to about level 15-19 (the monster spawns of the knowledge); the elven
villages' areas stop short of each other (with 35 000 a dark elf went for a quest giver in the Elven Village).

Then the towns with their fields (:data:`TOWNS`) and how each class fights (:data:`CLASS_TRAITS`).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .knowledge import TALKING_ISLAND, Area

#: CharacterCreate race of each starting class
RACES = {0: 0, 10: 0, 18: 1, 25: 1, 31: 2, 38: 2, 44: 3, 49: 3, 53: 4}
RACE_NAMES = {0: "human", 1: "elf", 2: "darkelf", 3: "orc", 4: "dwarf"}


def _around(name: str, x: int, y: int, radius: int) -> Area:
    return Area(name, x - radius, x + radius, y - radius, y + radius)


GLUDIN = Area("Gludin", -100000, -60000, 130000, 175000)
GLUDIO = _around("Gludio", -14000, 123000, 35000)
#: the towns after them, with the fields around that suit levels 20-40; Dion lies inside the corner of Gludio's square
DION = Area("Dion", 0, 55000, 110000, 180000)
GIRAN = Area("Giran", 60000, 120000, 110000, 175000)


@dataclass(frozen=True)
class Town:
    """A town with the fields around it and the levels (from, to) of who finds monsters to hunt alone there."""

    name: str
    area: Area
    levels: tuple[int, int]

    def suits(self, level: int) -> bool:
        return self.levels[0] <= level <= self.levels[1]


def _town(name: str, levels: tuple[int, int], *corners: int) -> Town:
    return Town(name, Area(name, *corners), levels)


#: the towns of the first forty levels, in the order they are looked through
FIRST_TOWNS = (Town("Dion", DION, (18, 53)), Town("Gludio", GLUDIO, (15, 47)), Town("Gludin", GLUDIN, (15, 29)),
               Town("Giran", GIRAN, (28, 59)))
#: those after them. The levels are where the spawns have grounds of -4/+2 levels with at most two aggressive monsters
#: around (:mod:`.density`), counted 2026-12-27; Giran's square goes before that of Heine, where they meet
FAR_TOWNS = (
    _town("Heine", (38, 78), 60000, 150000, 175000, 260000),
    _town("Oren", (41, 59), 76000, 100000, -25000, 110000),
    _town("Hunters Village", (38, 74), 100000, 200000, 60000, 110000),
    _town("Aden", (47, 78), 100000, 200000, -30000, 60000),
    _town("Goddard", (53, 78), 100000, 200000, -125000, -30000),
    _town("Rune", (62, 78), 15000, 100000, -88000, -25000),
    _town("Schuttgart", (40, 68), 40000, 125000, -160000, -88000),
)
TOWNS = (*FIRST_TOWNS, *FAR_TOWNS)
#: from this level on a character chooses among all the towns; under it, the old way, among the first ones only
FAR_LEVEL = 40


def town_areas(level: int, home: StartRegion) -> list[Area]:
    """
    The areas a character may be in, the first that holds it counts. From :data:`FAR_LEVEL` on Schuttgart goes before the
    Dwarven Village (it lies in the corner of its square), under it the far towns do not count at all.
    """
    far = [town.area for town in FAR_TOWNS] if level >= FAR_LEVEL else []
    starts = [area for other in REGIONS.values() for area in (other.area, other.travel_area)]
    areas = [DION, GIRAN, *far, home.area, home.travel_area, GLUDIN, GLUDIO, *starts]
    return [area for area in areas if area is not None]


@dataclass(frozen=True)
class StartRegion:
    """A race's starting village and its surroundings."""

    race: int
    area: Area
    #: the tutorial's Newbie Helper and guild master by archetype ("fighter" / "mystic")
    helper: dict = field(default_factory=dict)
    master: dict = field(default_factory=dict)
    #: what the Newbie Helper gives for the blue gemstone, for the guild master (by archetype)
    recommendation: dict = field(default_factory=dict)
    gatekeeper: int = 0
    #: the gatekeeper's destination from level 15 (its name in the teleport list) and the area there; "" = stay
    travel_to: str = ""
    travel_area: Area | None = None


REGIONS: dict[int, StartRegion] = {
    0: StartRegion(0, TALKING_ISLAND, {"fighter": 30009, "mystic": 30019}, {"fighter": 30008, "mystic": 30017},
                   {"fighter": 1067, "mystic": 1068}, 30006, "The Village of Gludin", GLUDIN),
    1: StartRegion(1, _around("Elven Village", 45475, 48359, 30000), {"fighter": 30400, "mystic": 30400},
                   {"fighter": 30370, "mystic": 30370}, {"fighter": 1069, "mystic": 1069}, 30146,
                   "The Town of Gludio", GLUDIO),
    2: StartRegion(2, _around("Dark Elf Village", 12111, 16686, 30000), {"fighter": 30131, "mystic": 30131},
                   {"fighter": 30129, "mystic": 30129}, {"fighter": 1070, "mystic": 1070}, 30134,
                   "The Town of Gludio", GLUDIO),
    3: StartRegion(3, _around("Orc Village", -45032, -113598, 45000), {"fighter": 30575, "mystic": 30575},
                   {"fighter": 30573, "mystic": 30573}, {"fighter": 1496, "mystic": 1496}, 30576),
    4: StartRegion(4, _around("Dwarven Village", 115632, -177996, 45000), {"fighter": 30530, "mystic": 30530},
                   {"fighter": 30528, "mystic": 30528}, {"fighter": 1498, "mystic": 1498}, 30540),
}

#: every item a Newbie Helper hands out for the guild master
RECOMMENDATIONS = frozenset(i for r in REGIONS.values() for i in r.recommendation.values())


#: the kinds of weapon a class may fight with: one-handed swords and blunts, the same for two hands, and the others by
#: the ``weapon_type`` of their item
ONE_HANDED, TWO_HANDED, POLE, DUAL, FISTS, DAGGER, BOW = "ONE", "TWO", "POLE", "DUAL", "DUALFIST", "DAGGER", "BOW"
#: who learnt it fights with the weapon of the mastery when it has one (Dagger Mastery, Fist Mastery)
DAGGER_MASTERY, FIST_MASTERY = 209, 210


@dataclass(frozen=True)
class ClassTrait:
    """
    How a class fights: with spells (a robe, spiritshots, any weapon of magic) or with its own kinds of ``weapons``;
    a class of the first transfer only once it has learnt the ``mastery``.
    """

    mystic: bool = False
    weapons: tuple[str, ...] = (ONE_HANDED,)
    mastery: int = 0

    def own(self, learnt=frozenset()) -> tuple[str, ...]:
        """The kinds of weapon it fights with; until it has learnt the mastery what every fighter takes."""
        return self.weapons if not self.mastery or self.mastery in learnt else (ONE_HANDED,)


def weapon_kind(item) -> str:
    """The kind of a weapon's row, as in :class:`ClassTrait`."""
    kind = item["weapon_type"]
    if kind in ("SWORD", "BLUNT"):
        return ONE_HANDED if item["bodypart"] == "rhand" else TWO_HANDED
    return str(kind)


_MYSTIC, _FIGHTER = ClassTrait(True, ()), ClassTrait()
#: every class of Interlude, those of the third transfer beside what they come from
CLASS_TRAITS: dict[int, ClassTrait] = {
    **dict.fromkeys((*range(0, 10), *range(18, 25), *range(31, 38), *range(44, 49), *range(53, 58), *range(88, 94),
                     *range(99, 103), *range(106, 110), 113, 114, 117, 118), _FIGHTER),
    **dict.fromkeys((*range(10, 18), *range(25, 31), *range(38, 44), *range(49, 53), *range(94, 99), 103, 104, 105,
                     110, 111, 112, 115, 116), _MYSTIC),
    **dict.fromkeys((7, 22, 35), ClassTrait(weapons=(DAGGER,), mastery=DAGGER_MASTERY)),  # Rogue, Elven Scout, Assassin
    47: ClassTrait(weapons=(FISTS,), mastery=FIST_MASTERY),  # Monk
    **dict.fromkeys((2, 88), ClassTrait(weapons=(DUAL,))),  # Gladiator, Duelist
    **dict.fromkeys((34, 107), ClassTrait(weapons=(DUAL,))),  # Bladedancer, Spectral Dancer
    **dict.fromkeys((3, 89), ClassTrait(weapons=(POLE,))),  # Warlord, Dreadnought
    **dict.fromkeys((8, 23, 36, 93, 101, 108), ClassTrait(weapons=(DAGGER,))),  # Treasure Hunter, Plainswalker, Abyss Walker
    **dict.fromkeys((9, 24, 37, 92, 102, 109), ClassTrait(weapons=(BOW,))),  # Hawkeye, Silver Ranger, Phantom Ranger
    **dict.fromkeys((46, 113), ClassTrait(weapons=(TWO_HANDED,))),  # Destroyer, Titan
    **dict.fromkeys((48, 114), ClassTrait(weapons=(FISTS,))),  # Tyrant, Grand Khavatari
}


def trait_of(class_id: int) -> ClassTrait:
    return CLASS_TRAITS.get(class_id, _FIGHTER)


def is_mage(class_id: int) -> bool:
    """Whether the class fights with spells: the starting mystics and what they become."""
    return trait_of(class_id).mystic


def region_of(class_id: int) -> StartRegion:
    """The starting region of a character's race (by its class's base race)."""
    return REGIONS[race_of(class_id)]


def race_of(class_id: int) -> int:
    if class_id in RACES:
        return RACES[class_id]
    # the later classes, then those of the third transfer (88-118)
    for lo, hi, race in ((0, 17, 0), (18, 30, 1), (31, 43, 2), (44, 52, 3), (53, 57, 4),
                         (88, 98, 0), (99, 105, 1), (106, 112, 2), (113, 116, 3), (117, 118, 4)):
        if lo <= class_id <= hi:
            return race
    return 0

"""
The starting regions of the five races: where a new character begins, who sends it through the tutorial (the
Newbie Helper and the guild master of quest 255 / 999), which gatekeeper takes it on at level 15 and where to.

The NPC ids and the tutorial items come from ``quests/Q00999_T0Tutorial``; the areas are rectangles around each
village that hold its hunting grounds up to about level 15-19 (the monster spawns of the knowledge); the elven
villages' areas stop short of each other (with 35 000 a dark elf went for a quest giver in the Elven Village).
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


def is_mage(class_id: int) -> bool:
    """Whether the class fights with spells: the starting mystics and what they become."""
    return 10 <= class_id <= 17 or 25 <= class_id <= 30 or 38 <= class_id <= 43 or 49 <= class_id <= 52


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

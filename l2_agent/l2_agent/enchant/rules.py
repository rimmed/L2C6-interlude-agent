"""
What the server makes of a scroll (``EnchantItemData.xml``, ``EnchantItemGroups.xml``, ``FuncEnchant.java``): which piece it
is for, the chance, what a plus adds and what a failure leaves. No session and no imports of the package: :mod:`l2_agent.gear`
rates pieces with it.
"""

from __future__ import annotations

from dataclasses import dataclass

#: what becomes of a piece when the scroll fails: gone for a part of its crystals, back to +0; a crystal scroll does not fail
BREAKS, RESETS, NEVER = "breaks", "resets", "never"
#: up to here it always works; a piece of armor for the whole body one more
SAFE, SAFE_WHOLE = 3, 4
#: the chance of every step above, and where it ends (a crystal scroll is read beyond it, and adds nothing)
CHANCE, HIGHEST = 0.66, 16
#: each of a full set of armor at this one gives the set's own skill
SET_BONUS = 6

#: grade -> (weapon, armor): the plain scrolls, the blessed ones, the crystal ones (nobody has any: no source on the server)
PLAIN = {"D": (955, 956), "C": (951, 952), "B": (947, 948), "A": (729, 730), "S": (959, 960)}
BLESSED = {"D": (6575, 6576), "C": (6573, 6574), "B": (6571, 6572), "A": (6569, 6570), "S": (6577, 6578)}
CRYSTAL = {"D": (957, 958), "C": (953, 954), "B": (949, 950), "A": (731, 732), "S": (961, 962)}

#: attack for a plus: grade -> (one hand, two hands, a bow); magic attack: grade -> any weapon
P_ATK = {"D": (2, 2, 4), "C": (3, 4, 6), "B": (3, 4, 6), "A": (4, 5, 8), "S": (5, 6, 10)}
M_ATK = {"D": 2, "C": 3, "B": 3, "A": 3, "S": 4}
#: over +3 a plus counts so much more: on a weapon, on armor and jewels
OVER_WEAPON, OVER_ARMOR = 2, 3


@dataclass(frozen=True)
class Scroll:
    """One kind of scroll."""

    item_id: int
    grade: str
    weapon: bool
    fails: str


SCROLLS = {ids[not weapon]: Scroll(ids[not weapon], grade, weapon, fails)
           for table, fails in ((PLAIN, BREAKS), (BLESSED, RESETS), (CRYSTAL, NEVER))
           for grade, ids in table.items() for weapon in (True, False)}


def grade_of(row) -> str:
    grade = row.get("crystal_type")
    return grade if grade in PLAIN else ""


def fits(scroll: Scroll, row, plus: int = 0) -> bool:
    """Whether the server takes the piece for the scroll (it also refuses a few kinds the item's row does not tell)."""
    return grade_of(row) == scroll.grade and row["type"] == ("Weapon" if scroll.weapon else "Armor") and plus < HIGHEST


def safe_to(row) -> int:
    """The plus that is reached without any risk."""
    return SAFE_WHOLE if row["type"] == "Armor" and row["bodypart"] == "onepiece" else SAFE


def chance(scroll: Scroll, row, plus: int) -> float:
    """That a piece at ``plus`` gets the next one."""
    if not fits(scroll, row, plus):
        return 0.0
    return 1.0 if plus < safe_to(row) or scroll.fails == NEVER else CHANCE


def _steps(plus: int, over: int) -> int:
    return min(plus, SAFE) + over * max(plus - SAFE, 0)


def added(row, plus: int, mage: bool) -> float:
    """
    The attack (of a mystic: the magic attack) or the defence ``plus`` adds to the piece. A shield gets nothing: the server
    has no rule for the shield's defence.
    """
    grade = grade_of(row)
    if plus <= 0 or row["type"] not in ("Weapon", "Armor") or row["bodypart"] == "lhand":
        return 0.0
    if row["type"] == "Armor":
        return float(_steps(plus, OVER_ARMOR))
    if mage:
        each = M_ATK.get(grade, 2)
    else:
        one, two, bow = P_ATK.get(grade, P_ATK["D"])
        each = bow if row["weapon_type"] == "BOW" else two if row["bodypart"] == "lrhand" else one
    return float(each * _steps(plus, OVER_WEAPON))


def crystals_back(row) -> int:
    """How many crystals are left at least of a broken piece."""
    count = int(row.get("crystal_count") or 0)
    return max(count - (count + 1) // 2, 1) if count else 0

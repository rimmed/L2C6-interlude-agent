"""
What a plus is worth in adena: what the same strength costs in the shape of a better piece. The dearer a kind of gear gets for
a little more strength, the more a plus on it is worth.
"""

from __future__ import annotations

from collections.abc import Callable

from . import rules

#: how steeply the price of gear rises with its strength: price ~ strength ** STEEP, from the item table (D to S). Weapons of
#: fighters 1.63 (one hand) and 1.18 (two), of mystics 2.99; the body 2.7, the small pieces 5.2-5.4, jewels 4.4-4.8
STEEP_FIGHTER, STEEP_MAGE, STEEP_BODY, STEEP_SMALL, STEEP_JEWEL = 1.6, 3.0, 2.7, 5.2, 4.6
BODY = ("chest", "legs", "onepiece")
JEWELS = ("neck", "rear;lear", "rfinger;lfinger")
#: what players pay for the pluses of a piece, as a share of their worth: a buyer prefers his own luck up to +3, and pays for
#: the luck of others beyond (estimates, no agent has sold an enchanted piece yet)
PAID, PAID_MORE = 0.8, 0.15


def base(row, mage: bool) -> float:
    """The strength of the plain piece."""
    stats = row["stats"] if isinstance(row["stats"], dict) else {}
    if row["type"] == "Weapon":
        return float(stats.get("mAtk" if mage else "pAtk") or 0.0)
    return float((stats.get("pDef") or 0.0) + (stats.get("mDef") or 0.0))


def steep(row, mage: bool) -> float:
    if row["type"] == "Weapon":
        return STEEP_MAGE if mage else STEEP_FIGHTER
    return STEEP_BODY if row["bodypart"] in BODY else STEEP_JEWEL if row["bodypart"] in JEWELS else STEEP_SMALL


def of_pluses(row, plus: int, price: float, mage: bool) -> float:
    """What ``plus`` adds to the worth of a piece that costs ``price`` at +0."""
    strength = base(row, mage)
    if plus <= 0 or strength <= 0.0:
        return 0.0
    return price * ((1.0 + rules.added(row, plus, mage) / strength) ** steep(row, mage) - 1.0)


def paid(row, plus: int, price: float) -> float:
    """What a player pays over the price of the plain piece."""
    mage = row["type"] == "Weapon" and bool(row.get("is_magic_weapon"))
    return of_pluses(row, plus, price, mage) * (PAID + PAID_MORE * max(plus - rules.safe_to(row), 0))


def crystals(row, price_of: Callable[[int], float]) -> float:
    """What is left of a broken piece."""
    crystal = CRYSTAL_OF.get(rules.grade_of(row))
    return rules.crystals_back(row) * price_of(crystal) if crystal else 0.0


CRYSTAL_OF = {"D": 1458, "C": 1459, "B": 1460, "A": 1461, "S": 1462}

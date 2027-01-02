"""
Keys to treasure chests: with what this character can open a chest of a level, what that is worth to it, and which keys it
keeps, buys or sells.

* Unlock (skill 27, daggers): never fails up to the level of chest its own level allows, costs Thief Keys, every two minutes.
* Deluxe Chest Keys (Grade n, anybody): sure on a chest of the levels n0-n9, 40 % less for each grade off; a failure destroys
  the chest.

The server puts more enchant scrolls into a chest opened with Unlock (``ChestEnchantScrollChanceMultiplierUnlock``).

Half of the chests are mimics, and nothing tells them apart before the key is in: the numbers count them as empty.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .rules import SCROLLS

ADENA, THIEF_KEY = 57, 1661
UNLOCK = 27
#: the highest chest each level of Unlock opens, and the Thief Keys it takes
UNLOCKS = (23, 27, 31, 35, 39, 43, 47, 51, 55, 59, 63, 67, 71, 99)
TAKES = (2, 2, 3, 3, 4, 5, 6, 7, 8, 10, 11, 13, 15, 17)
UNLOCK_REUSE_S, KEY_REUSE_S = 120.0, 8.0
#: Deluxe Chest Key -> its grade
DELUXE = {6664 + grade: grade for grade in range(1, 9)}
#: a key a grade off fails so much more often
OFF = 0.4
#: ... and is not tried below this chance
LEAST_CHANCE = 0.6
#: merchants' tax on a Thief Key
TAX = 1.2
#: levels of chests worth a key of its own, around the character's: see :func:`_falls`
BELOW, ABOVE = 6, 3
#: the server (``Rates.ini``): whoever is so many levels over what it kills gets the full chance of a drop, and from there it
#: sinks to a tenth: for things, for adena. 2027-01-02: 153 of 203 chests opened in six hours were 6 levels below or more
THINGS_FALL, ADENA_FALLS, FALLS_TO = (5, 10), (8, 15), 0.1
#: chests a dagger carries Thief Keys for, and when it thinks of new ones
CHESTS_AHEAD, CHESTS_LEFT = 12, 3
#: keys of a grade it keeps for itself
KEYS_KEPT = 15
#: what a player pays for a key, of what the chest is worth, and how many of a grade he looks for
KEY_SHARE, KEYS_WANTED = 0.45, 5
#: at most this share of the adena goes to keys
SPENDS = 0.05


def read_chests(rows: dict) -> dict[int, tuple[int, bool, tuple[tuple[int, float], ...], float]]:
    """npc id -> (level, a box and no mimic, ((item id, pieces an opening), ...), times as many scrolls with Unlock)."""
    return {int(i): (int(level), bool(box), tuple((int(item), float(n)) for item, n in gives), float(more[0]) if more else 1.0)
            for i, (level, box, gives, *more) in rows.items()}


def _falls(item_id: int, over: int) -> float:
    """The share of the chance that is left for who is ``over`` levels over the chest."""
    full, least = ADENA_FALLS if item_id == ADENA else THINGS_FALL
    return 1.0 - (1.0 - FALLS_TO) * min(max((over - full) / (least - full), 0.0), 1.0)


@dataclass(frozen=True)
class Way:
    """One way to open a chest: ``item_id`` of the key, 0 for Unlock."""

    item_id: int
    chance: float
    cost: float
    reuse_s: float


class KeyRing:
    """``worth``: item id -> what one is worth to the character (:meth:`.sources.ScrollSources.item_worth`)."""

    def __init__(self, session, persona, worth: Callable[[int], float], price: Callable[[int], float]):
        self.session = session
        self.persona = persona
        self.worth = worth
        #: what a key brings on the market
        self.price = price

    @property
    def table(self) -> dict[int, tuple]:
        return self.session.knowledge.chests(read_chests) or {}

    # -- the chests ----------------------------------------------------------------------------------------------------

    def chest_worth(self, level: int, worth: Callable[[int], float] | None = None, over: int = 0, unlock: bool = False) -> float:
        """What a chest of about ``level`` holds for who is ``over`` levels over it and opens it with a key or with Unlock;
        the mimics among them counted as empty."""
        boxes = [(abs(at - level), gives, more) for at, box, gives, more in self.table.values() if box]
        if not boxes:
            return 0.0
        _, gives, more = min(boxes, key=lambda b: b[0])
        return 0.5 * sum(n * _falls(item, over) * (more if unlock and item in SCROLLS else 1.0) * (worth or self.worth)(item)
                         for item, n in gives)

    def keen(self) -> float:
        """0-1: how much this player likes to open chests."""
        p = self.persona
        return 0.35 * p.economy + 0.35 * p.exploration + 0.3 * p.risk

    # -- with what ---------------------------------------------------------------------------------------------------------

    def unlock(self) -> int:
        """The level of Unlock, 0: it has not learned it."""
        return next((int(k.get("level") or 1) for k in self.session.char.skills if k["id"] == UNLOCK), 0)

    def ways(self, level: int) -> list[Way]:
        """All the character has for a chest of ``level``."""
        out, skill = [], min(self.unlock(), len(UNLOCKS))
        if skill and UNLOCKS[skill - 1] >= level and self.session.item_count(THIEF_KEY) >= TAKES[skill - 1]:
            out.append(Way(0, 1.0, TAKES[skill - 1] * self.session.knowledge.item_price(THIEF_KEY) * TAX, UNLOCK_REUSE_S))
        for item_id, grade in DELUXE.items():
            chance = 1.0 - OFF * abs(level // 10 - grade)
            if chance >= LEAST_CHANCE and self.session.item_count(item_id):
                out.append(Way(item_id, chance, self._sells_for(item_id), KEY_REUSE_S))
        return out

    def _sells_for(self, item_id: int) -> float:
        """What the key would bring: no player gives more than its chests are worth to him, whatever it took to get one."""
        return max(min(self.price(item_id), self.key_worth(item_id)), 0.5 * self.session.knowledge.item_price(item_id))

    def best(self, level: int, ready: Callable[[Way], bool] = lambda way: True) -> Way | None:
        """The way worth most of those ``ready``; ``None``: none is worth it."""
        over = int(self.session.char.level) - level
        ways = [(self.chest_worth(level, over=over, unlock=not way.item_id) * way.chance - way.cost, way.chance, way)
                for way in self.ways(level) if ready(way)]
        gain, _, way = max(ways, key=lambda w: w[:2], default=(0.0, 0.0, None))
        return way if gain > 0 else None

    # -- what it keeps and looks for ------------------------------------------------------------------------------------------

    def _grades(self) -> set[int]:
        """The grades of keys for the chests where it hunts."""
        level = int(self.session.char.level)
        return set(range(max(level - BELOW, 20) // 10, (level + ABOVE) // 10 + 1))

    def keeps(self) -> dict[int, int]:
        grades = self._grades()
        out = {i: min(n, KEYS_KEPT) for i, grade in DELUXE.items() if grade in grades and (n := self.session.item_count(i))}
        if self.unlock() and (n := self.session.item_count(THIEF_KEY)):
            out[THIEF_KEY] = n
        return out

    def hopes(self) -> dict[int, int]:
        """A key that drops: no reason to choose a ground."""
        return {}

    def order(self) -> dict[int, int]:
        """Thief Keys to buy at the merchant now."""
        skill, have = min(self.unlock(), len(TAKES)), self.session.item_count(THIEF_KEY)
        if not skill or have >= CHESTS_LEFT * TAKES[skill - 1] or self.keen() < 0.15:
            return {}
        price = self.session.knowledge.item_price(THIEF_KEY) * TAX
        count = min(CHESTS_AHEAD * TAKES[skill - 1] - have, int(self.session.adena * SPENDS / max(price, 1.0)))
        return {THIEF_KEY: count} if count >= TAKES[skill - 1] else {}

    def calls(self) -> dict[int, int]:
        """The order that is worth a visit to the merchant of its own: one the purse pays in full, so the next is not due at once."""
        order, skill = self.order(), min(self.unlock(), len(TAKES))
        enough = order and self.session.item_count(THIEF_KEY) + order[THIEF_KEY] >= CHESTS_LEFT * TAKES[skill - 1]
        return order if enough else {}

    def key_worth(self, item_id: int) -> float:
        """What a Deluxe Chest Key is worth between players: a share of what its chests hold, 0 for anything else."""
        grade = DELUXE.get(int(item_id))
        if grade is None or grade < 2:  # no chest is below level 21
            return 0.0
        holds = self.chest_worth(10 * grade + 3, lambda i: 1.0 if i == ADENA else 0.5 * self.session.knowledge.item_price(i))
        return KEY_SHARE * holds

    def wants(self) -> dict[int, tuple[int, int]]:
        """Item id -> (how many, the most it pays): Deluxe keys for the chests where it hunts."""
        if self.keen() < 0.5 or self.unlock():
            return {}
        out, purse = {}, int(self.session.adena * SPENDS)
        for item_id, grade in DELUXE.items():
            if grade not in self._grades():
                continue
            most = int(min(self.key_worth(item_id) * 1.2, purse))
            count = min(KEYS_WANTED - self.session.item_count(item_id), purse // max(most, 1))
            if count > 0 and most > 0.5 * self.session.knowledge.item_price(item_id):
                out[item_id] = count, most
        return out

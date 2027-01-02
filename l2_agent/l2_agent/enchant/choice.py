"""
Use, sell or keep: what a character does with a scroll. To use one is worth the strength it gives, less the risk; to sell it is
worth what the players or the merchant pay. Careful players stop where it is safe, gamblers go on.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ..gear import GRADE_LEVEL, GRADES, GearRater, grade_of, is_shadow, plus_of
from ..persona import clamp
from . import rules, worth
from .taste import DREAM, RiskTaste

#: a plus lasts until the next grade: so many levels before it the piece is worth all of it, right before it this share
LASTS_LEVELS, LASTS_LEAST = 10.0, 0.3
#: a piece of a grade under what the level allows is about to go
OUTGROWN = 0.2
#: what the scroll brings when it is sold, as a share of its value: a keen trader gets more for it
SELLS, SELLS_MORE = 0.55, 0.3
#: without a second weapon only such a careless player risks its only one; adena for a new one will do as well
CARELESS = 0.3


def lasts(level: int, row) -> float:
    """The share of what is done to a piece that a character of ``level`` will have the use of: it changes it at the next grade."""
    at = GRADES.index(grade_of(row))
    if at + 1 == len(GRADES):
        return 1.0
    left = GRADE_LEVEL[GRADES[at + 1]] - level
    return OUTGROWN if left <= 0 else clamp(LASTS_LEAST + (1.0 - LASTS_LEAST) * left / LASTS_LEVELS, LASTS_LEAST, 1.0)


@dataclass(frozen=True)
class Try:
    """One scroll on one piece: entries of the bag, what the player expects of it over selling the scroll (adena)."""

    scroll: dict
    piece: dict
    net: float
    chance: float


class EnchantChoice:
    """``value``: item id -> what one is worth between players (:meth:`~l2_agent.market.prices.PriceBook.value`)."""

    def __init__(self, session, rater: GearRater, taste: RiskTaste, value: Callable[[int], float]):
        self.session = session
        self.rater = rater
        self.taste = taste
        self.value = value
        #: items the server would not enchant (``Enchanter.refused``)
        self.refused: set[int] = set()

    # -- the pieces ------------------------------------------------------------------------------------------------

    def pieces(self) -> list[tuple[dict, dict]]:
        """(entry, row) of the worn pieces a scroll does something for."""
        out = []
        for entry in self.session.char.items:
            row = self.session.knowledge.item(entry["item_id"]) if entry.get("equipped") and not is_shadow(entry) else None
            if row is not None and entry["item_id"] not in self.refused and row["type"] in ("Weapon", "Armor") \
                    and rules.grade_of(row) and rules.added(row, 1, False) > 0 and self.rater.suits(row):
                out.append((entry, row))
        return out

    def lasts(self, row) -> float:
        return lasts(int(self.session.char.level), row)

    # -- one scroll on one piece -------------------------------------------------------------------------------------

    def gain(self, row, plus: int, price: float) -> float:
        """What one more plus is worth to this character; ``price``: of the plain piece."""
        weapon, mage = row["type"] == "Weapon", self.rater.mage
        more = worth.of_pluses(row, plus + 1, price, mage) - worth.of_pluses(row, plus, price, mage)
        return more * self.lasts(row) * self.taste.likes(weapon)

    def expects(self, scroll: rules.Scroll, row, plus: int, price: float, gambles: bool = False) -> float:
        """What reading the scroll is worth, the scroll's own price left out; what may go wrong weighs as the player feels it."""
        chance = rules.chance(scroll, row, plus)
        if chance <= 0.0:
            return 0.0
        if gambles and chance < 1.0:
            return chance * self.gain(row, plus, price) * DREAM
        loses = worth.of_pluses(row, plus, price, self.rater.mage) * self.lasts(row)
        if scroll.fails == rules.BREAKS:
            loses += max(price - worth.crystals(row, self.value), 0.0)
        return chance * self.gain(row, plus, price) - (1.0 - chance) * loses * self.taste.hurts

    def _gambles(self, scroll: rules.Scroll, piece: dict) -> bool:
        return scroll.weapon and self.taste.gambles(int(piece["object_id"]))

    def dares(self, scroll: rules.Scroll, entry: dict, row, plus: int) -> bool:
        """Whether this player would do it at all, whatever it brings."""
        safe = rules.safe_to(row)
        if plus < safe or scroll.fails == rules.NEVER:
            return True
        if plus >= safe + self.taste.over(scroll.weapon):
            return False
        return scroll.fails == rules.RESETS or not scroll.weapon or self._spare(entry, row)

    def _spare(self, entry: dict, row) -> bool:
        """Another weapon to go on with when this one breaks, or the adena for one."""
        if self.taste.persona.conscientiousness < CARELESS:
            return True
        k = self.session.knowledge
        return self.session.adena > self.value(entry["item_id"]) or any(
            other.get("object_id") != entry.get("object_id") and not is_shadow(other)
            and (r := k.item(other["item_id"])) is not None and r["type"] == "Weapon" and self.rater.suits(r)
            and self.rater.strength(r, plus_of(other)) >= 0.5 * self.rater.strength(row)
            for other in self.session.char.items)

    def sells_for(self, item_id: int) -> float:
        """What the scroll brings when it is not read."""
        return self.value(item_id) * (SELLS + SELLS_MORE * self.taste.persona.economy)

    # -- all of them ---------------------------------------------------------------------------------------------------

    def best(self) -> Try | None:
        """The scroll of the bag to read next, and on what; ``None``: they are better sold or kept."""
        found: Try | None = None
        pieces = self.pieces()
        seen: set[int] = set()
        for entry in self.session.char.items if pieces else ():
            scroll = rules.SCROLLS.get(entry["item_id"])
            if scroll is None or scroll.item_id in seen:
                continue
            seen.add(scroll.item_id)
            for piece, row in pieces:
                plus = plus_of(piece)
                if not rules.fits(scroll, row, plus) or not self.dares(scroll, piece, row, plus):
                    continue
                net = self.expects(scroll, row, plus, self.value(piece["item_id"]), self._gambles(scroll, piece)) - self.sells_for(scroll.item_id)
                if net > 0 and (found is None or net > found.net):
                    found = Try(entry, piece, net, rules.chance(scroll, row, plus))
        return found

    def uses(self, scroll: rules.Scroll) -> list[float]:
        """What the character would get out of each scroll of the kind it could read now, the best first: as if all worked."""
        out = []
        for piece, row in self.pieces():
            plus, price = plus_of(piece), self.value(piece["item_id"])
            while rules.fits(scroll, row, plus) and self.dares(scroll, piece, row, plus) \
                    and (brings := self.expects(scroll, row, plus, price, self._gambles(scroll, piece))) > 0:
                out.append(brings)
                plus += 1
        return sorted(out, reverse=True)

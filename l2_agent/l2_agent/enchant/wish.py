"""The scrolls a character keeps, sells and would buy of players."""

from __future__ import annotations

from ..gear import GRADE_LEVEL, GRADES
from . import rules
from .choice import EnchantChoice

#: scrolls of a grade it will wear within so many levels are kept: an impatient player none, a patient one this many levels
SOON_LEVELS = 4
#: ... and this many of a kind at most: a plain scroll takes a place of the bag each
KEPT_MOST = 4
#: at most this share of the adena goes to scrolls, and this many of a kind are looked for
SPENDS, WANTS_MOST = 0.15, 3
#: a buyer wants something of the bargain for himself
BARGAIN = 0.85
#: what it pays over the value it knows, at the most
OVER_VALUE = 1.2
#: nobody sells a scroll for less than this share of its value
LEAST_BID = 0.5


class Wishes:
    """Several wishes as one: the scrolls' and the keys'."""

    def __init__(self, *parts):
        self.parts = parts

    def _all(self, what: str) -> dict:
        return {i: n for part in self.parts for i, n in getattr(part, what)().items()}

    def keeps(self) -> dict[int, int]:
        return self._all("keeps")

    def wants(self) -> dict[int, tuple[int, int]]:
        return self._all("wants")

    def hopes(self) -> dict[int, int]:
        return self._all("hopes")


class ScrollWish:
    """What one character makes of scrolls on the market."""

    def __init__(self, choice: EnchantChoice):
        self.choice = choice

    def _soon(self, scroll: rules.Scroll) -> bool:
        level = int(self.choice.session.char.level)
        persona = self.choice.taste.persona
        patience = 0.5 * (persona.conscientiousness + persona.stability)
        ahead = GRADE_LEVEL[scroll.grade] - level
        return 0 < ahead <= round(2 * SOON_LEVELS * patience)

    def _no_piece_yet(self, scroll: rules.Scroll) -> bool:
        """It is of the grade for the scroll and has nothing of it for it yet, a weapon or armor."""
        level, at = int(self.choice.session.char.level), GRADES.index(scroll.grade)
        later = GRADE_LEVEL[GRADES[at + 1]] if at + 1 < len(GRADES) else 999
        return GRADE_LEVEL[scroll.grade] <= level < later - 2 and not any(
            rules.grade_of(row) == scroll.grade and (row["type"] == "Weapon") == scroll.weapon for _, row in self.choice.pieces())

    def keeps(self) -> dict[int, int]:
        """Item id -> how many scrolls of the bag are not for sale: those it reads, and those for gear it will soon have."""
        out = {}
        for item_id in {i["item_id"] for i in self.choice.session.char.items} & rules.SCROLLS.keys():
            scroll = rules.SCROLLS[item_id]
            count = sum(brings > self.choice.sells_for(item_id) for brings in self.choice.uses(scroll))
            if not count and (self._soon(scroll) or self._no_piece_yet(scroll)):
                count = KEPT_MOST if self.choice.taste.persona.economy < 0.75 else 0  # a trader has the adena now
            if count:
                out[item_id] = min(count, KEPT_MOST)
        return out

    def hopes(self) -> dict[int, int]:
        """Item id -> what one is worth that a monster drops: to read it, whatever the purse holds."""
        out = {}
        for item_id, scroll in rules.SCROLLS.items():
            uses = self.choice.uses(scroll)[self.choice.session.item_count(item_id):]
            if uses:
                out[item_id] = int(min(uses[0], self.choice.value(item_id) * OVER_VALUE))
        return {i: worth for i, worth in out.items() if worth > 0}

    def wants(self) -> dict[int, tuple[int, int]]:
        """Item id -> (how many, the most it pays for one): scrolls worth more to it than they cost."""
        session, out = self.choice.session, {}
        purse = int(session.adena * SPENDS)
        if self.choice.taste.resting():
            return out
        for item_id, scroll in rules.SCROLLS.items():
            if scroll.fails != rules.BREAKS:  # nobody sells the others yet, and they cost ten times as much
                continue
            uses = self.choice.uses(scroll)[session.item_count(item_id):][:WANTS_MOST]
            if not uses:
                continue
            most = int(min(uses[-1] * BARGAIN, self.choice.value(item_id) * OVER_VALUE))
            if most <= 0 or most > purse:
                uses = uses[:1]
                most = int(min(uses[0] * BARGAIN, self.choice.value(item_id) * OVER_VALUE, purse))
            count = min(len(uses), purse // max(most, 1))
            if count > 0 and most > LEAST_BID * self.choice.value(item_id):  # a merchant gives half
                out[item_id] = count, most
        return out

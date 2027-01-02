"""
Enchanting as one character does it: the steps it offers to the character's choice, like the desks of the Seven Signs and
of the clan, each ``("enchant", what)`` with a score 0-1.

* ``read``: read the scrolls worth it over the worn gear, in a town, until none is left, one fails, or the player stops.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Callable

from ..persona import clamp
from . import enchanter, rules
from .choice import EnchantChoice, Try
from .enchanter import Enchanter
from .sources import ScrollSources
from .wish import ScrollWish

log = logging.getLogger(__name__)

#: how much everybody likes to read a scroll it has: seconds of work, and it makes the character stronger
LIKED, LIKED_SAFE = 0.55, 0.2
#: a plus worth telling the others about, and how often a vain player does
BOAST_OVER = 2
BOASTS = ("+{plus} {name} !!!", "йєєє +{plus} {name}", "+{plus} пішло)) {name}", "{name} +{plus}, хто більше?")
MOANS = ("зламав +{plus} {name}((", "мінус {name} +{plus}...", "ну все, {name} більше нема")
#: readings in a row at most
READS_MOST = 30


class EnchantDesk:
    """What one character does about enchanting, and how."""

    def __init__(self, session, choice: EnchantChoice, reader: Enchanter, wish: ScrollWish,
                 wear: Callable[[], object] = lambda: None, say: Callable[[str], None] | None = None,
                 rng: random.Random | None = None, sources: ScrollSources | None = None):
        self.session = session
        self.choice = choice
        self.reader = reader
        self.wish = wish
        #: the quests that give scrolls
        self.sources = sources
        #: puts the best of the bag on, after a piece broke
        self.wear = wear
        self.say = say
        self.rng = rng or random.Random()
        choice.refused = reader.refused

    @property
    def taste(self):
        return self.choice.taste

    def options(self, in_town: bool) -> list[tuple[tuple, float]]:
        if not in_town or self.taste.resting():
            return []
        best = self.choice.best()
        if best is None:
            return []
        score = LIKED + 0.2 * self.taste.persona.progress + (LIKED_SAFE if best.chance >= 1.0 else 0.15 * self.taste.persona.risk)
        return [(("enchant", "read"), clamp(score))]

    def run(self, what: str, stop: Callable[[], bool] = lambda: False) -> bool:
        return self.read(stop) if what == "read" else False

    def read(self, stop: Callable[[], bool] = lambda: False) -> bool:
        """Read one scroll after the other; whether any worked."""
        worked, silent = False, 0
        for _ in range(READS_MOST):
            best = None if self.taste.resting() or stop() else self.choice.best()
            if best is None:
                break
            plus = int(best.piece.get("enchant") or 0)
            result = self.reader.read(best.scroll, best.piece)
            if result in ("", enchanter.REFUSAL):
                silent += 1
                if silent >= 3:
                    break
                continue
            self.taste.after(result)
            worked = worked or result == enchanter.RAISED
            self._tell(best, plus, result)
            if result == enchanter.BROKEN:
                self.wear()
            self.session.idle(self.rng.uniform(0.5, 2.5))  # looks at what came of it
        return worked

    def _tell(self, tried: Try, plus: int, result: str) -> None:
        """A vain player boasts of a high plus, and one whose piece broke moans."""
        row = self.session.knowledge.item(tried.piece["item_id"])
        persona = self.taste.persona
        high = plus + 1 >= rules.safe_to(row) + BOAST_OVER
        if self.say is None or not (result == enchanter.RAISED and high or result == enchanter.BROKEN) \
                or self.rng.random() > persona.status * (0.4 + 0.6 * persona.extraversion):
            return
        words = BOASTS if result == enchanter.RAISED else MOANS
        self.say(self.rng.choice(words).format(plus=plus + (result == enchanter.RAISED), name=row["name"]))

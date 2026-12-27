"""
What one dwarf made for another of the same player goes over as between two game windows: the one played goes to where the
other left the game, opens a window with that one, trades it the goods and closes the window again.
An offline store of the other one ends with that, as whenever its player enters the game.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from ..buffer import BufferPlay
from ..escort import Escort
from ..knowledge import Point
from ..session import SessionConfig
from ..window import Window
from .circle import CraftCircle, Smith

log = logging.getLogger(__name__)

#: the other one gets a share of the adena when it has less than one part in so many of what this one has
POORER, SHARE = 4, 0.3
#: only adena is not worth the way under this
ADENA_LEAST = 100_000
#: the window has this long to enter the game; a handover that failed is tried again after this
ENTER_S, AGAIN_S = 60.0, 1200.0


class TakePlay(BufferPlay):
    """A window that stands and takes what its main character trades it."""

    def step(self, now: float) -> None:
        if not self.session.world.dead:
            self._answer_trade(now)

    def describe(self) -> dict:
        return {**super().describe(), "role": "taker"}


class Handover:
    """Brings the other dwarves of the circle what they lack. ``logins``: the accounts of this player's dwarves."""

    def __init__(self, character, circle: CraftCircle, pilot, logins: dict[str, SessionConfig],
                 clock: Callable[[], float] = time.time):
        self.character = character
        self.circle = circle
        self.pilot = pilot
        self.logins = logins
        self.clock = clock
        self._failed_at = -AGAIN_S

    def load(self) -> tuple[Smith, dict[int, int], int] | None:
        """Whom to go to, with what (item id -> count) and how much adena; ``None``: nothing to bring."""
        if self.clock() - self._failed_at < AGAIN_S:
            return None
        s = self.character.session
        for smith in self.circle.others():
            if smith.account not in self.logins or not smith.position:
                continue
            goods = self.character.market.craft.goods_for(smith)
            adena = int(s.adena * SHARE) if smith.adena * POORER < s.adena else 0
            if goods or adena >= ADENA_LEAST:
                return smith, goods, adena
        return None

    def go(self) -> bool:
        """Bring it; whether it went over."""
        load = self.load()
        done = load is not None and self._bring(*load)
        if not done:
            self._failed_at = self.clock()
        return done

    def _bring(self, smith: Smith, goods: dict[int, int], adena: int) -> bool:
        s, spot = self.character.session, Point(*smith.position)
        if not self.character.traveller.reach(spot):
            log.info("Did not get to %s at %s", smith.name, spot)
            return False
        window = Window(self.logins[smith.account], pilot=s.cfg.account, state_dir=self.character.cfg.state_dir)
        self.pilot.join(window, TakePlay)
        try:
            if not s.wait_until(lambda: window.up, ENTER_S):
                log.info("%s did not enter the game: %s", smith.name, window.error or "too slow")
                return False
            if not Escort(self.character, self.pilot, self.character.rng).give(window, adena, 0, goods):
                return False
        finally:
            self.pilot.part(window)
        self.circle.handed(smith.account, goods, adena)
        log.info("Handed %s to %s, and %d adena", goods, smith.name, adena)
        return True

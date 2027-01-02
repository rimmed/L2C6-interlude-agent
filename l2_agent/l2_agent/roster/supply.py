"""
What one character has for another of the same player (a crafter's work, the materials for it, adena) goes over as between
two game windows: the one played goes to where the other left the game, opens a window with that one, trades it the goods
and closes the window again.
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
from ..craft.circle import CraftCircle, Smith

log = logging.getLogger(__name__)

#: the other one gets a share of the adena when it has less than one part in so many of what this one has
POORER, SHARE = 4, 0.3
#: a character that does not craft tells the crafter of so many shots it would have, and of this many pieces of gear; it
#: brings the crafter materials from so many on
SHOTS_WANTED, GEAR_WANTED, MATERIALS_LEAST = 3000, 3, 20
#: only adena is not worth the way under this
ADENA_LEAST = 100_000
#: nor are goods worth less than this. 2027-01-02: one went by gatekeepers to bring a single Braided Hemp
GOODS_LEAST = 5_000
#: the window has this long to enter the game; the next handover comes after this, whether or not one went well
ENTER_S, AGAIN_S = 60.0, 1200.0


class TakePlay(BufferPlay):
    """A window that stands and takes what its main character trades it."""

    def step(self, now: float) -> None:
        if not self.session.world.dead:
            self._answer_trade(now)

    def describe(self) -> dict:
        return {**super().describe(), "role": "taker"}


class Supply:
    """Brings the others of the circle what they lack. ``logins``: the accounts of this player's characters."""

    def __init__(self, character, circle: CraftCircle, pilot, logins: dict[str, SessionConfig],
                 clock: Callable[[], float] = time.time):
        self.character = character
        self.circle = circle
        self.pilot = pilot
        self.logins = logins
        self.clock = clock
        self._went_at = -AGAIN_S

    def load(self) -> tuple[Smith, dict[int, int], int] | None:
        """Whom to go to, with what (item id -> count) and how much adena; ``None``: nothing to bring."""
        if self.clock() - self._went_at < AGAIN_S:
            return None
        s = self.character.session
        for smith in self.circle.others():
            if smith.account not in self.logins or not smith.position:
                continue
            goods = self.goods_for(smith)
            adena = int(s.adena * SHARE) if smith.adena * POORER < s.adena else 0
            if self._worth(goods) >= GOODS_LEAST or adena >= ADENA_LEAST:
                return smith, goods, adena
        return None

    def _worth(self, goods: dict[int, int]) -> float:
        return sum(self.character.market.prices.value(i) * n for i, n in goods.items())

    def goods_for(self, smith: Smith) -> dict[int, int]:
        """What of the bag ``smith`` needs more than this character: item id -> count."""
        m, s = self.character.market, self.character.session
        if m.craft is not None:
            return m.craft.goods_for(smith)
        goods = {i: min(n, s.item_count(i)) for i, n in smith.needs.items()}
        if smith.craft:  # its loot is what the crafter works with; what it gathers for an order of its own stays
            kept = m._keeps()
            for i in {int(i["item_id"]) for i in s.char.items if not i.get("equipped")}:
                spare = s.item_count(i) - kept.get(i, 0)
                if m._is_material(i) and spare >= MATERIALS_LEAST:
                    goods[i] = max(goods.get(i, 0), spare)
        return {i: n for i, n in goods.items() if n > 0}

    def tell(self) -> None:
        """Write down what this character would have the crafters of its player make: one that crafts tells by itself."""
        c, s = self.character, self.character.session
        if c.market.craft is not None:
            c.market.craft.tell()
            return
        shot, needs = c.equipment._shot_item(), {}
        if shot and (lacks := SHOTS_WANTED - s.item_count(shot)) > 0:
            needs[shot] = lacks
        if c.market.gear is not None:
            needs.update((i, 1) for i in self._gear_wanted([w["item_id"] for w in c.market.gear.wishes()]))
        self.circle.tell(Smith(self.circle.account, s.conn.character_name, s.char.level, adena=s.adena,
                               position=[int(v) for v in s.position], needs=needs, at=self.clock()))

    def _gear_wanted(self, wishes: list[int]) -> list[int]:
        """
        The pieces a crafter of its player makes, then those one could make if it had the recipe: so it knows which to look
        for. 2027-01-02: eight crafters raised for the gear of the main one made 55 690 soulshots and no piece of gear.
        """
        made = [i for i in wishes if self.circle.maker(i) is not None]
        skill = max((s.craft for s in self.circle.others() if s.account in self.logins), default=0)
        if skill and len(made) < GEAR_WANTED:
            rows = self.character.session.knowledge.recipes(products=sorted(set(wishes) - set(made)))
            could = {int(r["product_id"]) for r in rows if r["level"] <= skill}
            made += [i for i in wishes if i in could and i not in made]
        return made[:GEAR_WANTED]

    def go(self) -> bool:
        """Bring it; whether it went over."""
        load = self.load()
        done = load is not None and self._bring(*load)
        self._went_at = self.clock()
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


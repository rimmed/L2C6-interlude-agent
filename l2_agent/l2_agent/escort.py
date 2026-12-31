"""
The main character travels with its windows as a player with several game windows does: before a journey it hands the
buffers adena and Scrolls of Escape for the fares and healing potions for when a monster finds them (a trade between
its own characters), tells the pilot of each jump it makes (which gatekeeper, which place, or a scroll), and after a
jump waits a little in town for the buffers to come after it (``l2_agent.windowtrip``). A buffer that could not follow
keeps it from jumping again until it is back: the main character then hunts where it can walk to.

The traveller calls it (``Traveller.observer``); it runs on the main character's side and waits as it does
(``Session.wait_until``), which serves the windows.
"""

from __future__ import annotations

import logging
import random
import time

from .knowledge import Point
from .pilot import Departure
from .social import Social

log = logging.getLogger(__name__)

ADENA, SCROLL_OF_ESCAPE = 57, 736
#: a buffer with less than this is given up to the second number (adena, scrolls) ...
ADENA_LOW, ADENA_TOP = 50_000, 150_000
SCROLLS_LOW, SCROLLS_TOP = 5, 10
#: ... and healing potions (any of :data:`HEALING`), of which the main character keeps some
POTIONS_LOW, POTIONS_TOP, POTIONS_KEEP = 5, 15, 10
HEALING = (1539, 1061, 1060)
#: ... while the main character keeps this much for itself
ADENA_KEEP, SCROLLS_KEEP = 50_000, 2
#: less adena than this to spare is not worth the walk: a hunter just over what it keeps brought its healer 1000 after every kill
ADENA_LEAST = 20_000
#: a buffer this close is gone to for the trade, from this close it is traded with; the trade's answers take this long
SUPPLY_FROM, TRADE_FROM, TRADE_S = 3000.0, 150.0, 20.0
#: after a jump the buffers are waited for this long at most
WAIT_S = (60.0, 90.0)
#: a supply that did not work is not tried again for this long; a pause before each trade
SUPPLY_AGAIN_S, BETWEEN_TRADES_S = 120.0, (1.5, 3.5)


class Escort:
    """What the main character does for its windows on its journeys (the traveller's observer)."""

    def __init__(self, character, pilot, rng: random.Random | None = None):
        self.character = character
        self.session = character.session
        self.pilot = pilot
        self.rng = rng or random.Random()
        self.social = Social(self.session)
        self._failed: dict[str, float] = {}
        #: counters for the status and the tests
        self.supplied = 0
        self.waits = 0

    # ------------------------------------------------------------------
    # The traveller's calls
    # ------------------------------------------------------------------

    def may_leave(self) -> bool:
        """Whether the main character may jump away: no buffer is left behind somewhere."""
        stranded = self.pilot.stranded()
        if stranded:
            log.info("Does not jump away: %s could not follow", ", ".join(w.account for w in stranded))
        return not stranded

    def before_journey(self) -> None:
        """A journey starts: the buffers get what its fares will cost them."""
        self.supply()

    def leaving(self, kind: str, npc_id: int = 0, destination: str = "", listing: str | None = None,
                fee: int = 0) -> None:
        x, y, z = self.session.position
        self.pilot.lead.leaving(Departure(kind, Point(int(x), int(y), int(z)), npc_id=npc_id,
                                          destination=destination, listing=listing, fee=fee))

    def after_jump(self) -> None:
        """Arrived: wait a little for the buffers to come after it."""
        s = self.session
        if not self.pilot.buffers() or s.world.dead:
            return
        self.pilot.lead.note(time.time())  # the jump is in the route before anyone looks
        if self.pilot.caught_up():
            return
        self.waits += 1
        started = time.time()
        s.wait_until(lambda: self.pilot.caught_up() or bool(self.character.fighter.attackers()),
                     self.rng.uniform(*WAIT_S))
        log.info("Waited %.0f s for the buffers (%s)", time.time() - started,
                 "with it" if self.pilot.caught_up() else "not here yet")

    # ------------------------------------------------------------------
    # Adena and scrolls for the buffers
    # ------------------------------------------------------------------

    def needs(self, window) -> tuple[int, int]:
        """What ``window`` should be given: (adena, scrolls), as far as the main character can spare them."""
        s, w = self.session, window.session
        adena = ADENA_TOP - w.adena if w.adena < ADENA_LOW else 0
        scrolls = SCROLLS_TOP - w.item_count(SCROLL_OF_ESCAPE) if w.item_count(SCROLL_OF_ESCAPE) < SCROLLS_LOW else 0
        adena = min(adena, s.adena - ADENA_KEEP)
        adena = adena if adena >= ADENA_LEAST else 0
        scrolls = max(0, min(scrolls, s.item_count(SCROLL_OF_ESCAPE) - SCROLLS_KEEP))
        return adena, scrolls

    def scrolls_wanted(self) -> int:
        """Scrolls the buffers lack: the main character buys them with its own at the grocer."""
        return sum(max(0, SCROLLS_TOP - w.session.item_count(SCROLL_OF_ESCAPE)) for w in self.pilot.buffers()
                   if w.session.item_count(SCROLL_OF_ESCAPE) < SCROLLS_LOW)

    def potions_needed(self, window) -> dict[int, int]:
        """The healing potions ``window`` should be given (item id -> count), the best the main character can spare."""
        s, w = self.session, window.session
        have = sum(w.item_count(i) for i in HEALING)
        need = POTIONS_TOP - have if have < POTIONS_LOW else 0
        need = min(need, sum(s.item_count(i) for i in HEALING) - POTIONS_KEEP)
        out = {}
        for item_id in HEALING:
            count = min(need, s.item_count(item_id))
            if count > 0:
                out[item_id] = count
                need -= count
        return out

    def potions_wanted(self) -> int:
        """Healing potions the buffers lack beyond what the main character can spare: it buys them with its own."""
        have = [sum(w.session.item_count(i) for i in HEALING) for w in self.pilot.buffers()]
        spare = max(sum(self.session.item_count(i) for i in HEALING) - POTIONS_KEEP, 0)
        return max(sum(POTIONS_TOP - n for n in have if n < POTIONS_LOW) - spare, 0)

    def supply(self) -> int:
        """Hand the buffers close by what they lack; how many were given something."""
        s, now, given = self.session, time.time(), 0
        for window in self.pilot.buffers():
            adena, scrolls = self.needs(window)
            potions = self.potions_needed(window)
            nothing = not adena and not scrolls and not potions
            if nothing or now - self._failed.get(window.account, 0.0) < SUPPLY_AGAIN_S:
                continue
            if s.world.dead or self.character.fighter.attackers():
                break
            x, y, z = window.session.position
            if s.distance(x, y) > SUPPLY_FROM:
                continue
            if self.give(window, adena, scrolls, potions):
                given += 1
            else:
                self._failed[window.account] = time.time()
        return given

    def give(self, window, adena: int, scrolls: int, potions: dict[int, int] | None = None) -> bool:
        """Walk over to ``window`` and trade it ``adena``, ``scrolls`` and ``potions``; whether it went through."""
        self.pilot.trading = window.account
        try:
            return self._give(window, adena, scrolls, potions or {})
        finally:
            self.pilot.trading = None

    def _give(self, window, adena: int, scrolls: int, potions: dict[int, int]) -> bool:
        s, c = self.session, self.character
        s.idle(self.rng.uniform(*BETWEEN_TRADES_S))  # the window stops; the last trade settles
        x, y, z = window.session.position
        if s.distance(x, y) > TRADE_FROM and not c.traveller.nav.move_to(
                Point(int(x), int(y), int(z)), arrive=TRADE_FROM * 0.7, timeout=60.0,
                interrupt=lambda: bool(c.fighter.attackers())):
            log.info("Did not get to %s for the trade", window.account)
            return False
        s.idle(self.rng.uniform(0.5, 1.5))
        name = window.session.conn.character_name
        log.info("Trades %d adena, %d scroll(s) and %d potion(s) to %s", adena, scrolls, sum(potions.values()), name)
        if not self.social.open_trade(window.session.char.object_id):
            log.info("%s did not take the trade", name)
            return False
        ok = True
        for item_id, count in ((ADENA, adena), (SCROLL_OF_ESCAPE, scrolls), *potions.items()):
            item = next(iter(s.items_of(item_id)), None)
            if count and item is not None:
                s.idle(self.rng.uniform(0.4, 1.2))
                ok = self.social.put_in_trade(item["object_id"], count) and ok
        s.idle(self.rng.uniform(0.5, 1.5))
        done = ok and self.social.finish_trade(True, TRADE_S)
        if not done and s.trade is not None:
            self.social.finish_trade(False, 5.0)
        if done:
            self.supplied += 1
        log.info("Trade with %s %s", name, "done" if done else "failed")
        s.journal.write({"kind": "supply", "status": "ok" if done else "failed", "to": name, "adena": adena,
                         "scrolls": scrolls, "potions": sum(potions.values())})
        return done

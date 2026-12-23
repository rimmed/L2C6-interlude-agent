"""
A window repeats the jumps of its main character: the same gatekeeper to the same place, a Scroll of Escape where it
read one. The main character's jumps come from the pilot (:class:`l2_agent.pilot.Departure`), so the window does not
guess where it went.

Like everything a window does, a trip is moved a step each time the window is served and never waits: walk to the
gatekeeper the main character talked to, click it, open its list, click the place, wait for the teleport; or read the
scroll and wait. A leg that does not work is tried once more, then the trip has failed.
"""

from __future__ import annotations

import logging
import re
import time

from l2_client import packets

from .dialog import Talker
from .knowledge import Point
from .walker import ARRIVED, STUCK

log = logging.getLogger(__name__)

SCROLL_OF_ESCAPE = 736
#: without a scroll: /unstuck, which takes the character to the nearest town as well, after a long cast
UNSTUCK, UNSTUCK_S = 52, 330.0
#: the gatekeeper is talked to from this close; it is looked for this close to where the main character stood
TALK_FROM, NPC_NEAR = 150.0, 600.0
#: a dialog page is waited for this long, the teleport after the click this long, the scroll's cast this long
PAGE_S, TELEPORT_S, ESCAPE_S = 5.0, 15.0, 30.0
#: getting up before a cast or a click
STAND_UP_S = 2.5
#: tries of one leg
TRIES = 2

GOING, DONE, FAILED = "going", "done", "failed"


class Trip:
    """The jumps ``departures`` of the main character, one after another, for one window."""

    def __init__(self, session, walker, departures: list, rng):
        self.session = session
        self.walker = walker
        self.legs = list(departures)
        self.rng = rng
        self.talker = Talker(session)
        self.state = GOING
        #: why it failed
        self.problem = ""
        self.done = 0
        self._phase = "start"
        self._tries = 0
        self._until = 0.0
        self._asked = 0.0
        self._teleports = 0
        self._wait_until = 0.0
        self._npc_id = 0
        self._clicks = 0

    @property
    def leg(self):
        return self.legs[self.done] if self.done < len(self.legs) else None

    def add(self, departures: list) -> None:
        """The main character jumped again meanwhile."""
        self.legs.extend(departures)
        if self.state == DONE:
            self.state = GOING

    def step(self, now: float) -> str:
        if self.state != GOING:
            return self.state
        leg = self.leg
        if leg is None:
            self.state = DONE
            return DONE
        if now < self._wait_until:
            return GOING
        s = self.session
        if s.world.teleports > self._teleports and self._phase in ("teleport", "cast"):
            log.info("Trip: %s done (%s)", leg.kind, leg.destination or "town")
            self.done += 1
            self._phase, self._tries = "start", 0
            self._wait_until = now + self.rng.uniform(1.5, 4.0)  # the new surroundings arrive
            return GOING
        if leg.kind == "gatekeeper":
            self._gatekeeper(now, leg)
        else:
            self._escape(now, leg)
        return self.state

    # ------------------------------------------------------------------
    # The legs
    # ------------------------------------------------------------------

    def _escape(self, now: float, leg) -> None:
        s = self.session
        if self._phase == "start":
            self.walker.stop()
            if s.world.sitting:
                s.send(packets.build_request_action_use(0))
                self._wait_until = now + STAND_UP_S
            self._phase = "read"
            return
        if self._phase == "read":
            scroll = next(iter(s.items_of(SCROLL_OF_ESCAPE)), None)
            self._teleports = s.world.teleports
            if scroll is None:  # the long way to the same town
                s.send(packets.build_user_command(UNSTUCK))
                log.info("Trip: no Scroll of Escape, /unstuck after the main character")
                self._phase, self._until = "cast", now + UNSTUCK_S
                return
            s.send(packets.build_use_item(scroll["object_id"]))
            log.info("Trip: reads a Scroll of Escape after the main character")
            self._phase, self._until = "cast", now + ESCAPE_S
            return
        if self._phase == "cast" and now > self._until:
            self._retry("the scroll's cast was broken")

    def _gatekeeper(self, now: float, leg) -> None:
        s = self.session
        if self._phase == "start":
            if leg.fee and s.adena < leg.fee:
                self._fail(f"{s.adena} adena, the fare is {leg.fee}")
                return
            self.walker.go(leg.start, arrive=TALK_FROM * 0.6)
            self._phase = "walk"
            return
        if self._phase == "walk":
            state = self.walker.step(now)
            if state == STUCK:
                self._retry("no way to the gatekeeper")
                return
            if state != ARRIVED and s.distance(leg.start.x, leg.start.y) > TALK_FROM:
                return
            self.walker.stop()
            npc = self._npc(leg)
            if npc is None:
                self._retry("the gatekeeper is not there")
                return
            if s.world.sitting:
                s.send(packets.build_request_action_use(0))
                self._wait_until = now + STAND_UP_S
            self._npc_id = npc.object_id
            self._phase = "click"
            return
        if self._phase == "click":
            x, y, z = (int(v) for v in s.position)
            self._asked = now
            s.send(packets.build_action(self._npc_id, x, y, z))  # selects it ...
            self._phase, self._until, self._clicks = "opening", now + PAGE_S, 1
            return
        if self._phase == "opening":
            if self._page():
                link = self.talker.choose(s.dialog, rf"_showTeleports {re.escape(leg.listing)}$" if leg.listing
                                          else r"_showTeleports$")
                if link is None:  # the list is the first page already
                    self._phase = "listed"
                    return
                self._follow(link, now)
                self._phase, self._until = "listing", now + PAGE_S
                return
            if self._clicks == 1 and now - self._asked > 0.8:
                x, y, z = (int(v) for v in s.position)
                s.send(packets.build_action(self._npc_id, x, y, z))  # ... and talks to it
                self._clicks = 2
            elif now > self._until:
                self._retry("the gatekeeper does not answer")
            return
        if self._phase == "listing":
            if self._page():
                self._phase = "listed"
            elif now > self._until:
                self._retry("no list of places")
            return
        if self._phase == "listed":
            link = self.talker.choose(s.dialog, rf"^{re.escape(leg.destination)}(\W|$)",
                                      re.escape(leg.destination.split(",")[0]))
            if link is None:
                self._retry(f"no {leg.destination} in the list")
                return
            self._teleports = s.world.teleports
            self._follow(link, now)
            log.info("Trip: to %s after the main character", leg.destination)
            self._phase, self._until = "teleport", now + TELEPORT_S
            return
        if self._phase == "teleport" and now > self._until:
            self._retry("no teleport")

    def _npc(self, leg):
        s = self.session
        near = [n for n in s.npcs.values() if n.npc_id == leg.npc_id and Point(n.x, n.y, n.z).distance(leg.start.x, leg.start.y) < NPC_NEAR]
        return min(near, key=lambda n: s.distance(n.x, n.y)) if near else None

    def _page(self) -> bool:
        d = self.session.dialog
        return d is not None and d.received >= self._asked

    def _follow(self, link, now: float) -> None:
        self._asked = now
        s = self.session
        s.send(packets.build_bypass_to_server(link.command) if link.kind == "bypass" else packets.build_link_html(link.command))

    def _retry(self, why: str) -> None:
        self._tries += 1
        if self._tries >= TRIES:
            self._fail(why)
            return
        log.info("Trip: %s, once more", why)
        self._phase = "start"
        self._wait_until = time.time() + self.rng.uniform(2.0, 5.0)

    def _fail(self, why: str) -> None:
        log.warning("Trip after the main character failed: %s", why)
        self.problem = why
        self.state = FAILED
        self.walker.stop()

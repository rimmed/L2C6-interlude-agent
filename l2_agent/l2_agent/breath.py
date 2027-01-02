"""
The breath: what the server believes about the water against where the character stands.

The server shows a bar when a character goes under (``SetupGauge``, 60 s) and takes one percent of its HP a second when
the bar is empty. It can go on with that on dry land: a zone that ended at the border of a region of the map was never
left by who walked across it (``Creature.revalidateZones`` ends this since 2027-01-01; before, 176 of 215 agents that
drowned in three hours did so far from any water, in towns, in fights, after each revival anew). Nothing but a new login
ends it there. Who is really in the water and runs out of HP swims to the nearest shore.
"""

from __future__ import annotations

import logging
import time
from typing import Callable

import numpy as np

from .geomap import GeoMap
from .knowledge import Point
from .navigation import Frozen
from .session import Session

log = logging.getLogger(__name__)

#: the message of every second without breath, and how many seconds of them count
NO_AIR, NO_AIR_S = 297, 10
#: so long on dry land and still losing HP is a mistake of the server (the bar alone harms nobody: 2027-01-02 it broke off a
#: dive into a necropolis for 21 s of login); beside the water (BESIDE) the character may
#: be a little off from where it is thought to be, and more time is given while it has the HP for it
DRY_S, BESIDE_S, BESIDE = 8.0, 30.0, 150
#: new logins for it: at most so many within so long, and never one right after the other
LOGINS, LOGINS_WITHIN_S, LOGIN_GAP_S = 3, 3600.0, 120.0
#: below this share of its HP who drowns in the water leaves what it does for the shore: it has as many seconds left
#: as percents; the shore is looked for within so many cells, and after a try without one not at once again
TO_SHORE_HP, SHORE_CELLS, SHORE_AGAIN_S = 0.45, 200, 20.0
#: so far over or under every ground of the map it swims where the map has nothing (the shaft of a necropolis)
OFF_THE_MAP = 200


class Drowning(Frozen):
    """In the water and out of breath: what the character does is over, it has to get out."""


class DrownsAshore(Frozen):
    """Out of breath on dry land: only a new login ends it."""


class Breath:
    """Watches the breath of one character; a ticker of the session that raises what has to be done about it."""

    def __init__(self, session: Session, geomap: GeoMap | None, fights: Callable[[], bool], logins: list[float]):
        """``fights``: no moment to go; ``logins``: when it logged in again for it (kept beyond the session)."""
        self.session, self.geomap, self.fights, self.logins = session, geomap, fights, logins
        #: on while the character plays: only there somebody catches what is raised
        self.watching = False
        self._dry_since = 0.0
        self._next = self._shore_again = 0.0
        self._told = False
        session.tickers.append(self.tick)

    def hurts(self, now: float) -> bool:
        """It loses HP for want of air."""
        return sum(1 for at, message in self.session.system_messages
                   if message == NO_AIR and now - at < NO_AIR_S) >= NO_AIR_S // 2

    def tick(self, now: float) -> None:
        if not self.watching or self.geomap is None or now < self._next:
            return
        self._next, s = now + 1.0, self.session
        hurts = self.hurts(now)
        if s.world.dead or not (s.short_of_breath or hurts):
            self._dry_since = 0.0
            return
        weak = s.char.cur_hp < TO_SHORE_HP * max(s.char.max_hp, 1)
        off = self.geomap.off_water(*s.position, BESIDE)
        if off == 0:
            self._dry_since = 0.0
            if hurts and weak and not s.diving and now >= self._shore_again and not self.fights():
                raise Drowning(f"out of breath in the water at {s.position}")
            return
        self._dry_since = self._dry_since or now
        patience = DRY_S if off >= BESIDE or weak else BESIDE_S
        if not hurts or now - self._dry_since < patience or self.fights() or s.trade is not None:
            return
        lately = self.logins[:] = [at for at in self.logins if now - at < LOGINS_WITHIN_S]
        if len(lately) >= LOGINS or (lately and now - lately[-1] < LOGIN_GAP_S):
            if not self._told:
                log.warning("Short of breath on dry land at %s, and new logins did not end it", s.position)
            self._told = True
            return
        # counted where it is caught for good (Character.play_round): whoever waits in between may swallow it, and then it is
        # raised again a second later
        raise DrownsAshore(f"it drowns on dry land at {s.position}")

    def shore(self) -> Point | None:
        """
        The dry place nearest to swim to; ``None`` also where the map does not know the water. 2027-01-02: under the entrance of
        a necropolis the nearest ground was the rock 750 above; three times one swam for it, and drowned.
        """
        self._shore_again = time.time() + SHORE_AGAIN_S
        here = Point(*map(int, self.session.position))
        if self.geomap is None or not self.geomap.covers(here.x, here.y):
            return None
        ground = self.geomap.height_near(*self.session.position)
        if ground is None or abs(ground - here.z) > OFF_THE_MAP:
            return None
        ways = self.geomap.spread(here, SHORE_CELLS)
        if ways is None:
            return None
        length, height, _ = ways
        cx, cy = self.geomap.cell(here.x, here.y)
        xs, ys = np.nonzero(length >= 0)
        z = height[xs, ys].astype(np.int32)
        dry = ~self.geomap.wet_cells(xs + cx - SHORE_CELLS, ys + cy - SHORE_CELLS, z)
        if not dry.any():
            return None
        i = int(np.argmin(np.where(dry, length[xs, ys], np.inf)))
        return Point(*self.geomap.centre(int(xs[i]) + cx - SHORE_CELLS, int(ys[i]) + cy - SHORE_CELLS), int(z[i]))

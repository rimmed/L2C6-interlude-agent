"""
Into a necropolis or catacomb and out again.

The way in is under water, as players take it: from the pool on the surface (``<Name> Smooth Entrance``) down the
shaft below it, along the tunnel at its bottom, up into the hall where the Gatekeeper Ziggurat stands. The geodata
holds none of it, so the dive is clicked leg after leg in three dimensions: the server moves a swimming character
without its geodata checks, at most 700 units sideways a click (the depth of any size) and never straight up or down,
so the shaft is gone down in one slanting click and the tunnel in legs of 560. Then the gatekeeper's link (``necro`` / ``cata``) takes the
character in, if the Seven Signs let it (:meth:`cycle.SignsCycle.opens`).

Out: a Scroll of Escape, as most players leave; without one the exit gatekeeper inside and the dive backwards.
"""

from __future__ import annotations

import logging
import math
import time

from l2_client import packets

from ..dialog import Talker, html_text
from ..knowledge import Point
from ..travel import SCROLL_OF_ESCAPE, Traveller
from .catalog import Dungeon, SignsCatalog
from .cycle import SignsCycle
from .journal import SignsLog

log = logging.getLogger(__name__)

#: legs of the dive: at most this far sideways (the server cuts a swimming click at 700 units sideways, and the way
#: down in the same proportion) and at least this far (a click straight down does not move a swimmer)
LEG_SIDE, MIN_SIDE = 560, 60
#: the dive keeps this far from the walls of the shaft and the tunnel
WALL = 120
#: the pool's edge is looked for this far around the pool's middle, the ground this close to the water level
EDGE_RANGE, EDGE_HEIGHT = 1200, 150
#: a leg takes its length at the swim speed and this much more, at least
LEG_SLACK, LEG_MIN_S = 1.2, 0.6
#: the swim speed when the character's own is not known yet (UserInfo)
SWIM_SPEED = 70.0
#: a refusal of a gatekeeper is believed this long (then the period may have changed)
REFUSAL_S = 3600.0


class Dungeons:
    """Gets one character in and out of the necropolises and catacombs."""

    def __init__(self, session, traveller: Traveller, talker: Talker, catalog: SignsCatalog, cycle: SignsCycle,
                 journal: SignsLog):
        self.session = session
        self.traveller = traveller
        self.talker = talker
        self.catalog = catalog
        self.cycle = cycle
        self.journal = journal
        #: dungeon name -> when its gatekeeper turned the character away
        self.refused: dict[str, float] = {}
        self.refusal = ""
        #: the pool's edge of each dungeon once found: name -> Point
        self._edges: dict[str, Point] = {}

    # -- where the character is ------------------------------------------------------------------------------------

    def inside(self) -> Dungeon | None:
        """The dungeon the character is in (among its monsters), ``None`` outside."""
        x, y, _ = self.session.position
        return self.catalog.dungeon_at(x, y)

    def in_hall(self) -> Dungeon | None:
        x, y, z = self.session.position
        return self.catalog.in_hall(x, y, z)

    def choose(self, level: int, kinds: tuple[str, ...] = ("necro", "cata")) -> Dungeon | None:
        """The dungeon to go to: of the right level, open to the character, not long ago refused, the nearest first."""
        now = time.time()
        x, y, _ = self.session.position
        fit = [d for d in self.catalog.fitting(level, kinds)
               if self.cycle.opens(d.kind) is not False and now - self.refused.get(d.name, 0.0) > REFUSAL_S]
        if not fit:
            return None
        # the level first, then the way: within three levels of the best fit the nearer one
        best = abs(fit[0].levels[1] - level)
        close = [d for d in fit if abs(d.levels[1] - level) <= best + 3]
        return min(close, key=lambda d: math.hypot(d.pool.x - x, d.pool.y - y))

    # -- in --------------------------------------------------------------------------------------------------------

    def enter(self, d: Dungeon) -> bool:
        """Go to ``d``, dive down to its gatekeeper and get in; ``True`` once the character stands inside."""
        s = self.session
        self.refusal = ""
        if self.inside() is d:
            return True
        if self.in_hall() is not d:
            if not self.dive(d):
                return False
        dialog = self.traveller.visit(d.entrance_keeper, by_foot=True)
        link = self.talker.choose(dialog, rf"_{d.kind} \d")
        if link is None:
            self.refusal = "the gatekeeper has no way in"
            return False
        teleports, asked = s.world.teleports, time.time()
        answer = self.talker.follow(link, expect=lambda: s.world.teleports > teleports or (
            s.dialog is not None and s.dialog.received >= asked), timeout=8.0)
        if s.world.teleports > teleports:
            s.idle(2.0)
            self.journal.write("entered", dungeon=d.name, period=self.cycle.period, cabal=self.cycle.cabal)
            log.info("In %s", d.title)
            return True
        self.refused[d.name] = time.time()
        self.refusal = "refused: " + (html_text(answer.html)[:80] if answer else "no answer")
        self.journal.write("refused", dungeon=d.name, period=self.cycle.period, cabal=self.cycle.cabal,
                           text=self.refusal)
        log.info("%s: %s", d.title, self.refusal)
        return False

    def dive(self, d: Dungeon) -> bool:
        """From wherever the character is to the hall of ``d``'s gatekeeper, under water from the pool on."""
        s, t = self.session, self.traveller
        edge = self._edge(d)
        if edge is None:
            self.refusal = "no way to the pool"
            return False
        if s.distance(edge.x, edge.y) > 1500 and not t.reach(edge, arrive=600):
            self.refusal = "the way to the pool failed"
            return False
        if not t.walk(edge, arrive=60, timeout=120):
            self.refusal = "not at the pool's edge"
            return False
        deaths = s.world.events.deaths
        log.info("Diving into %s", d.title)
        self.journal.write("dive", dungeon=d.name)
        start = Point(*s.position)
        for leg in self._legs(d, start):
            self._swim(leg)
            if s.world.dead or s.world.events.deaths > deaths:
                self.refusal = "drowned" if s.world.dead else "died under water"
                self.journal.write("dive_failed", dungeon=d.name, why=self.refusal)
                return False
        s.idle(1.0)
        ok = self.in_hall() is d
        if not ok:
            self.refusal = f"not in the hall after the dive: {s.position}"
            self.journal.write("dive_failed", dungeon=d.name, why=self.refusal)
        return ok

    def _edge(self, d: Dungeon) -> Point | None:
        """The ground at the pool's edge that the geodata reaches: the dive starts there."""
        if d.name in self._edges:
            return self._edges[d.name]
        geomap = self.traveller.nav.geomap
        if geomap is None:
            return d.pool
        for r in range(64, EDGE_RANGE, 64):
            for k in range(16):
                a = k * math.pi / 8
                x, y = int(d.pool.x + r * math.cos(a)), int(d.pool.y + r * math.sin(a))
                z = geomap.height_near(x, y, d.pool.z)
                if z is not None and abs(z - d.pool.z) < EDGE_HEIGHT:
                    self._edges[d.name] = Point(x, y, z)
                    return self._edges[d.name]
        return None

    def _depth(self, d: Dungeon) -> int:
        """How deep the dive goes along the tunnel: in its middle, under the hall's floor."""
        t = d.tunnel
        return int(max(t.z0 + 150, min(t.z1, d.hall.z) - 200))

    def _legs(self, d: Dungeon, start: Point) -> list[Point]:
        """The clicks of the dive: into the pool, straight down the shaft, along the tunnel, up onto the hall's floor."""
        sh, tu = d.shaft, d.tunnel
        # the tunnel's end towards the hall, and its side facing the shaft
        end = (min(max(d.hall.x, tu.x0), tu.x1), min(max(d.hall.y, tu.y0), tu.y1))
        mouth = (min(max(end[0], sh.x0 + WALL), sh.x1 - WALL), min(max(end[1], sh.y0 + WALL), sh.y1 - WALL))
        if math.dist(mouth, (d.pool.x, d.pool.y)) < MIN_SIDE:
            # never straight down: the server does not move a swimmer without a step sideways
            k = MIN_SIDE / max(math.dist(mouth, end), 1.0)
            mouth = (int(mouth[0] + (end[0] - mouth[0]) * k), int(mouth[1] + (end[1] - mouth[1]) * k))
        depth = self._depth(d)
        legs = [Point(d.pool.x, d.pool.y, d.pool.z - 30)]
        legs.append(Point(*mouth, depth))
        x, y = mouth
        length = math.dist(mouth, end)
        for k in range(1, int(length // LEG_SIDE) + 2):
            share = min(k * LEG_SIDE / max(length, 1.0), 1.0)
            legs.append(Point(int(x + (end[0] - x) * share), int(y + (end[1] - y) * share), depth))
            if share >= 1.0:
                break
        # out of the water onto the floor just past the end of the tunnel
        floor = d.hall.z
        geomap = self.traveller.nav.geomap
        if geomap is not None:
            floor = geomap.height_near(*end, d.hall.z) or d.hall.z
        dx, dy = d.hall.x - end[0], d.hall.y - end[1]
        step = 150 / max(math.hypot(dx, dy), 1.0)
        legs.append(Point(int(end[0] + dx * step), int(end[1] + dy * step), floor))
        return legs

    def _swim(self, to: Point) -> None:
        """One click under water and the wait until it is swum."""
        s = self.session
        char = s.char
        here = s.motion.destination if s.motion is not None else s.position
        speed = float(getattr(char, "swim_run_spd", 0) or SWIM_SPEED) * float(getattr(char, "move_multiplier", 1.0) or 1.0)
        speed *= s.cfg.server_speed
        length = math.dist(here, (to.x, to.y, to.z))
        s.send(packets.build_move_to_location(to.x, to.y, to.z, *map(int, here)))
        s.idle(max(length / max(speed, 1.0) * LEG_SLACK, LEG_MIN_S))

    # -- out -------------------------------------------------------------------------------------------------------

    def leave(self) -> bool:
        """Out of the dungeon (or its hall) to the surface: a Scroll of Escape, else the gatekeeper and the dive back."""
        s = self.session
        d = self.inside() or self.in_hall()
        if d is None:
            return True
        if s.item_count(SCROLL_OF_ESCAPE) and self.traveller.escape():
            self.journal.write("left", dungeon=d.name, how="scroll")
            return True
        if self.inside() is d:
            dialog = self.traveller.visit(d.exit_keeper, by_foot=True)
            link = self.talker.choose(dialog, r"_exit \d")
            teleports = s.world.teleports
            if link is None or self.talker.follow(link, expect=lambda: s.world.teleports > teleports, timeout=8.0) is None \
                    and s.world.teleports == teleports:
                self.refusal = "the exit gatekeeper does not let out"
                return False
            s.idle(2.0)
        # from the hall up the way the character came
        legs = list(reversed(self._legs(d, Point(*self._edge(d) or d.pool))))[1:]
        edge = self._edge(d) or d.pool
        for leg in [*legs, Point(edge.x, edge.y, edge.z)]:
            self._swim(leg)
            if s.world.dead:
                return False
        self.journal.write("left", dungeon=d.name, how="dive")
        return self.in_hall() is None and self.inside() is None

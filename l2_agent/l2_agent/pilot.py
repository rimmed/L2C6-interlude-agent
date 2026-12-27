"""
One player at several game windows: the main character plays its plan, the windows beside it (buffers) are served
from its packet pump.

The pilot hangs itself among the main session's tickers, so every wait of the main character (``Session.wait_until``,
``idle``) also serves the other windows, every ``SERVE_S`` or so; a window never waits itself. The windows enter the
game one after another, a few seconds apart as a person starts the clients; at most ``max_per_ip`` connections of the
process go to one server (the server limits them per address when it is told to). When the main character leaves,
all windows leave with it.
"""

from __future__ import annotations

import contextvars
import logging
import math
import random
import time
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass

from l2_client import packets

from . import logctx, parking
from .knowledge import Point
from .session import Session
from .window import CONNECTING, DOWN, UP, Window

log = logging.getLogger(__name__)

#: seconds between two servings of the windows (drawn anew each time)
SERVE_S = (0.1, 0.25)
#: seconds between two windows entering the game
LOGIN_GAP_S = (1.0, 3.0)
#: connections of one process to one server address at most (the main window counts)
MAX_PER_IP = 50
#: a summary of the servings goes to the log this often
REPORT_S = 600.0
#: the main character's way is noted this often and kept this long
TRAIL_EVERY_S, TRAIL_S = 1.0, 120.0
#: it hunts round a place when it stayed within this of it for this long ...
SETTLED_RADIUS, SETTLED_S = 900.0, 35.0
#: ... and has left the place when it is this far from it
LEFT_RADIUS = 1700.0
#: a parking spot serves a centre this close to the one it was found for; none found: try again after this long
SAME_CENTRE, NO_SPOT_AGAIN_S = 800.0, 60.0
#: the compass zone of a town (peace): nothing attacks there
PEACE_ZONE = 0x0C
#: aggressive spawns this far round the centre are asked for
SPAWN_MARGIN = 3500.0
#: a jump told of (``Lead.leaving``) belongs to the teleport that follows within this long; the jumps kept
ANNOUNCED_S, ROUTE_KEPT = 60.0, 30
#: a window this close to the main character has caught up with it
CAUGHT_UP = 2500.0


@dataclass
class Departure:
    """
    A jump of the main character: ``gatekeeper`` (``npc_id`` to ``destination`` of its list ``listing`` for ``fee``),
    ``escape`` (a Scroll of Escape, and any teleport nobody told of: a respawn in town, a GM) or ``unstuck``.
    ``start`` is where it stood (beside the gatekeeper), ``end`` where it came out.
    """

    kind: str
    start: Point
    end: Point | None = None
    npc_id: int = 0
    destination: str = ""
    listing: str | None = None
    fee: int = 0
    at: float = 0.0


class Lead:
    """The main character as its windows see it: where it is and whether it stays round a place."""

    def __init__(self):
        self.session: Session | None = None
        self.trail: deque[tuple[float, int, int, int]] = deque()
        self._noted = 0.0
        self._centre: Point | None = None
        #: its jumps (:class:`Departure`) and how many there were before the kept ones; the one told of, not yet made
        self.route: list[Departure] = []
        self.dropped = 0
        self.pending: Departure | None = None
        self._teleports: int | None = None

    @property
    def jumps(self) -> int:
        """How many jumps the main character made: a window that replayed this many is with it."""
        return self.dropped + len(self.route)

    def since(self, jumps: int) -> list[Departure]:
        """The jumps after the first ``jumps`` (those dropped already are lost: the window cannot follow those)."""
        return self.route[max(0, jumps - self.dropped):]

    def leaving(self, departure: Departure) -> None:
        """The main character is about to jump (its traveller tells): what kind of jump the next teleport is."""
        departure.at = time.time()
        self.pending = departure

    def note(self, now: float) -> None:
        s = self.session
        if s is None or s.world is None:
            return
        self._jumped(now)
        if now - self._noted < TRAIL_EVERY_S:
            return
        self._noted = now
        x, y, z = s.position
        self.trail.append((now, int(x), int(y), int(z)))
        while self.trail and self.trail[0][0] < now - TRAIL_S:
            self.trail.popleft()

    def _jumped(self, now: float) -> None:
        s = self.session
        teleports = s.world.teleports
        if self._teleports is None or teleports < self._teleports:  # a new session
            self._teleports = teleports
            return
        if teleports == self._teleports:
            return
        self._teleports = teleports
        here = self.position()
        pending, self.pending = self.pending, None
        if pending is not None and now - pending.at <= ANNOUNCED_S:
            jump = pending
        else:  # a respawn, a scroll read by someone else's order...: the nearest town is the best guess
            last = self.trail[-1] if self.trail else None
            jump = Departure("escape", Point(last[1], last[2], last[3]) if last else here, at=now)
        jump.end = here
        self.route.append(jump)
        if len(self.route) > ROUTE_KEPT:
            self.dropped += len(self.route) - ROUTE_KEPT
            del self.route[:-ROUTE_KEPT]
        self.trail.clear()
        self._centre = None
        log.info("The main character jumped (%s%s) to %s", jump.kind, f" to {jump.destination}" if jump.destination else "", here)

    def position(self) -> Point | None:
        s = self.session
        if s is None or s.world is None:
            return None
        return Point(*(int(v) for v in s.position))

    def town(self) -> bool:
        return self.session is not None and self.session.compass_zone == PEACE_ZONE

    def centre(self, now: float) -> Point | None:
        """The place the main character hunts round, ``None`` while it is on the move."""
        here = self.position()
        if here is None:
            return None
        if self._centre is not None and self._centre.distance(here.x, here.y) <= LEFT_RADIUS:
            return self._centre
        self._centre = None
        recent = [t for t in self.trail if t[0] >= now - SETTLED_S]
        if not recent or now - recent[0][0] < SETTLED_S - 2 * TRAIL_EVERY_S:
            return None
        mx, my = sum(t[1] for t in recent) / len(recent), sum(t[2] for t in recent) / len(recent)
        if max(math.hypot(t[1] - mx, t[2] - my) for t in recent) > SETTLED_RADIUS \
                or math.hypot(here.x - mx, here.y - my) > SETTLED_RADIUS:
            return None
        self._centre = Point(int(mx), int(my), recent[-1][3])
        log.info("The main character stays round %s", self._centre)
        return self._centre


class Pilot:
    """The windows beside the main character, served from its pump."""

    def __init__(self, windows: list[Window], max_per_ip: int = MAX_PER_IP, rng: random.Random | None = None,
                 role=None, geo=None):
        self.windows = windows
        self.max_per_ip = max_per_ip
        self.rng = rng or random.Random()
        self.main: Session | None = None
        self.lead = Lead()
        #: the geodata of the windows (not the main character's: its caches are not shared between threads) and the
        #: thread their route searches run on
        self.geo = geo
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="windows-geo")
        #: the parking spot: (centre, spot or None, when found); a search under way: (centre, future)
        self._spot: tuple[Point, Point | None, float] | None = None
        self._spot_search: tuple[Point, Future] | None = None
        self.banned: list[Point] = []
        #: buffers that were attacked: (when, window account, attacker ids), for the main character to answer
        self.calls: deque[tuple[float, str, list]] = deque(maxlen=20)
        #: the main character asks for its buffs: {id, target (its object id), wanted (Buff list), at}; the request
        #: each buffer finished last (window account -> id)
        self.request: dict | None = None
        self.done: dict[str, int] = {}
        #: skills a buffer sent that never started (no weapon for it, not learned...): skill id -> when
        self.failed: dict[int, float] = {}
        #: the window the main character is trading with (``l2_agent.escort``): it stands still meanwhile (the server
        #: cancels a trade of characters more than 150 apart)
        self.trading: str | None = None
        self._requests = 0
        #: the MP the craft of the main character still takes (``l2_agent.craft.mana.ManaNeed``), while it is at work
        self.mana = None
        if role is not None:
            for w in windows:
                w.make_role = lambda window, role=role: role(window, self)
        self._busy = False
        self._next = 0.0
        self._last_login = 0.0
        self._login_gap = 0.0
        #: the longest pause between two servings since the last report, and the servings
        self.max_gap = 0.0
        self.served = 0
        self._served_at = 0.0
        self._report_at = time.time()
        self._started = False

    # ------------------------------------------------------------------
    # The main window
    # ------------------------------------------------------------------

    def attach(self, session: Session) -> None:
        """Serve the windows from ``session``'s pump (the main character's, after each time it entered the game)."""
        self.main = session
        self.lead.session = session
        self.lead.trail.clear()
        if self.serve not in session.tickers:
            session.tickers.append(self.serve)
        logctx.set_default(session.cfg.account)
        if not self._started:
            self._started = True
            now = time.time()
            self._last_login = now  # the main window entered just now
            self._login_gap = self.rng.uniform(*LOGIN_GAP_S)
        for w in self.windows:
            w.pilot = session.cfg.account

    def join(self, window: Window, role) -> None:
        """One more window for a while; it enters the game at the next servings."""
        window.make_role = lambda w: role(w, self)
        self.windows.append(window)

    def part(self, window: Window) -> None:
        """``window`` leaves the game for good."""
        if window.state in (UP, CONNECTING):
            window.leave()
        self.windows.remove(window)

    def leave_all(self) -> None:
        """Every window leaves the game (the main character left)."""
        self.pool.shutdown(wait=False, cancel_futures=True)
        for w in self.windows:
            if w.state in (UP, CONNECTING):
                w.leave()
                time.sleep(self.rng.uniform(0.3, 1.2))  # one window after another, as a person closes them

    # ------------------------------------------------------------------
    # Serving
    # ------------------------------------------------------------------

    def serve(self, now: float) -> None:
        """Serve every window that is up and let the next one enter the game when it is time; never waits."""
        if self._busy or now < self._next:
            return
        self._busy = True
        try:
            if self._served_at:
                self.max_gap = max(self.max_gap, now - self._served_at)
            self._served_at = now
            self.served += 1
            self.lead.note(now)
            for w in self.windows:
                if w.state == UP:
                    w.serve(now)
            if self.main is not None:
                self.main.own_windows = {w.session.conn.character_name.lower() for w in self.windows
                                         if w.state == UP and getattr(w, "session", None) is not None
                                         and getattr(w.session, "conn", None) is not None}
            self._clan_invites()
            self._enter_next(now)
            if now - self._report_at >= REPORT_S:
                self._report(now)
        finally:
            self._busy = False
            self._next = now + self.rng.uniform(*SERVE_S)

    def _clan_invites(self) -> None:
        """A window takes the invitation of its main character into the clan: the player's characters keep together."""
        main = self.main
        if main is None:
            return
        for w in self.windows:
            clan = getattr(getattr(w, "session", None), "clan", None) if w.state == UP else None
            invite = clan.invite if clan is not None else None
            if invite and invite["requester_id"] == main.char.object_id:
                w.session.send(packets.build_answer_join_pledge(True))
                w.session.clan.invite = None

    def clanless(self) -> list[tuple[str, int]]:
        """The windows in sight of the main character that are in no clan: (name, object id)."""
        main = self.main
        if main is None:
            return []
        return [(w.session.conn.character_name, w.session.char.object_id) for w in self.windows
                if w.state == UP and w.session is not None and not w.session.clan.in_clan
                and w.session.char.object_id in main.players]

    def _enter_next(self, now: float) -> None:
        if any(w.state == CONNECTING for w in self.windows) or now - self._last_login < self._login_gap:
            return
        address = self.main.cfg.server_ip if self.main is not None else None
        online = 1 + sum(w.state in (UP, CONNECTING) and w.login.server_ip == address for w in self.windows)
        for w in self.windows:
            if w.state == DOWN and now >= w.next_try:
                if w.login.server_ip == address and online >= self.max_per_ip:
                    continue
                self._last_login, self._login_gap = now, self.rng.uniform(*LOGIN_GAP_S)
                w.enter(now)
                return

    # ------------------------------------------------------------------
    # The parking spot (shared by the buffers)
    # ------------------------------------------------------------------

    def spot_for(self, centre: Point, now: float) -> Point | None:
        """The parking spot round ``centre``; ``None`` while it is being found or when there is none."""
        if self._spot is not None and self._spot[0].distance(centre.x, centre.y) <= SAME_CENTRE:
            if self._spot[1] is not None or now - self._spot[2] < NO_SPOT_AGAIN_S:
                return self._spot[1]
        if self._spot_search is not None:
            at, future = self._spot_search
            if not future.done():
                return None
            self._spot_search = None
            try:
                found = future.result()
            except Exception as e:  # noqa: BLE001
                log.warning("Parking spot search failed: %s", e)
                found = None
            self._spot = (at, found.point if found else None, now)
            log.info("Parking spot round %s: %s", at, f"{found.point}, {found.clearance:.0f} clear" if found else "none")
            if at.distance(centre.x, centre.y) <= SAME_CENTRE:
                return self._spot[1]
        spawns, seen, players = self._dangers(centre)
        search = self.pool.submit(contextvars.copy_context().run, parking.choose, self.geo, centre, spawns, seen,
                                  players, list(self.banned), self.lead.town(), random.Random())
        self._spot_search = (centre, search)
        return None

    def no_spot(self, centre: Point) -> bool:
        """No safe spot round ``centre`` was found."""
        return (self._spot is not None and self._spot[1] is None
                and self._spot[0].distance(centre.x, centre.y) <= SAME_CENTRE)

    def ban(self, point: Point) -> None:
        """A buffer was attacked here: the spot is given up and the next one kept off it."""
        self.banned.append(point)
        del self.banned[:-20]
        if self._spot is not None and self._spot[1] is not None \
                and self._spot[1].distance(point.x, point.y) < parking.BANNED:
            self._spot = None

    def call_for_help(self, window: Window, attackers: list) -> None:
        """A buffer is attacked: the main character may take the attacker on (``l2_agent.buffrun``)."""
        self.calls.append((time.time(), window.account, attackers))

    # ------------------------------------------------------------------
    # The buffs (``l2_agent.buffrun`` asks, ``l2_agent.buffer`` casts)
    # ------------------------------------------------------------------

    def buffers(self) -> list[Window]:
        return [w for w in self.windows if w.up and hasattr(w.role, "offer")]

    # ------------------------------------------------------------------
    # Journeys (``l2_agent.escort`` on the main character's side, ``l2_agent.windowtrip`` on the windows')
    # ------------------------------------------------------------------

    def stranded(self) -> list[Window]:
        """Windows that could not follow the main character's jumps."""
        return [w for w in self.buffers() if getattr(w.role, "stranded", False)]

    def caught_up(self) -> bool:
        """Every window that can follow made the main character's jumps and is close to it."""
        here = self.lead.position()
        if here is None:
            return True
        for w in self.buffers():
            role = w.role
            if getattr(role, "stranded", False):
                continue
            if getattr(role, "jumps", self.lead.jumps) < self.lead.jumps or w.session.distance(here.x, here.y) > CAUGHT_UP:
                return False
        return True

    def companions(self) -> list[dict]:
        """The windows as the main character's mind sees them: its own other characters."""
        here = self.lead.position()
        out = []
        for w in self.windows:
            if not w.up:
                continue
            s = w.session
            x, y, _ = s.position
            out.append({"name": s.conn.character_name, "class_id": s.char.class_id, "level": s.char.level,
                        "role": "buffer" if hasattr(w.role, "offer") else "window",
                        "state": getattr(w.role, "state", None), "adena": s.adena,
                        "distance": round(math.hypot(x - here.x, y - here.y)) if here else None})
        return out

    def ready_buffers(self) -> list[Window]:
        return [w for w in self.buffers() if w.role.ready]

    def offered(self, mystic: bool) -> list:
        """What the buffers that are ready can cast on the main character."""
        out = {}
        for w in self.ready_buffers():
            for b in w.role.offer:
                out.setdefault(b.skill_id, b)
        return list(out.values())

    def gather_point(self, windows: list[Window]) -> Point | None:
        """Where the main character goes for its buffs: among the buffers."""
        spots = [w.session.position for w in windows]
        if not spots:
            return None
        x, y = sum(p[0] for p in spots) / len(spots), sum(p[1] for p in spots) / len(spots)
        return Point(int(x), int(y), int(spots[0][2]))

    def request_buffs(self, target: int, wanted: list) -> None:
        self._requests += 1
        self.request = {"id": self._requests, "target": target, "wanted": list(wanted), "at": time.time(),
                        "buffers": [w.account for w in self.ready_buffers()]}

    def request_done(self) -> bool:
        r = self.request
        return r is not None and all(self.done.get(a) == r["id"] for a in r["buffers"]
                                     if any(w.account == a and w.up for w in self.windows))

    def end_request(self) -> None:
        self.request = None

    def _dangers(self, centre: Point) -> tuple[list, list, list]:
        """The aggressive spawns round ``centre``, the aggressive monsters and the players the windows see."""
        main = self.main
        spawns = []
        if main is not None:
            a = Point(centre.x - 1, centre.y - 1, centre.z)
            spawns = main.knowledge.threats(a, centre, 0, SPAWN_MARGIN)
        seen, players = {}, {}
        for s in [main] + [w.session for w in self.windows if w.state == UP]:
            if s is None or s.world is None:
                continue
            for oid, m in s.world.char.radar.entries.items():
                npc = s.knowledge.npc(m.get("npc_id")) if m.get("npc_id") is not None else None
                if npc is not None and npc.get("is_aggressive"):
                    seen[oid] = (m["x"], m["y"], m["z"])
            players.update(s.players)
        return spawns, list(seen.values()), list(players.values())

    def _report(self, now: float) -> None:
        states = ", ".join(f"{w.account} {w.state}" for w in self.windows)
        log.info("Windows: %s; %d servings, the longest pause %.1f s", states, self.served, self.max_gap)
        stats = self.geo.stats() if self.geo is not None and hasattr(self.geo, "stats") else {}
        if stats:
            log.info("Route searches so far: %s", "; ".join(
                f"{name} {n} in {sec:.1f} s ({failed} found no way, {failed_s:.1f} s)"
                for name, (n, sec, failed, failed_s) in sorted(stats.items())))
        self._report_at, self.served, self.max_gap = now, 0, 0.0

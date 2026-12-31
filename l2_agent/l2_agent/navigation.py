"""
Walking to a point. The agent plans the whole way on the geodata (``geomap.py``) and walks its turns; without
geodata the server's own path finding bends each move. Moves go in legs of at most ``leg`` units (the server refuses
far ones); when the character does not get closer it tries a detour, then plans again.
"""

from __future__ import annotations

import logging
import math
import random
import time
from typing import Callable
from dataclasses import dataclass

from l2_client import packets

from .density import HIGH
from .geomap import GeoMap
from .journal import FAILED, INTERRUPTED, OK
from .knowledge import Point
from .lane import LaneShaper
from .session import Session
from .waytaste import Trip

log = logging.getLogger(__name__)

#: the trail keeps a spot every this many units, the last ``TRAIL_LENGTH`` of them
TRAIL_STEP = 250.0
TRAIL_LENGTH = 40
#: walks shorter than this go straight; longer ones follow a geodata route (a short one too: into a shop)
ROUTE_MIN = 150.0
#: a turn of a route counts as reached this close when the way on is clear from there, or the character stands there ...
TURN_ARRIVE = 20.0
TURN_EXACT = 4.0
#: ... or within this range, once the straight way to the next turn is clear
PASS_RANGE = 250.0
#: after a respawn farther than this from the target the walk ends
FAR_OFF = 6000.0
#: without a way on the geodata only a target this near is still walked at straight
BLIND_WALK = 2500.0
#: a spot this much higher or lower ...
LEVEL_DZ = 350.0
#: ... and less than this many times as far away (along the ground) lies on another floor, or under a cliff: no walk
#: leads there but over stairs the geodata would know of, or a gatekeeper (the Ivory Tower, Rune's temple and guild)
LEVEL_SLOPE = 2.0
#: sitting down and standing up take the server 2.5 s (Player.sitDown, standUp): until then it takes no other stance and no
#: walk, and after standing up it forgets what was ordered meanwhile
STANCE_S = 2.7
#: a walk given less time than this is one step of a longer one (following a party): its end is nothing to warn of
SHORT_WALK_S = 5.0
#: walks shorter than this take no notice of aggressive monsters
DANGER_MIN = 1200.0
#: how many levels below the character an aggressive monster still counts as a match for it
WARY = 5
#: ... and from level HIGH on: 2026-12-28 most of those who died alone there were walking, among monsters up to six levels
#: lower and those that help them
HIGH_WARY = 10
#: plans of one walk without progress before it fails
REPLANS = 3
#: walks that ended this near one another ended on one spot ...
HELD = 10.0
#: ... and so many of them in a row, over so many seconds, ask whether the server lets the character do anything at all
HELD_WALKS, HELD_S = 4, 40.0
#: ... which is asked again there after this long
HELD_AGAIN_S = 600.0


class Frozen(Exception):
    """The server ignores whatever the character does, walking too: only a new login helps, as it does a player."""


def other_level(a: Point, b: Point) -> bool:
    """Whether ``b`` is on another floor than ``a``: far above or below it, and close by along the ground."""
    dz = abs(a.z - b.z)
    return dz > LEVEL_DZ and a.distance(b.x, b.y) < LEVEL_SLOPE * dz


@dataclass
class NavConfig:
    """Leg length and stuck detection of a walk."""

    leg: float = 2500.0
    #: a leg is re-sent when the character stands still this long short of its end
    stall_s: float = 2.5
    #: progress (units) that counts as moving
    min_progress: float = 40.0
    detours: int = 6
    #: ... of a walk straight on to where the geodata knows no way: it is wrong at times, but a wall stays a wall
    blind_detours: int = 2
    #: a stalled walk sends its move again this often at most
    resend_s: float = 1.0
    detour_offset: float = 600.0


def describe_walk(walker, target: Point, *_args, **_kw) -> dict:
    return {"to": [target.x, target.y, target.z], "start": list(walker.session.position)}


def judge_walk(walker, arrived: bool, details: dict) -> tuple[str, str]:
    s, (x, y, _) = walker.session, details["to"]
    details["left"] = round(s.distance(x, y))
    if arrived:
        return OK, ""
    if s.world.dead or walker.interrupted:
        return INTERRUPTED, "dead" if s.world.dead else "interrupted"
    return FAILED, "not there"


class Navigator:
    """Walks the character to points, with detours when it is stuck."""

    def __init__(self, session: Session, cfg: NavConfig | None = None, rng: random.Random | None = None,
                 geomap: GeoMap | None = None):
        self.session = session
        #: the agent's own path finding; without it the server's (which misses some ways) is all there is
        self.geomap = geomap
        if geomap is not None:
            session.ground = geomap.height_near
            session.tracker.order_end = geomap.last_free
        self.cfg = cfg or NavConfig()
        self.rng = rng or random.Random()
        #: places where the agent got stuck (for the exploration report)
        self.stuck_spots: list[tuple[int, int, int]] = []
        #: spots the character walked through, newest last: known ways back out of a dead end
        self.trail: list[Point] = []
        #: a long walk keeps away from the aggressive monsters down to so many levels below the character
        self.wary = WARY
        #: the journey under way, walked to the player's taste (:class:`.travel.Traveller` sets it for its long walks);
        #: ``None``: the shortest way
        self.trip: Trip | None = None
        self._lanes = LaneShaper(geomap) if geomap is not None else None
        self._teleports = session.world.teleports if session.world is not None else 0
        self._leg_at = 0.0
        #: the walk under way: its turns and its end, empty: none (:mod:`.sight`)
        self.going: list[Point] = []
        #: the last walk was stopped on purpose (by its ``interrupt`` or a respawn far away), not by the ground
        self.interrupted = False
        #: where the walks ended one after another, since when, how many; until when it is not asked there again
        self._held: tuple[tuple[int, int, int], float, int] | None = None
        self._held_quiet = 0.0
        #: the last :meth:`move_to` had the character take a step at all: without a way on the map it does not
        self.stepped = False

    def move_to(self, target: Point, arrive: float = 120.0, timeout: float = 600.0,
                interrupt=None, route: list[Point] | None = None) -> bool:
        """
        Walk until within ``arrive`` of ``target``, along the geodata path when there is one. ``interrupt()`` is asked
        every tick; when it returns ``True`` the walk stops (e.g. a monster attacks) and ``False`` is returned, as on
        death, timeout or when stuck. What to do about it is the caller's matter (:meth:`travel.Traveller.walk`).
        ``route``: the turns of a way the caller knows already, for the first try.
        """
        before, self.going = self.going, [*(route or ()), target]
        try:
            return self._move_to(target, arrive, timeout, interrupt, route)
        finally:
            self.going = before

    def _move_to(self, target: Point, arrive: float, timeout: float, interrupt, route: list[Point] | None) -> bool:
        s = self.session
        self.interrupted = self.stepped = False
        deadline = time.time() + timeout
        replans = 0
        teleports = s.world.teleports
        while replans < REPLANS:
            if s.world.teleports != teleports and s.distance(target.x, target.y) > FAR_OFF:
                # died and respawned in a town: whoever sent the character may know a better way back than on foot
                self.interrupted = True
                return False
            before = s.distance(target.x, target.y)
            if before <= arrive:
                return True
            if not route:
                route = self._route(target) if before > ROUTE_MIN else None
            if not route and self.geomap is not None and (before > BLIND_WALK or other_level(Point(*s.position), target)):
                return False  # no way there: not even straight on, to another floor
            if not route:
                blind = self.geomap is not None and before > ROUTE_MIN
                return self._walk(target, arrive, deadline - time.time(), interrupt,
                                  self.cfg.blind_detours if blind else self.cfg.detours)
            self.going = [*route, target]
            # a stall first means another plan; detours off the route are the last try
            if self._follow(route, target, arrive, deadline, interrupt, 0 if replans < REPLANS - 1 else 2):
                return True
            if self.interrupted or s.world.dead or time.time() >= deadline:
                return False
            route = None
            # a stall on the way: plan again from where the character is; real progress earns new tries
            replans = 0 if s.distance(target.x, target.y) < before - 500 else replans + 1
        return False

    def _follow(self, route: list[Point], target: Point, arrive: float, deadline: float, interrupt,
                detours: int) -> bool:
        """
        Walk the turns of ``route``, then up to ``target``. Like a player who clicks ahead, the character heads for
        the next turn as soon as the way to it is clear, instead of touching every turn.
        """
        s = self.session

        def near() -> bool:
            return s.distance(target.x, target.y) <= arrive

        turn: Point | None = None  # the last one
        for point, after in zip(route, [*route[1:], None]):
            def passed(after=after) -> bool:
                return near() or (after is not None and all(self.geomap.straight(p, after) for p in self._whereabouts()))

            def walk_on(point: Point, passed=None) -> bool:
                # right onto the turn: next to a wall the way on may be open from its cell only
                if self._walk(point, TURN_EXACT, min(deadline - time.time(), 90.0), interrupt, detours, passed):
                    return True
                return not self.interrupted and not s.world.dead and s.distance(point.x, point.y) <= TURN_ARRIVE

            if not walk_on(point, passed):
                # cut the corner too early? Once more over the turn itself
                if self.interrupted or s.world.dead or turn is None or not (walk_on(turn) and walk_on(point, passed)):
                    return False
            turn = point
            if near():
                return True
        # the route ends at the reachable cell nearest to the target: the server may still get closer
        return self._walk(target, arrive, min(deadline - time.time(), 30.0), interrupt, 1)

    def _whereabouts(self) -> list[Point]:
        """Where the server may have the character now: its own count runs a little behind or ahead of this one."""
        s, now = self.session, time.time()
        here = Point(*s.position)
        if s.motion is None or s.motion.arrived(now):
            return [here]
        return [here, *(Point(*s.motion.position(now + shift)) for shift in (-0.35, 0.2))]

    def _route(self, target: Point) -> list[Point] | None:
        if self.geomap is None:
            return None
        x, y, z = self.session.position
        started = time.time()
        here = Point(x, y, z)
        # a longer walk keeps away from the aggressive monsters that are a match for the character
        route = self.way(here, target)
        if route:
            log.info("Route to %s: %d turn(s), %.1fs", target, len(route), time.time() - started)
        return route

    def way(self, start: Point, target: Point) -> list[Point] | None:
        """The turns from ``start`` to ``target`` as the character would walk them; ``None``: no way."""
        s = self.session
        wary = max(self.wary, HIGH_WARY) if s.char.level >= HIGH else self.wary
        danger = s.knowledge.threats(start, target, s.char.level - wary, company=wary > WARY,
                                       spread=self.trip is not None) \
            if start.distance(target.x, target.y) > DANGER_MIN else ()
        if self.trip is None:
            return self.geomap.find_path(start, target, danger)
        route = self.geomap.find_path(start, target, danger, self.trip)
        return route and self._lanes.shape(start, route, self.trip, danger)

    def _walk(self, target: Point, arrive: float, timeout: float, interrupt, max_detours: int,
              passed: Callable[[], bool] | None = None) -> bool:
        """
        A straight walk to ``target`` (the server may still bend it), with detours when it stalls. ``passed()`` ends it
        early, asked when the character is close to the target.
        """
        s, cfg = self.session, self.cfg
        deadline = time.time() + max(timeout, 1.0)
        detours = 0
        best = s.distance(target.x, target.y)
        waypoint: Point | None = None
        self.stepped = True
        self._send_leg(target)
        last_progress = time.time()  # after the first leg: it may have had to stand up first
        while time.time() < deadline:
            s.pump(0.1)
            if interrupt is not None and interrupt():
                self.interrupted = True
                return False
            self.interrupted = False
            if s.world.dead:
                return False
            self._note_trail()
            dist = s.distance(target.x, target.y)
            if dist <= arrive or (passed is not None and dist <= PASS_RANGE and passed()):
                return True
            if waypoint is not None and s.distance(waypoint.x, waypoint.y) <= arrive:
                waypoint = None
                self._send_leg(target)
            if dist < best - cfg.min_progress:
                best, last_progress = dist, time.time()
            moving = s.motion is not None and not s.motion.arrived(time.time())
            if not moving and time.time() - last_progress > 0.6 and time.time() - self._leg_at >= cfg.resend_s:
                # once a second at most: each move makes the server search a path (250 agents sending one every
                # tick of 0.1 s while stalled kept its packet threads busy)
                self._send_leg(waypoint or target)
            if time.time() - last_progress > cfg.stall_s * (1 + detours):
                if detours >= max_detours:
                    self.stuck_spots.append(s.position)
                    log.warning("Stuck at %s on the way to %s (%.0f left)", s.position, target, dist)
                    self._note_held()
                    return False
                detours += 1
                # Odd tries go back along the trail (the server finds no path out of some spots its geodata gets
                # wrong, but the way the character came in works), even ones to the side.
                back = self._trail_point(detours)
                waypoint = back if back is not None and detours % 2 else self._detour(target)
                log.info("No progress at %s: detour %d via %s", s.position, detours, waypoint)
                self._send_leg(waypoint)
                last_progress = time.time()
        log.log(logging.INFO if timeout < SHORT_WALK_S else logging.WARNING, "Timeout on the way to %s (%.0f left)", target,
                s.distance(target.x, target.y))
        return False

    def _note_held(self) -> None:
        """
        Another walk ended without a step. After some of them on one spot the character sits down and stands up, as a
        player tries whether the game still hears it: one that stands at a wall does, for one the server holds nothing
        happens, and a new login frees it. 2026-12-31: aden021 stood for 48 minutes where a gatekeeper had put it, every
        step, scroll and /unstuck refused.
        """
        s, now = self.session, time.time()
        spot, since, walks = self._held or (s.position, now, 0)
        if math.dist(spot[:2], s.position[:2]) > HELD:
            spot, since, walks = s.position, now, 0
        self._held = spot, since, walks + 1
        if walks + 1 < HELD_WALKS or now - since < HELD_S or now < self._held_quiet:
            return
        self._held, self._held_quiet = None, now + HELD_AGAIN_S
        if not self._answers():
            raise Frozen(f"neither step nor seat at {s.position}")

    def _answers(self) -> bool:
        """Whether the server takes any stance of the character; it stands afterwards."""
        s = self.session
        s.send(packets.build_appearing())  # had it missed the first one, the character would hang in its teleport
        self._wait_stance()
        for _ in range(2):  # a stun or a blow may be in the way of one
            if s.world.dead:
                return True
            asked = s.stance_at
            s.send(packets.build_request_action_use(0))
            s.wait_until(lambda asked=asked: s.world.dead or s.stance_at > asked, 3.0)
            if s.stance_at > asked:
                log.info("Held at %s: %s", s.position, "it stands at a wall" if s.world.sitting else "it sat")
                self.stand_up()
                return True
        return s.world.dead

    def _note_trail(self) -> None:
        x, y, z = self.session.position
        if not self.trail or self.trail[-1].distance(x, y) >= TRAIL_STEP:
            self.trail.append(Point(x, y, z))
            del self.trail[:-TRAIL_LENGTH]

    def _trail_point(self, detours: int) -> Point | None:
        """A trail spot farther back with each try, at least ``TRAIL_STEP`` away from where the character is."""
        x, y, _ = self.session.position
        behind = [p for p in reversed(self.trail) if p.distance(x, y) >= TRAIL_STEP]
        return behind[min((detours - 1) // 2, len(behind) - 1)] if behind else None

    def stand_up(self) -> None:
        """A sitting character does not walk, and the server refuses its casts, a scroll's too: up, once it has sat down."""
        s = self.session
        if s.world.sitting:
            self._wait_stance()
            s.send(packets.build_request_action_use(0))
            s.wait_until(lambda: not s.world.sitting, 3.0)
        self._wait_stance()

    def _send_leg(self, target: Point) -> None:
        s = self.session
        self.stand_up()
        self._leg_at = time.time()
        if s.world.teleports != self._teleports:  # respawned or teleported: the old trail leads nowhere from here
            self._teleports = s.world.teleports
            self.trail.clear()
        x, y, z = s.position
        dx, dy = target.x - x, target.y - y
        dist = math.hypot(dx, dy)
        if dist > self.cfg.leg:
            share = self.cfg.leg / dist
            tx, ty, tz = int(x + dx * share), int(y + dy * share), int(z + (target.z - z) * share)
        else:
            tx, ty, tz = target.x, target.y, target.z
        s.send(packets.build_move_to_location(tx, ty, tz, x, y, z))

    def _wait_stance(self) -> None:
        """Until the character has finished sitting down or standing up."""
        s = self.session
        left = getattr(s, "stance_at", 0.0) + STANCE_S - time.time()
        if left > 0:
            s.wait_until(lambda: s.world.dead, left)

    def _detour(self, target: Point) -> Point:
        """A point to the side of the straight way, alternating left and right."""
        x, y, z = self.session.position
        angle = math.atan2(target.y - y, target.x - x) + self.rng.choice((-1, 1)) * math.pi / 2
        offset = self.cfg.detour_offset * self.rng.uniform(0.6, 1.4)
        return Point(int(x + math.cos(angle) * offset), int(y + math.sin(angle) * offset), z)

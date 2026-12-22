"""
Walking for a window that has no loop of its own (``l2_agent.window``): it is moved a step each time it is served and
never waits.

The route comes from the geodata like the navigator's (``GeoMap.find_path``), searched on a worker thread of the
process: the search is C behind ctypes, which lets go of the GIL, so even a long one (seconds when there is no way)
does not hold up the main character's pump. The walk then goes from turn to turn with the same move packets as the
navigator; a walk that makes no progress is searched again once, then given up.
"""

from __future__ import annotations

import contextvars
import logging
import math
import time
from concurrent.futures import Executor, Future

from l2_client import packets

from .knowledge import Point

log = logging.getLogger(__name__)

#: a turn is reached this close
TURN_ARRIVE = 40.0
#: the longest leg of one move packet (the server searches its own path for each)
LEG = 1600.0
#: no progress for this long: send the leg again (once a second at most) ...
RESEND_S = 1.0
#: ... and for this long: search the route again, then give up
STALL_S = 5.0
MIN_PROGRESS = 25.0
#: a new goal this close to the current one keeps the walk going (or this share of the way still to go: a follower's
#: goal moves with the one it follows, and every new goal was a new search)
SAME_GOAL, SAME_GOAL_SHARE = 120.0, 0.25

IDLE, PLANNING, WALKING, ARRIVED, STUCK = "idle", "planning", "walking", "arrived", "stuck"


class Walker:
    """A walk of one window, a step per serving."""

    def __init__(self, session, geomap, pool: Executor | None):
        self.session = session
        self.geomap = geomap
        self.pool = pool
        self.state = IDLE
        self.goal: Point | None = None
        self.arrive = 60.0
        self.turns: list[Point] = []
        self._future: Future | None = None
        self._leg_at = 0.0
        self._best = math.inf
        self._progress_at = 0.0
        self._replanned = False

    @property
    def busy(self) -> bool:
        return self.state in (PLANNING, WALKING)

    def go(self, goal: Point, arrive: float = 60.0) -> None:
        """Walk to ``goal`` (within ``arrive``); a goal close to the current one does not start over."""
        if self.goal is not None and self.busy:
            moved = self.goal.distance(goal.x, goal.y)
            if moved < SAME_GOAL:
                return
            x, y, _ = self.session.position
            if self.state == WALKING and moved < SAME_GOAL_SHARE * goal.distance(x, y) and len(self.turns) == 1:
                self.goal, self.arrive, self.turns = goal, arrive, [goal]  # a straight walk: on to the new goal
                self._best, self._progress_at = math.inf, time.time()
                self._send_leg()
                return
        self.goal, self.arrive = goal, arrive
        self._replanned = False
        self._plan()

    def stop(self) -> None:
        """Stop where the character is."""
        if self.state == WALKING:
            x, y, z = self.session.position
            self.session.send(packets.build_move_to_location(x, y, z, x, y, z))
        self.state, self.goal, self.turns = IDLE, None, []

    def _plan(self) -> None:
        here = Point(*self.session.position)
        if self.geomap is None or here.distance(self.goal.x, self.goal.y) < 300:
            self._route([self.goal])
            return
        self.state = PLANNING
        if self.pool is None:
            self._route(self._search(here, self.goal) or [self.goal])
        else:
            # in the caller's context: its log lines name the window's account
            self._future = self.pool.submit(contextvars.copy_context().run, self._search, here, self.goal)

    def _search(self, here: Point, goal: Point) -> list[Point] | None:
        """On the worker: straight on when nothing stands between, else the route (no search for an open field)."""
        if self.geomap.straight(here, goal):
            return [goal]
        return self.geomap.find_path(here, goal)

    def _route(self, route: list[Point]) -> None:
        here = Point(*self.session.position)
        self.turns = [p for p in route if p.distance(here.x, here.y) > TURN_ARRIVE] or [self.goal]
        self.state = WALKING
        self._best, self._progress_at = math.inf, time.time()
        self._send_leg()

    def step(self, now: float) -> str:
        """One step of the walk; the state after it."""
        s = self.session
        if self.state == PLANNING:
            if self._future is None or not self._future.done():
                return self.state
            try:
                route = self._future.result()
            except Exception as e:  # noqa: BLE001 - a failed search: straight on
                log.warning("Route search failed: %s", e)
                route = None
            self._future = None
            self._route(route or [self.goal])
            return self.state
        if self.state != WALKING:
            return self.state
        if s.world.dead:
            self.state = STUCK
            return self.state
        if s.distance(self.goal.x, self.goal.y) <= self.arrive:
            self.state, self.turns = ARRIVED, []
            return self.state
        turn = self.turns[0]
        if s.distance(turn.x, turn.y) <= TURN_ARRIVE and len(self.turns) > 1:
            self.turns.pop(0)
            self._best, self._progress_at = math.inf, now
            self._send_leg()
            return self.state
        dist = s.distance(turn.x, turn.y)
        if dist < self._best - MIN_PROGRESS:
            self._best, self._progress_at = dist, now
        moving = s.motion is not None and not s.motion.arrived(now)
        if not moving and now - self._progress_at > 0.6 and now - self._leg_at >= RESEND_S:
            self._send_leg()
        if now - self._progress_at > STALL_S:
            if self._replanned:
                log.info("No progress at %s on the way to %s: gives up", s.position, self.goal)
                self.state = STUCK
            else:
                self._replanned = True
                self._plan()
        return self.state

    def _send_leg(self) -> None:
        s = self.session
        self._leg_at = time.time()
        if s.world.sitting:  # a sitting character does not walk: stand up first (the next leg goes once it stands)
            s.send(packets.build_request_action_use(0))
            return
        target = self.turns[0]
        x, y, z = s.position
        dx, dy = target.x - x, target.y - y
        dist = math.hypot(dx, dy)
        if dist > LEG:
            share = LEG / dist
            tx, ty, tz = int(x + dx * share), int(y + dy * share), int(z + (target.z - z) * share)
        else:
            tx, ty, tz = target.x, target.y, target.z
        s.send(packets.build_move_to_location(tx, ty, tz, x, y, z))

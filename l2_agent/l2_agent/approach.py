"""
Coming within reach of a target: strike from here, walk round first, or leave it alone.

The server walks an attacker straight at its target and stops it, without a word, before the first cell with a wall
beside it; only an ordinary walk goes around. So the character orders an attack when the straight way is clear for one
(:meth:`LocalMap.clear`) and else walks the turns of the geodata's way until it is. The same for the hunter alone and for
everybody in a party. A bow and spells need the line from their own range only.
"""

from __future__ import annotations

import logging
import time
from enum import Enum
from typing import Callable

from l2_client import packets

from .knowledge import Point
from .localmap import LocalMap

log = logging.getLogger(__name__)

#: an attack order of a hand weapon ends this close to the target (weapon 40, the bodies come on top) ...
REACH = 40.0
#: ... and from this close the blows begin where it stands
STRIKES = 60.0
#: a bow shoots, a spell flies this far
SHOT_RANGE, CAST_RANGE = 500.0, 500.0
#: those who fight from afar with spells (the orc mystics fight hand to hand too)
SPELL_CLASSES = frozenset({*range(10, 18), *range(25, 31), *range(38, 44), *range(94, 99), 103, 104, 105, 110, 111, 112})
#: the monsters' spells that root (Hold): Greyclaw Kutus holds all within 300 for 30 s, again and again
HOLDS = frozenset({4047, 4186, 4197, 4202, 4581, 4657, 4658})
#: a way that ends farther than this from the target does not lead to it; one longer than this is not walked for a fight
CLOSE, LONGEST = 120.0, 4000.0
#: a walk is looked at again after this long: the target moves, the fight changes
STEP_S = 2.5
#: standing this long (within so many units) without a blow before a target out of reach: something is in the way that
#: the geodata does not show; no such thing within this distance of it
STALLED_S, STOOD_NEAR, STALLED_FAR = 1.8, 30.0, 90.0
#: a target without a way to it is not tried again for so long
FAILED_S = 5.0
#: a step over within this long, the character still within so many units, led nowhere; after so many in a row there is
#: no way
AT_ONCE_S, AT_ONCE_NEAR, AT_ONCE = 0.3, 16.0, 3


class Step(Enum):
    """What :meth:`Approach.step` came to."""

    HIT = "hit"
    WALKED = "walked"
    NO_WAY = "no way"


class Approach:
    """The way of one character to its target."""

    def __init__(self, session, nav):
        self.session = session
        self.nav = nav
        #: the ground around the character; without geodata every target counts as in a clear line
        self.map = LocalMap(session, nav.geomap) if nav.geomap is not None else None
        #: asked during a walk: something matters more (set by the party play)
        self.interrupt: Callable[[], bool] | None = None
        #: a class that fights hand to hand by :data:`SPELL_CLASSES` casts now (a support alone, :mod:`.support`)
        self.casts = False
        #: target -> until when it counts as out of reach
        self.failed: dict[int, float] = {}
        #: since when the character stands, where, before which target
        self._stood: tuple[float, Point | None, int] = (0.0, None, 0)
        #: steps in a row that led nowhere, to which target
        self._nowhere: tuple[int, int] = (0, 0)

    @property
    def melee(self) -> bool:
        weapon = (getattr(self.session.encoder, "_equipment", None) or ("",))[0]
        return weapon != "BOW" and not self.spells

    @property
    def spells(self) -> bool:
        return self.casts or getattr(self.session.char, "class_id", 0) in SPELL_CLASSES

    @property
    def reach(self) -> float:
        """How close an attack brings the character to its target."""
        if self.melee:
            return REACH
        return CAST_RANGE if self.spells else SHOT_RANGE

    def spot(self, target: int) -> Point | None:
        spot = self.session.tracker.position(target, time.time())
        return Point(*map(int, spot)) if spot is not None else None

    def clear(self, target: int) -> bool:
        """Whether an attack order given now gets to the target (or strikes from here)."""
        spot = self.spot(target)
        if self.map is None or spot is None:
            return True
        here = Point(*map(int, self.session.position))
        if self.melee and here.distance(spot.x, spot.y) <= STRIKES:
            return self.map.seen(here, spot)
        return self.map.clear(here, spot, self.reach)

    def stalled(self, now: float) -> bool:
        """The last guard: a hand-to-hand fighter stands before a target out of reach and nothing happens."""
        s, world = self.session, self.session.world
        here, target = Point(*map(int, s.position)), world.target_id
        since, where, whom = self._stood
        moving = s.motion is not None and not s.motion.arrived(now)
        if where is None or whom != target or moving or now < world.cast_until \
                or where.distance(here.x, here.y) > STOOD_NEAR:
            self._stood = (now, here, target)
            return False
        spot = self.spot(target)
        return self.melee and spot is not None and here.distance(spot.x, spot.y) > STALLED_FAR \
            and now - max(since, getattr(world, "last_hit_at", 0.0)) >= STALLED_S

    def rooted(self) -> bool:
        """A monster's Hold is on the character: it strikes what is beside it and walks nowhere."""
        return any(b.get("skill_id") in HOLDS for b in getattr(self.session.char, "buffs", None) or ())

    def held_off(self, target: int) -> bool:
        """
        Rooted out of reach of the target: to wait is all there is (trial of 2026-12-31: two walked "round" to a boss 150
        away for two minutes and gave it up as unreachable for another).
        """
        spot = self.spot(target) if target and self.melee and self.rooted() else None
        return spot is not None and self.session.distance(spot.x, spot.y) > STALLED_FAR

    def _comes(self, target: int, now: float) -> bool:
        """The target runs at the character: let it."""
        track = self.session.tracker.tracks.get(target)
        return track is not None and track.follows == self.session.char.object_id and track.moving(now)

    def step(self, target: int, now: float, interrupt: Callable[[], bool] | None = None) -> Step:
        """
        One step of the way to ``target``: ``HIT``: order the attack; ``WALKED``: it went some of the way around
        (``STEP_S`` at most) and struck when that cleared the line; ``NO_WAY``: leave the target alone.
        """
        s, world = self.session, self.session.world
        spot = self.spot(target)
        if self.map is None or spot is None or world.sitting:
            return Step.HIT
        stalled = self.stalled(now)
        if not stalled and (self._comes(target, now) or self.clear(target)):
            return Step.HIT
        here = Point(*map(int, s.position))
        route = self.route(here, spot)
        if route is not None and not self.comes_back(route[-1]):
            log.info("Leaves %s alone: no way back from %s", target, route[-1])
            route = None
        if route is None:
            self.failed[target] = now + FAILED_S
            log.debug("No way to %s at %s", target, spot)
            return Step.NO_WAY
        why = "stalled" if stalled else "no clear line"
        log.info("Walks round to %s: %s at %s, %.0f from it", target, why, here, here.distance(spot.x, spot.y))
        s.journal.write({"kind": "approach", "status": "note", "why": why, "at": [here.x, here.y, here.z], "to": [spot.x, spot.y],
                         "target": target})
        until = now + STEP_S

        def over() -> bool:
            at = self.spot(target)
            if at is None or time.time() >= until or not world.target_alive() \
                    or (interrupt is not None and interrupt()) or (self.interrupt is not None and self.interrupt()):
                return True
            # the server has the character a little ahead or behind: stalled once, go all the way
            return self.clear(target) if not stalled else s.distance(at.x, at.y) <= STRIKES

        # the line is not clear from here, however near it is: closer in any case
        arrive = min(STRIKES if self.melee else CLOSE, here.distance(spot.x, spot.y) / 2)
        self.nav.move_to(spot, arrive=arrive, timeout=STEP_S + 1.0, interrupt=over, route=route)
        if self._led_nowhere(target, here, now):
            self.failed[target] = time.time() + FAILED_S
            log.info("The way to %s leads nowhere from %s", target, here)
            return Step.NO_WAY
        self._stood = (time.time(), None, 0)
        if self.melee and world.target_alive() and world.target_id == target and self.clear(target):
            s.send(packets.build_attack_request(target, *s.position))
        return Step.WALKED

    def _led_nowhere(self, target: int, here: Point, since: float) -> bool:
        """Whether the last steps to ``target`` were over at once, the character where it was."""
        if time.time() - since > AT_ONCE_S or self.session.distance(here.x, here.y) > AT_ONCE_NEAR:
            self._nowhere = (0, 0)
            return False
        whom, times = self._nowhere
        self._nowhere = (target, times + 1 if whom == target else 1)
        if self._nowhere[1] < AT_ONCE:
            return False
        self._nowhere = (0, 0)
        return True

    def route(self, here: Point, spot: Point, longest: float = LONGEST) -> list[Point] | None:
        """The way around to a place (:class:`LocalMap`, past its edge the path search), ``None``: none, or a longer one."""
        self.map.refresh(time.time())
        route = self.map.route(spot) if self.map.within(spot) else self.nav.geomap.find_path(here, spot)
        if not route or route[-1].distance(spot.x, spot.y) > CLOSE or LocalMap.way_of(here, route) > longest:
            return None
        return route

    def comes_back(self, spot: Point) -> bool:
        """Whether a short way leads from ``spot`` back to where the character is."""
        geomap = self.nav.geomap
        return geomap is None or geomap.comes_back(spot, Point(*map(int, self.session.position)))

    def way_length(self, target: int, now: float, longest: float = LONGEST) -> float | None:
        """How far the target is on foot, ``None``: no way to it, or one past the local map that is longer than ``longest``."""
        spot = self.spot(target)
        if self.map is None or spot is None:
            return None if spot is None else self.session.distance(spot.x, spot.y)
        self.map.refresh(now)
        if self.map.within(spot):
            return self.map.length_to(spot)
        here = Point(*map(int, self.session.position))
        route = self.route(here, spot, longest)
        return LocalMap.way_of(here, route) if route is not None else None

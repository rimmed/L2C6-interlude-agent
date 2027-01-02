"""
Getting anywhere: the one way the rest of the agent moves the character. :meth:`Traveller.walk` goes on foot and deals
with what happens on the way (monsters attack, the character dies), :meth:`Traveller.reach` plans a longer way over the
gatekeepers, :meth:`Traveller.visit` ends in front of an NPC with its dialog open.

A gatekeeper's Teleport list is a dialog page whose links name the destinations of the teleport table
(``l2jc6_teleports``); the fee comes from there too. Arriving is a TeleportToLocation of the character.
"""

from __future__ import annotations

import heapq
import logging
import math
import random
import re
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType

from l2_client import packets

from .combat import Fighter
from .dialog import Talker
from .journal import INTERRUPTED, REFUSED, recorded
from .knowledge import TALKING_ISLAND, Area, Point
from .mind.servitor import ServitorKeeper
from .navigation import FAR_OFF, Frozen, Navigator, describe_walk, judge_walk, other_level
from .pets.keeper import companion
from .pets.rider import Rider, rider_of
from .regions import StartRegion, is_mage, region_of, town_areas
from .session import Dialog, Npc, Session
from .waytaste import Trip, WayTaste

log = logging.getLogger(__name__)

#: a teleport costs as much time as walking this far (the talk, the loading) ...
TELEPORT_EFFORT = 800.0
#: ... and an adena of its fee as much as this many units
ADENA_EFFORT = 0.4
#: up to this level the gatekeepers of the server take nothing (MaxFreeTeleportLevel of its Player.ini)
FREE_TELEPORT_LEVEL = 40
#: a gatekeeper farther than this is not walked to
GATEKEEPER_RANGE = 40000.0
#: nobody walks farther than this: without the adena for a gatekeeper there is no way then
LONGEST_WALK = 60000.0
#: a walk longer than this is a journey, on the way the player likes; a shorter one goes where it has to
JOURNEY_FROM = 800.0
#: a walk to a place this near to the last one's goal, begun so soon after it, is the same journey
SAME_GOAL, SAME_TRIP_S = 500.0, 900.0
SCROLL_OF_ESCAPE = 736
#: a walk longer than this is worth a Scroll of Escape; how long its cast may take
ESCAPE_FROM, ESCAPE_CAST_S = 14000.0, 26.0
#: ... and a shorter one when the gatekeepers of the nearest town leave so much less of it to walk. Night of 2027-01-01: 234 members
#: of a party died on the way by themselves, 78 of them on a walk begun in the field with an exit 5000 nearer to its goal
SCROLL_SAVES = 7000.0
#: it is read so many times when blows break the cast
ESCAPE_TRIES = 3
#: no cast after so long: the server ignores the scroll (it takes an old cast for unfinished); after two such tries it
#: is left alone for a while, and the character walks
MUTE_S = 300.0
#: a walk after them that got no farther than this: the character does not walk either
FROZEN = 60.0
#: a destination no way leads on from, or that the character died on the way from, is not taken for so long
DEAD_END_S = 3600.0
#: ... nor one from which the walk was lost so many times
LOST_TIMES = 2
#: ... after a death nor for any other goal so near: the same monsters stand on the way
DEADLY_ROUND = 12000.0
#: ... and nobody walks that way from so near the place where the walk began: it comes to life in that very town
DEADLY_START = 5000.0
#: a gatekeeper that did not send the character where it asked to go is not asked for that again for so long
REFUSED_S = 1200.0
#: how far apart a way is looked at for the monsters along it
FOOTSTEP = 400.0
#: a teleport to monsters far above the character's level counts so many units more (Antharas' Lair at level 40), unless the
#: goal is there; one whose walk on from there passes some so many
HARSH_EFFORT, HARSH_WAY_EFFORT = 40000.0, 12000.0
#: ... the goal is there within this. 2026-12-31: anything of two levels more within 4000 of the arrival counted, so parties
#: of level 34 walked 30 000 to the Plains of the Lizardmen instead of the jump there: 13 died on 52 such walks. 1500
#: journeys of that evening planned anew: 280 with a shorter walk (24 % less in all), 5 with a longer one
HARSH_THERE = 2000.0
#: the answers for so many goals are kept
HARSH_KEPT = 40
#: its cast begins within this; after the server's word that a cast was broken off (one comes with the jump too) so long
BEGINS_S, BROKEN_S = 4.0, 1.0
#: blows counted this long tell whether it lives to the end of the cast
DOOM_S = 2.0
#: the chat command /unstuck: an escape to the nearest town for nothing, whose cast takes five minutes
UNSTUCK, UNSTUCK_CAST_S = 52, 310.0
#: monsters come to who stands that long: so many times it fights them off and begins the cast anew, each fight so long
UNSTUCK_TRIES, UNSTUCK_FIGHT_S = 4, 90.0
#: this near to a gatekeeper the scroll would lead nowhere
IN_TOWN = 5000.0
#: no way from the same square of this size this many times within this long: the character is in a hole and gets
#: out as a player does (a Scroll of Escape, /unstuck), at most once in ``HOLE_AGAIN_S``
HOLE_CELL, HOLE_TIMES, HOLE_S, HOLE_AGAIN_S = 256, 3, 60.0, 120.0
#: a goal nearer than this that cannot be walked to is not tried over a gatekeeper
GATEKEEPER_FROM = 5000.0
#: straight distances are this much shorter than the ways
DETOUR = 1.25
#: a town reaches this far around its gatekeeper
TOWN = 7000

#: the server answers an Action on an NPC farther than this with a walk to it first
TALK_DISTANCE = 120
#: a walk to a spot beside an NPC that ends so far from it was led away; after so many it is left alone
LED_AWAY, LED_AWAY_TIMES = 600.0, 4
#: the character clicks an NPC from at most this far: the server's Npc.INTERACTION_DISTANCE (250), a little less
CLICK_DISTANCE = 200
#: a spot beside an NPC counts as reached this close
SPOT_ARRIVE = 25.0
#: an NPC farther away than this is worth a look at the gatekeepers
JOURNEY = 9000.0
#: a walk to another floor counts as this much longer: a gatekeeper's lift is the way there
LEVEL_EFFORT = 20000.0
#: a gatekeeper's list of another name (``_showTeleports <name>``) takes part in the journeys when its destinations lie
#: this close to the gatekeeper: the floors of the Ivory Tower (Verona's ``ivory_inside``)
LIFT_RANGE = 3000.0
#: a journey has so many legs at most: Gludio - Dion - Giran - Oren - Ivory Tower and the way on foot are five
LEGS = 12
#: ... and so many ways are looked up in vain for it. 2026-12-30: ten of the 12 legs to the Elven Ruins were such, the two left
#: ended half way
SHUT_WAYS = 24
#: where nothing leads on from one spot, nothing does from another so near to it
SAME_ARRIVAL = 1000.0
#: an NPC a dialog or a quest wants is visited outside of the scope too, up to this far
OUT_OF_AREA = 45000.0

#: so many fights of a walk within so many units: it runs on for a while, as long as its share of HP is above
STUCK_FIGHTING, RUN_S, RUN_HP = (4, 900.0), 25.0, 0.4
#: who ran from a monster and has had no blow for so long sits down below this share of HP
SHAKEN_OFF_S, SHAKEN_HP = 6.0, 0.7
#: ... and one fight on the way that lasts so long (s): in the Ant Nest the next one comes before the last is dead
LONG_FIGHT_S = 45.0

#: NPCs that move between places: every half an hour (``ai/areas/DwarvenVillage/Toma``), or when one without the quest clicks it
#: (Fairy Mimyu, ``Q00420_LittleWing``)
ROAMERS = {30556: ((151680, -174891, -1782), (154153, -220105, -3402), (178834, -184336, -355)),
           30747: ((109816, 40854, -4640), (108940, 41615, -4643), (110395, 41625, -4642))}


@dataclass(frozen=True)
class Hop:
    """One teleport of a journey."""

    npc_id: int
    destination: str
    fee: int
    arrival: Point
    #: the gatekeeper's list of this name, ``None``: its ordinary one
    listing: str | None = None
    #: who is above this level is not let through, ``None``: everybody is
    max_level: int | None = None


#: the highest level Mozella lets into Cruma Tower
CRUMA_LEVEL = 55
#: gatekeepers that lead for nothing into places no way on foot leads to, and between their floors: the ruins under
#: Talking Island and Cruma Tower (``ai/areas/CrumaTower``: up to level 55)
PASSAGES = [(npc_id, stands, [Hop(npc_id, words, 0, arrival, max_level=CRUMA_LEVEL if npc_id == 30483 else None)])
            for npc_id, stands, words, arrival in (
    (30427, Point(-113490, 235526, -3640), "Teleport into the ruins", Point(48586, 248459, -6160)),
    (30429, Point(49328, 248416, -5952), "Teleport out of the ruins", Point(-112899, 234942, -3688)),
    (30483, Point(17296, 114176, -3440), "Teleport into the Tower", Point(17728, 113968, -11671)),
    (30484, Point(17725, 113906, -11671), "Return to the ground", Point(17253, 114232, -3440)),
    (30487, Point(17728, 107703, -11849), "Teleport to the 2nd floor", Point(17776, 108288, -9056)),
    (30485, Point(17725, 108220, -9057), "Return to the first floor", Point(17781, 113999, -11672)),
    (30486, Point(17722, 119749, -9068), "Go to the 3rd floor", Point(17719, 115590, -6584)),
    (31843, Point(17719, 115430, -6582), "Go back to the 2nd floor", Point(17731, 119465, -9067)))]
RUINS = Area("the ruins of Talking Island", 40000, 50000, 240000, 252000)
CRUMA = Area("Cruma Tower", 0, 32767, 98304, 131071)
#: the floors of the tower, all of them under the marsh around it: lower than ...
CRUMA_FLOORS = (-10500, -7800, -5500)

#: the realms under the open sky
ABOVE = ("", "island")


def realm(p: Point) -> str:
    """The part of the world ``p`` is in, as far as one walks: the mainland is ``""``."""
    if TALKING_ISLAND.contains(p.x, p.y):
        return "island"
    if RUINS.contains(p.x, p.y):
        return "ruins"
    floor = next((n for n, top in enumerate(CRUMA_FLOORS, 1) if p.z < top), 0) if CRUMA.contains(p.x, p.y) else 0
    return f"tower {floor}" if floor else ""


def hops_effort(hops: list[Hop]) -> float:
    """What the teleports of a journey cost, in units walked."""
    return sum(TELEPORT_EFFORT + hop.fee * ADENA_EFFORT for hop in hops)


def _walk_effort(a: Point, b: Point, levels: bool = True) -> float:
    """
    How far the walk from ``a`` to ``b`` is, infinite across the sea around Talking Island or half the world;
    ``levels``: with :data:`LEVEL_EFFORT` more when ``b`` is on another floor.
    """
    if realm(a) != realm(b) or a.distance(b.x, b.y) > LONGEST_WALK:
        return float("inf")
    return a.distance(b.x, b.y) * DETOUR + (LEVEL_EFFORT if levels and other_level(a, b) else 0.0)


class Traveller:
    """Walks and teleports the character, and knows what is around it."""

    #: (level, what :meth:`_harsh` found for it by goal)
    _harsh_at: tuple[int, Mapping[Point | None, frozenset[Point]]] = (0, MappingProxyType({}))
    #: the last scroll brought no cast; until when none is read
    _ignored, _no_scroll_until = False, 0.0
    #: where the character stood when the server ignored its scrolls
    _ignored_at: Point | None = None
    #: (gatekeeper, destination) it was not sent to though it asked: until when it does not ask again
    _refused: Mapping[tuple[int, str], float] = MappingProxyType({})
    #: a place no road and no scroll leads out of, with a way of its own (:class:`.rift.gate.RiftGate`)
    island = None
    #: told of each journey there was no way or too little adena for (:class:`.mind.fares.FareNeed`)
    fare_need = None
    #: how the player likes to walk (:mod:`.waytaste`), ``None``: the shortest way, always
    taste: WayTaste | None = None
    #: the journey under way: where to, when it was walked last
    _trip: tuple[Trip, Point, float] | None = None

    def __init__(self, session: Session, nav: Navigator, talker: Talker, fighter: Fighter):
        self.session = session
        self.nav = nav
        self.talker = talker
        self.fighter = fighter
        self.rng = random.Random()
        #: NPCs are looked for in here first (``None``: anywhere), set by whoever gives the character its task
        self.scope: Area | None = None
        #: the last walk was stopped on purpose or by what happened on the way, not by the ground
        self.interrupted = False
        #: where the last fights on the way were; until when the character runs past the monsters
        self._fights: deque[Point] = deque(maxlen=8)
        self._run_until = 0.0
        #: when it last ran on with a monster behind it, 0: not since it last sat down
        self._fled_at = 0.0
        #: told of the character's jumps and asked before them (``l2_agent.escort.Escort``: the windows beside it)
        self.observer = None
        #: when a way from here was not found, and from where (a square of ``HOLE_CELL``); when it last got out
        self._no_ways: deque[tuple[float, tuple[int, int], tuple[int, int] | None]] = deque(maxlen=HOLE_TIMES)
        self._got_out_at = 0.0
        #: neither feet nor a scroll nor /unstuck moved it, with nothing attacking: the server holds the character fast
        self.frozen = False
        #: the last journey was not made because the windows could not follow a jump
        self.held_back = False
        #: (where a gatekeeper sends, the goal) it turned out not to be walkable between
        self._dead_ends: dict[tuple[Point, Point], tuple[float, float]] = {}
        #: how often a walk between them was lost though the map knows a way
        self._lost: dict[tuple[Point, Point], int] = {}

    # ------------------------------------------------------------------
    # Where the character is, what is near
    # ------------------------------------------------------------------

    @property
    def region(self) -> StartRegion:
        """The starting region of the character's race."""
        return region_of(self.session.char.class_id)

    @property
    def here(self) -> Area:
        """
        Where the character is: around a town (:data:`.regions.TOWNS`), in its starting region, the area its gatekeeper
        took it to, another starting region (a town respawn may land there), and in the wilds between them the nearest
        of these.
        """
        x, y, _ = self.session.position
        areas = town_areas(self.session.char.level, self.region)
        # Talking Island only when on it: from the mainland's south coast it is the nearest, but nobody walks there
        return next((area for area in areas if area.contains(x, y)), None) \
            or min((area for area in areas if area is not TALKING_ISLAND), key=lambda area: area.away(x, y))

    @property
    def town(self) -> Area:
        """The town or village of the area nearest to the character: the surroundings of its gatekeeper."""
        spawn = self.town_gate()
        if spawn is None:
            return self.here
        return Area("town", spawn.x - TOWN, spawn.x + TOWN, spawn.y - TOWN, spawn.y + TOWN)

    def town_gate(self) -> Point | None:
        """
        Where the nearest gatekeeper of a town in the area stands. Not those inside Cruma Tower and the like: 2026-12-28 a
        healer took the marsh above them for a town and waited there for a party, where nobody comes by.
        """
        here, (x, y, _) = self.here, self.session.position
        gates = [p for _, p, _ in sorted(self._towns(), key=lambda gate: gate[0]) if here.contains(p.x, p.y)]
        return min(gates, key=lambda p: p.distance(x, y), default=None)

    def nearest(self, npc_ids) -> int | None:
        """The NPC of ``npc_ids`` whose spawn in the area is nearest, ``None`` when none spawns there."""
        k, here, (x, y, _) = self.session.knowledge, self.here, self.session.position
        spawns = {n: p for n in npc_ids if (p := k.nearest_spawn(n, x, y, here)) is not None}
        return min(spawns, key=lambda n: spawns[n].distance(x, y)) if spawns else None

    def nearest_type(self, npc_type: str, exclude: set[int] | frozenset = frozenset()) -> int | None:
        """The nearest NPC of a type, one of the town first."""
        here = self.here
        for where in ((here,) if npc_type == "Teleporter" else (self.town, here)):
            npcs = self.session.knowledge.npcs_in(where, (npc_type,))
            ids = sorted({int(n["npc_id"]) for n in npcs} - set(exclude))
            if ids:
                return self.nearest(ids)
        return None

    def merchant(self, item_id: int) -> int | None:
        """The nearest merchant of the town, else of the area, that sells ``item_id``."""
        for where in (self.town, self.here):  # some of the area stand in castles behind their gates
            sellers = self.session.knowledge.sellers_of(item_id, where)
            if sellers:
                return self.nearest(sellers)
        return None

    def sold_here(self, item_id: int) -> bool:
        """Whether any merchant of the area has ``item_id``."""
        return bool(self.session.knowledge.sellers_of(item_id, self.here))

    def nearest_anywhere(self, npc_ids) -> int | None:
        """The NPC of ``npc_ids`` that takes the least effort to reach, wherever it stands."""
        s = self.session
        best = None
        for npc_id in npc_ids:
            spawn = s.knowledge.nearest_spawn(npc_id, *s.position[:2])
            hops = self.plan(spawn) if spawn is not None else None
            if hops is None:
                continue
            way = (len(hops), spawn.distance(*s.position[:2]) if not hops else 0.0)
            if best is None or way < best[0]:
                best = (way, npc_id)
        return best[1] if best else None

    # ------------------------------------------------------------------
    # On foot
    # ------------------------------------------------------------------

    @recorded("walk", describe_walk, judge_walk)
    def walk(self, target: Point, arrive: float = 120.0, timeout: float = 600.0,
             interrupt: Callable[[], bool] | None = None) -> bool:
        """
        Walk until within ``arrive`` of ``target``. A monster attacking on the way is fought back, a death ends in
        the town respawn; then the walk goes on, unless the character stands far away in a town now. ``interrupt()``
        is asked all the time and ends the walk when it is ``True``. Who has a strider rides a long way.
        """
        rider = rider_of(self.session) if self.observer is None else None
        if rider is None or rider.under_way:
            return self._walk(target, arrive, timeout, interrupt, None)
        rider.under_way = True
        try:
            return self._walk(target, arrive, timeout, interrupt, rider)
        finally:
            rider.under_way = False
            rider.tick()

    def _walk(self, target: Point, arrive: float, timeout: float, interrupt: Callable[[], bool] | None, rider: Rider | None) -> bool:
        s = self.session
        deadline = time.time() + timeout
        teleports = s.world.teleports
        self.interrupted = False
        while True:
            asked = rides = False
            if rider is not None:
                rider.up(s.distance(target.x, target.y))

            def stop() -> bool:
                nonlocal asked, rides
                asked = interrupt is not None and interrupt()
                rides = not asked and rider is not None and rider.due(s.distance(target.x, target.y))
                return asked or rides or self._disturbed()

            self.nav.trip = self._journey(target)
            try:
                arrived = self.nav.move_to(target, arrive, max(deadline - time.time(), 1.0), stop)
            finally:
                self.nav.trip = None
            if arrived:
                return True
            if rides and not s.world.dead and not self.fighter.attackers() and time.time() < deadline:
                continue
            if not (asked or s.world.dead or self.nav.interrupted):
                self.interrupted = False
                # a step it took none of says nothing: where the map had no way the server was not asked. 2026-12-30: one
                # with Zariche in hand, whom no scroll takes home, logged in 389 times in five hours and never hunted
                if self.nav.stepped and time.time() < self._no_scroll_until and self._ignored_at is not None and self.observer is None \
                        and self._ignored_at.distance(*s.position[:2]) < FROZEN:
                    raise Frozen(f"neither scroll nor step at {s.position}")
                if time.time() < deadline and self._shut_in():
                    self._get_out()
                else:
                    self.no_way(target)
                return False  # stuck, or out of time
            self.interrupted = True
            if asked:
                return False
            self._deal_with_it()
            if s.world.dead or time.time() >= deadline:
                return False
            if s.world.teleports != teleports and s.distance(target.x, target.y) > FAR_OFF:
                return False  # respawned in a town: whoever sent the character may know a better way back than on foot

    def _journey(self, target: Point) -> Trip | None:
        """The journey a walk to ``target`` belongs to: a new one, or the one a fight broke off."""
        now, last = time.time(), self._trip
        if self.taste is None or self.session.distance(target.x, target.y) < JOURNEY_FROM:
            return None
        same = last is not None and last[1].distance(target.x, target.y) < SAME_GOAL and now - last[2] < SAME_TRIP_S
        trip = last[0] if same else Trip.new(self.taste, self.rng)
        self._trip = (trip, target, now)
        return trip

    def _shut_in(self) -> bool:
        """The character is in a hole: nowhere around it is there a way to a spot a little farther off."""
        geomap, here = self.nav.geomap, Point(*self.session.position)
        if geomap is None:
            return False
        for k in range(8):
            x, y = int(here.x + 600 * math.cos(k * math.pi / 4)), int(here.y + 600 * math.sin(k * math.pi / 4))
            z = geomap.height_near(x, y, here.z)
            if z is not None and geomap.find_path(here, Point(x, y, z)):
                return False
        return True

    def _get_out(self) -> bool:
        """Out of a hole as a player gets out: with a Scroll of Escape, else with /unstuck."""
        log.warning("No way out of here on foot: %s", self.session.position)
        self._got_out_at = time.time()
        self._no_ways.clear()
        return self.escape() or self._unstuck()

    def no_way(self, target: Point | None = None) -> bool:
        """
        No way from here was found (a walk, an NPC, a journey): the third time from the same spot within a minute the
        character is in a hole and gets out of it; whether it did. One ``target`` asked for again and again counts
        once: it is out of reach itself.
        """
        now = time.time()
        x, y, _ = self.session.position
        here = (int(x) // HOLE_CELL, int(y) // HOLE_CELL)
        goal = None if target is None else (int(target.x) // HOLE_CELL, int(target.y) // HOLE_CELL)
        if goal is not None and any(cell == here and g == goal and now - t <= HOLE_S for t, cell, g in self._no_ways):
            return False
        self._no_ways.append((now, here, goal))
        recent = [t for t, cell, _ in self._no_ways if cell == here and now - t <= HOLE_S]
        if len(recent) < HOLE_TIMES or now - self._got_out_at < HOLE_AGAIN_S or self.session.world.dead:
            return False
        log.warning("No way from here %d times in %.0f s", len(recent), now - recent[0])
        return self._get_out()

    def go_home(self, unstuck: bool = True) -> bool:
        """
        To the town of the area: with a Scroll of Escape, without one over the gatekeepers and on foot, and from where
        no way leads there with /unstuck (``unstuck``: it takes five minutes). In the runs of 2026-12-26 and 27 six of
        ten trips for supplies ended before they began for want of a scroll, and parties went on for an hour without
        shots.
        """
        s = self.session
        if self.island is not None and self.island.inside():
            if not self.island.home(unstuck):
                return False
            if self.in_a_town(*s.position[:2]):
                return True
        if s.items_of(SCROLL_OF_ESCAPE) and self.escape():
            return True
        if s.world.dead:
            return False
        spawn = self.town_gate()
        if spawn is not None and self.plan(spawn) is not None and self.reach(spawn, arrive=1000):
            return True
        return not s.world.dead and (self.town.contains(*s.position[:2]) or unstuck and self._unstuck())

    @recorded("unstuck", lambda self: {})
    def _unstuck(self) -> bool:
        """
        /unstuck: five minutes of a cast. The server goes on with it while a monster hits, and lets the character
        neither strike nor walk meanwhile: 2026-12-27 one stood under the blows of a single monster for twelve minutes
        and died of it. So the cast is stopped for the fight, and begun again after it.

        The server's handler breaks off a cast of its own before it begins the long one: the word of a broken cast
        counts only while no cast has begun after it. Until 2026-12-28 it stopped all 71 of a clan run's, each after
        two seconds, and a leader stood in the Dragon Valley for six hours.
        """
        s = self.session
        for _ in range(UNSTUCK_TRIES):
            if self.fighter.attackers():
                self._clear_to_read(UNSTUCK_FIGHT_S)
            if s.world.dead:
                break
            self.nav.stand_up()
            teleports, asked_at = s.world.teleports, time.time()
            s.idle(0.6)
            if self.observer is not None:
                self.observer.leaving("unstuck")
            s.send(packets.build_user_command(UNSTUCK))

            def ended(asked_at: float = asked_at, teleports: int = teleports) -> bool:
                return s.world.teleports > teleports or s.world.dead or bool(self.fighter.attackers()) \
                    or asked_at < s.cast_broken_at < time.time() - BROKEN_S and s.world.cast_until <= s.cast_broken_at

            s.wait_until(ended, UNSTUCK_CAST_S)
            if s.world.teleports > teleports and not s.world.dead:
                s.idle(2.0)
                return True
            if s.world.dead:
                break
            if time.time() - asked_at >= UNSTUCK_CAST_S:
                # 2026-12-26: a character stood for hours, every step and scroll refused; whoever was in its place entered anew
                self.frozen = True
                s.journal.hint(INTERRUPTED, "nothing moves the character")
                return False
            s.send(packets.build_target_cancel(cast_too=True))
            s.idle(0.5)
        self.frozen = False
        s.journal.hint(INTERRUPTED, "the cast was broken")
        return False

    def _disturbed(self) -> bool:
        """Something a player would not walk past: an attack, or for a mystic an aggressive monster in spell range."""
        s = self.session
        if s.world.dead:
            return True
        if time.time() < self._run_until and s.char.cur_hp > RUN_HP * max(s.char.max_hp, 1):
            return False
        now, rider = time.time(), rider_of(s)
        if rider is not None and rider.control.riding and not self.fighter.attackers():
            return False  # past what only might attack
        if not self.fighter.attackers() and not (is_mage(s.char.class_id) and self.fighter.threat_ahead()) \
                and self.fighter.mate_attacked(now) is None:
            return self._shaken_off(now)
        if self.fighter.runs_on():
            if now - self._fled_at > SHAKEN_OFF_S:
                log.info("Runs on past %s", [m.get("name") for m in self.fighter.attackers()])
            self._fled_at = now
            self.fighter.sip(now)
            return False  # a player runs for it
        x, y, _ = s.position
        spot = [p for p in self._fights if p.distance(x, y) < STUCK_FIGHTING[1]]
        if len(spot) >= STUCK_FIGHTING[0] and s.char.cur_hp > 0.7 * s.char.max_hp:
            # they come back as fast as they fall: a player runs through
            log.info("%d fights on this spot: running on", len(spot))
            self._fights.clear()
            self._run_until = time.time() + RUN_S
            return False
        return True

    def _shaken_off(self, now: float) -> bool:
        """It ran from a monster, that one is gone, and it is hurt: time to sit down before the next one."""
        if not self._fled_at or now - self._fled_at < SHAKEN_OFF_S:
            return False
        char = self.session.char
        if char.cur_hp > SHAKEN_HP * max(char.max_hp, 1):
            self._fled_at = 0.0
            return False
        return True

    def _deal_with_it(self) -> None:
        s, fighter = self.session, self.fighter
        if not s.world.dead:
            spot, rider = Point(*s.position), rider_of(s)
            if fighter.attackers():
                # it stopped for a weak one and a strong one came: 2027-01-01 a healer alone stood and healed itself to death
                if fighter.runs_on():
                    return
                if rider is not None:
                    rider.down()
                began = time.time()
                fighter.defend(LONG_FIGHT_S, or_run=True)
                if not s.world.dead and fighter.attackers() and fighter.runs_on():
                    return
                self._fights.append(spot)
                if time.time() - began >= LONG_FIGHT_S and fighter.attackers():
                    self._fights.extend([spot] * STUCK_FIGHTING[0])  # they do not come to an end
            elif self._shaken_off(time.time()):
                self._fled_at = 0.0
                fighter.recover()
            elif fighter.strike_first() or fighter.help_mate():
                self._fights.append(spot)
            if not s.world.dead and not fighter.attackers():
                companion(s, ServitorKeeper).bring(self.nav.stand_up)  # it may have fallen in the fight: not on without it
        if s.world.dead:
            fighter.revive()
            fighter.recover()

    # ------------------------------------------------------------------
    # To an NPC
    # ------------------------------------------------------------------

    @recorded("talk", lambda self, npc_id, *a, **k: {"npc": npc_id, "name": self.session.knowledge.npc_name(npc_id)})
    def visit(self, npc_id: int, timeout: float = 600.0, attempts: int = 3, by_foot: bool = False) -> Dialog | None:
        """
        Go to ``npc_id`` and open its first dialog (``attempts`` clicks, each with a walk around it when out of
        reach). ``by_foot``: without gatekeepers, e.g. to a gatekeeper.
        """
        s = self.session
        npc = self._approach(npc_id, timeout, by_foot)
        if npc is None:
            return None
        if self.fighter.attackers() and not self.fighter.outclassed():
            self.fighter.defend()  # first the monster, then the talk
        teleports = s.world.teleports
        for _ in range(attempts):
            # Within INTERACTION_DISTANCE the server opens the dialog at once; from farther it walks the character to
            # the NPC on its own path, and finds none to a merchant shut in behind his counter. So the agent walks
            # its own route next to the NPC first and only then clicks.
            if s.distance(npc.x, npc.y) > CLICK_DISTANCE:
                self._walk_up_to(npc)
            if s.world.teleports != teleports:
                return None  # it died on the last steps and is in a town now: another journey, not a walk from there
            dialog = self.talker.open(npc)
            if dialog is not None:
                return dialog
            if s.distance(npc.x, npc.y) > TALK_DISTANCE and not self._walk_around(npc):
                break  # the same spots again would not lead there either
        log.warning("%s does not answer", s.knowledge.npc_name(npc_id))
        if npc_id in ROAMERS:
            s.npcs.pop(npc.object_id, None)  # gone without a word: the next visit looks at its other places
        return None

    def _walk_up_to(self, npc: Npc) -> None:
        """Next to ``npc``, to click it; not down into a hole beside it (a merchant's place behind the counter)."""
        here, goal, geomap = Point(*self.session.position), Point(npc.x, npc.y, npc.z), self.nav.geomap
        arrive = self.rng.uniform(60, CLICK_DISTANCE - 40)
        route = geomap.find_path(here, goal) if geomap is not None else None
        if route:
            last = geomap.last_both_ways(here, route)
            if last is not None and last != route[-1] and last.distance(npc.x, npc.y) <= CLICK_DISTANCE:
                goal, arrive = last, SPOT_ARRIVE
        self.walk(goal, arrive=arrive, timeout=120)

    def _approach(self, npc_id: int, timeout: float, by_foot: bool) -> Npc | None:
        """Walk to the nearest spawn of ``npc_id`` and return the NPC once it is in sight."""
        s = self.session
        npc = s.find_npc(npc_id)
        if npc is not None and not by_foot and other_level(Point(*s.position), Point(npc.x, npc.y, npc.z)):
            # in sight, but on another floor: over the gatekeeper of this one
            log.info("%s is on another floor: %s", s.knowledge.npc_name(npc_id), (npc.x, npc.y, npc.z))
            self.reach(Point(npc.x, npc.y, npc.z), arrive=900)
            npc = s.find_npc(npc_id)
        if npc is None:
            spawn = s.knowledge.nearest_spawn(npc_id, *s.position[:2], area=self.scope)
            if spawn is None:  # beyond the scope, but not at the other end of the world
                spawn = s.knowledge.nearest_spawn(npc_id, *s.position[:2])
                spawn = spawn if spawn is not None and s.distance(spawn.x, spawn.y) < OUT_OF_AREA else None
            if spawn is None:
                log.warning("No spawn of %s known", s.knowledge.npc_name(npc_id))
                s.journal.hint(REFUSED, "no spawn known")
                return None
            if not by_foot and s.distance(spawn.x, spawn.y) > JOURNEY:
                # the nearest as the crow flies may lie behind mountains or cost more than the purse holds
                nearest, spawn = spawn, self._easiest_spawn(npc_id, spawn)
                if spawn is None and not self.town.contains(*s.position[:2]) and self.go_home(unstuck=False):
                    spawn = self._easiest_spawn(npc_id, nearest)  # out in the wilds, too far from any gatekeeper
                if spawn is None:
                    log.warning("No way to any %s", s.knowledge.npc_name(npc_id))
                    self.no_way()
                    s.journal.hint(REFUSED, "no way, or too little adena for it")
                    return None
            log.info("Going to %s at %s", s.knowledge.npc_name(npc_id), spawn)
            if not by_foot and (s.distance(spawn.x, spawn.y) > JOURNEY or other_level(Point(*s.position), spawn)):
                if not self.reach(spawn, arrive=900) and s.distance(spawn.x, spawn.y) > JOURNEY:
                    return None  # still half the world away: no walk across it

            def close() -> bool:
                seen = s.find_npc(npc_id)
                return seen is not None and s.distance(seen.x, seen.y) < 900

            self.walk(spawn, arrive=400, timeout=timeout, interrupt=close)
            s.wait_until(lambda: s.find_npc(npc_id) is not None, 3.0)
            npc = s.find_npc(npc_id)
        if npc is None:
            log.warning("%s is not where the knowledge puts it", s.knowledge.npc_name(npc_id))
        return npc

    def _easiest_spawn(self, npc_id: int, nearest: Point) -> Point | None:
        """Of the spawns of ``npc_id`` within reach of the scope, the one of the least journey; ``None``: no way."""
        s = self.session
        spawns = s.knowledge.spawn_points(npc_id, self.scope)
        if self.scope is not None:
            spawns = spawns or [p for p in s.knowledge.spawn_points(npc_id) if s.distance(p.x, p.y) < OUT_OF_AREA]
        spawns = spawns or [nearest]
        efforts = {p: self.journey_effort(p) for p in spawns}
        best = min(efforts, key=efforts.get)
        return None if efforts[best] == float("inf") else best

    def _walk_around(self, npc: Npc) -> bool:
        """
        Walk next to ``npc`` through points around it: the server finds no path to a spot its geodata gets wrong
        (e.g. only the roof of the building the NPC stands in), but to the floor beside it.
        """
        s = self.session
        x, y, z = s.position
        if other_level(Point(x, y, z), Point(npc.x, npc.y, npc.z)):
            log.warning("%s is on another floor: %s, the character at %s", s.knowledge.npc_name(npc.npc_id),
                        (npc.x, npc.y, npc.z), s.position)
            return False
        start, led_away = math.atan2(y - npc.y, x - npc.x), 0  # the side facing the agent first
        for radius in (80, 160):
            for k in range(8):
                angle = start + (k + 1) // 2 * (1 if k % 2 else -1) * math.pi / 4
                spot = Point(int(npc.x + radius * math.cos(angle)), int(npc.y + radius * math.sin(angle)), npc.z)
                self.walk(spot, arrive=40, timeout=25)
                if s.distance(npc.x, npc.y) <= TALK_DISTANCE:
                    return True
                # 2026-12-31: into a house of Dion the server knew another way than the map, round the whole block, and
                # each new spot turned the character back half way: 20 walks to and fro in ten minutes
                led_away += s.distance(npc.x, npc.y) > LED_AWAY
                if led_away >= LED_AWAY_TIMES:
                    log.warning("The ways to %s lead away from it", s.knowledge.npc_name(npc.npc_id))
                    return False
        log.warning("Found no way to %s at %s", s.knowledge.npc_name(npc.npc_id), (npc.x, npc.y, npc.z))
        return False

    def go_to_npc(self, npc_id: int) -> bool:
        """Travel until ``npc_id`` is near, wherever it stands; :meth:`visit` then looks for it without a border."""
        s = self.session
        self.scope = None
        if npc_id in ROAMERS:
            spots = sorted((Point(*p) for p in ROAMERS[npc_id]), key=lambda p: s.distance(p.x, p.y))
            for spot in spots:  # nobody knows where it is at the moment: one place after the other
                if s.find_npc(npc_id) is not None:
                    return True
                self.reach(spot, arrive=600, interrupt=lambda: s.find_npc(npc_id) is not None)
                if s.wait_until(lambda: s.find_npc(npc_id) is not None, 3.0):
                    return True
            return False
        spawn = s.knowledge.nearest_spawn(npc_id, *s.position[:2])
        if spawn is None:
            log.warning("No spawn of %s known", s.knowledge.npc_name(npc_id))
            return False
        return s.distance(spawn.x, spawn.y) < 1500 or self.reach(spawn, arrive=900)

    # ------------------------------------------------------------------
    # Gatekeepers
    # ------------------------------------------------------------------

    def fee(self, npc_id: int, destination: str, listing: str | None = None) -> int | None:
        if any(npc_id == n for n, *_ in PASSAGES):
            return 0
        rows = [r for r in self.session.knowledge.teleports_of(npc_id)
                if (r["list_name"] == listing if listing else r["type"] == "NORMAL") and r["name"] == destination]
        return None if not rows else 0 if self._rides_free() else int(rows[0]["fee_count"])

    def _rides_free(self) -> bool:
        return self.session.char.level <= FREE_TELEPORT_LEVEL

    @recorded("teleport", lambda self, npc_id, destination, *a, **k: {"npc": npc_id, "destination": destination,
                                                                     "adena": self.session.adena})
    def teleport(self, npc_id: int, destination: str, by_foot: bool = False, listing: str | None = None) -> bool:
        """
        Ask gatekeeper ``npc_id`` for ``destination`` (a name of its list, of the list ``listing`` if given); ``True``
        once the character arrived. ``by_foot``: walk to the gatekeeper, not over others.
        """
        s, t = self.session, self.talker
        fee = self.fee(npc_id, destination, listing)
        if fee is None:
            log.warning("%s does not go to %s", s.knowledge.npc_name(npc_id), destination)
            return False
        if s.adena < fee:
            log.info("Teleport to %s costs %d adena, the character has %d", destination, fee, s.adena)
            s.journal.hint(REFUSED, "too little adena")
            return False
        listing_name = listing
        dialog = self.visit(npc_id, by_foot=by_foot)
        show = t.choose(dialog, rf"_showTeleports {re.escape(listing)}$" if listing else r"_showTeleports$")
        listing = t.follow(show) if show is not None else dialog
        link = t.choose(listing, rf"^{re.escape(destination)}(\W|$)", re.escape(destination.split(",")[0]))
        if link is None:
            log.warning("%s's list has no %s: %s", s.knowledge.npc_name(npc_id), destination,
                        [lk.text for lk in (listing.links if listing else [])])
            return False
        teleports = s.world.teleports
        if self.observer is not None:
            self.observer.leaving("gatekeeper", npc_id=npc_id, destination=destination, listing=listing_name, fee=fee)
        t.follow(link, expect=lambda: s.world.teleports > teleports, timeout=15.0)
        if s.world.teleports > teleports:
            s.idle(2.0)  # the new surroundings arrive
            log.info("Teleported to %s for %d adena", destination, fee)
            if self.observer is not None:
                self.observer.after_jump()
            return True
        log.warning("The teleport to %s did not happen", destination)
        if not s.world.dead and not self.fighter.attackers():
            self._refused = {**self._refused, (npc_id, destination): time.time() + REFUSED_S}
        return False

    # ------------------------------------------------------------------
    # Journeys
    # ------------------------------------------------------------------

    def _network(self) -> list[tuple[int, Point, list[Hop]]]:
        """(gatekeeper, where it stands, its ordinary destinations) of every gatekeeper that has some."""
        return [*self._towns(), *PASSAGES]

    def _towns(self) -> list[tuple[int, Point, list[Hop]]]:
        """Those of them that stand in towns."""
        return self.session.knowledge.gatekeepers()  # asked once: the client keeps the answer

    def in_a_town(self, x: float, y: float) -> bool:
        """Whether that spot, someone else's too, lies in a town that has a gatekeeper."""
        return any(stands.distance(x, y) < IN_TOWN for _, stands, _ in self._towns())

    def plan(self, goal: Point, adena: int | None = None, on_foot: bool = True,
             start: Point | None = None) -> list[Hop] | None:
        """
        The teleports of the least effort from here (or ``start``) to ``goal`` (``[]``: walk all the way), ``None``: no way.
        ``on_foot=False``: walking all the way was tried and does not lead there.
        """
        return self._plan(goal, adena, on_foot, start)[0]

    def journey_effort(self, goal: Point) -> float:
        """What the journey to ``goal`` takes (walks and teleports), in units walked; infinite: no way."""
        return self._plan(goal)[1]

    def _plan(self, goal: Point, adena: int | None = None, on_foot: bool = True,
              start: Point | None = None, daring: bool = False) -> tuple[list[Hop] | None, float]:
        s = self.session
        adena = s.adena if adena is None else adena
        start = start or Point(*s.position)
        best: dict[Point, float] = {start: 0.0}
        free, now, harsh, harsh_on = self._rides_free(), time.time(), self._harsh(), self._harsh(goal)
        queue = [(0.0, 0, start, 0, ())]

        def on_from(at: Point) -> float:
            """The effort of the walk from ``at`` to the goal; infinite: there is no way, or the character has just died on it."""
            if any(until > now and goal.distance(p.x, p.y) <= around
                   and (not daring and at.distance(a.x, a.y) < DEADLY_START if around
                        else at.distance(a.x, a.y) < SAME_ARRIVAL and not other_level(at, a))
                   for (a, p), (until, around) in self._dead_ends.items()):
                return float("inf")
            return _walk_effort(at, goal) + (HARSH_WAY_EFFORT if at in harsh_on and at not in harsh else 0.0)

        if on_foot and start.distance(goal.x, goal.y) > HARSH_WAY_EFFORT and s.knowledge is not None \
                and s.knowledge.harsh_ways([(start, goal)], s.char.level)[0]:
            harsh_on |= {start}  # a long walk from here is no better than one from a gatekeeper's destination

        count, found, found_effort = 0, None, on_from(start) if on_foot else float("inf")
        if found_effort < float("inf"):
            found = ()
        # out in the wilds: to the nearest one, however far
        walkable = max(GATEKEEPER_RANGE, min((_walk_effort(start, p) for _, p, _ in self._network()), default=0.0))
        while queue:
            effort, _, at, paid, hops = heapq.heappop(queue)
            if effort >= found_effort:
                break
            if (hops or on_foot) and effort + on_from(at) < found_effort:
                found, found_effort = hops, effort + on_from(at)
            for _, stands, offers in self._network():
                walk = _walk_effort(at, stands)
                if self._dead_ends.get((at, stands), (0.0, 0.0))[0] > now:
                    continue  # feet do not lead from there to this gatekeeper
                if walk == float("inf") or walk > (GATEKEEPER_RANGE if hops else walkable):
                    continue
                for hop in offers:
                    if hop.max_level is not None and s.char.level > hop.max_level \
                            or self._refused.get((hop.npc_id, hop.destination), 0.0) > now:
                        continue
                    hop = replace(hop, fee=0) if free else hop
                    total = effort + walk + TELEPORT_EFFORT + hop.fee * ADENA_EFFORT \
                        + (HARSH_EFFORT if hop.arrival in harsh and hop.arrival.distance(goal.x, goal.y) > HARSH_THERE else 0.0)
                    if paid + hop.fee <= adena and total < min(best.get(hop.arrival, float("inf")), found_effort):
                        best[hop.arrival] = total
                        count += 1
                        heapq.heappush(queue, (total, count, hop.arrival, paid + hop.fee, (*hops, hop)))
        if found is None and not daring and any(around for _, around in self._dead_ends.values()):
            return self._plan(goal, adena, on_foot, start, daring=True)  # the only way is one the character died on
        return (None, float("inf")) if found is None else (list(found), found_effort)

    def _harsh(self, goal: Point | None = None) -> frozenset[Point]:
        """
        The gatekeepers' destinations with aggressive monsters far above the character's level by the straight way on to
        ``goal`` (the walk there from a farther destination passes its last part just the same), ``None``: at the arrival.
        """
        level, knowledge = self.session.char.level, self.session.knowledge
        if knowledge is None:
            return frozenset()
        known = self._harsh_at[1] if self._harsh_at[0] == level else {}
        if goal not in known:
            arrivals = [a for a in {hop.arrival for _, _, hops in self._network() for hop in hops}
                        if goal is None or _walk_effort(a, goal) < float("inf")]
            harsh = knowledge.harsh_ways([(a, goal or a) for a in arrivals], level)
            kept = list(known.items())[-HARSH_KEPT:] if len(known) > HARSH_KEPT else known.items()
            known = {**dict(kept), goal: frozenset(a for a, bad in zip(arrivals, harsh) if bad)}
            self._harsh_at = (level, known)
        return known[goal]

    def footsteps(self, goal: Point, start: Point | None = None) -> list[Point]:
        """
        Spots :data:`FOOTSTEP` apart on the walk that ends a journey from ``start`` (the character) to ``goal``, as it would
        go after the last teleport; empty: no way is known.
        """
        start = start or Point(*map(int, self.session.position))
        hops = self.plan(goal, start=start)
        if hops is None:
            return []
        at = hops[-1].arrival if hops else start
        turns = self.nav.way(at, goal) if self.nav.geomap is not None else [goal]
        out = []
        for turn in turns or ():
            n = max(int(at.distance(turn.x, turn.y) // FOOTSTEP), 1)
            out += [Point(*(int(a + (b - a) * i / n) for a, b in zip((at.x, at.y, at.z), (turn.x, turn.y, turn.z))))
                    for i in range(1, n + 1)]
            at = turn
        return out

    def fare(self, goal: Point) -> int | None:
        """What the teleports to ``goal`` cost, from here or after a return to the town; ``None``: not enough adena."""
        hops = self.plan_from_town(goal)
        return None if hops is None else sum(hop.fee for hop in hops)

    def plan_from_town(self, goal: Point) -> list[Hop] | None:
        """:meth:`plan` from here, or when nothing leads there from here, after a Scroll of Escape to the town."""
        hops = self.plan(goal)
        if hops is None:
            x, y, _ = self.session.position
            towns = [stands for _, stands, _ in self._towns()]
            if towns:  # none: the reference is unavailable, no journey now
                hops = self.plan(goal, start=min(towns, key=lambda p: p.distance(x, y)))
        return hops

    def _scroll_saves(self, goal: Point, hops: list[Hop], walk: float) -> bool:
        """Whether a scroll to the nearest town and its gatekeeper leave :data:`SCROLL_SAVES` less to walk than the way from here."""
        rest = hops[-1].arrival.distance(goal.x, goal.y) if hops else 0.0
        if walk + rest < SCROLL_SAVES:
            return False
        x, y, _ = self.session.position
        town = min((stands for _, stands, _ in self._towns()), key=lambda p: p.distance(x, y), default=None)
        there = self.plan(goal, start=town) if town is not None else None
        if there is None:
            return False
        after = (there[-1].arrival if there else town).distance(goal.x, goal.y)
        return walk + rest - after >= SCROLL_SAVES

    def on_foot_to(self, goal: Point) -> Point | None:
        """Where the feet go first on the way to ``goal``: to a gatekeeper or there itself. ``None``: no way from here."""
        hops = self.plan(goal)
        return None if hops is None else self._stand(hops[0].npc_id) if hops else goal

    def read_out(self, goal: Point) -> bool:
        """
        Back to town by a scroll, when its gatekeeper sends towards ``goal``; if it has one, scrolls work here and nobody it
        leads would stay behind.
        """
        x, y, _ = self.session.position
        town = min((stands for _, stands, _ in self._towns()), key=lambda p: p.distance(x, y), default=None)
        return town is not None and bool(self.plan(goal, start=town)) and bool(self.session.item_count(SCROLL_OF_ESCAPE)) and time.time() >= self._no_scroll_until \
            and (self.observer is None or self.observer.may_leave()) and self.escape()

    def _stand(self, npc_id: int) -> Point:
        """Where the gatekeeper stands."""
        return next(p for n, p, _ in self._network() if n == npc_id)

    @recorded("escape", lambda self: {})
    def escape(self) -> bool:
        """
        Read a Scroll of Escape and wait until it takes the character to the nearest town. A blow breaks the cast: what
        attacks is dealt with first, and it is read again.
        """
        s, ignored = self.session, False
        for _ in range(ESCAPE_TRIES):
            if s.world.dead:
                return False
            if self.fighter.attackers():
                self._clear_to_read()
            if self._read_escape():
                return True
            if self._ignored and ignored:
                log.warning("The server ignores the Scroll of Escape: on foot for a while")
                self._no_scroll_until, self._ignored_at = time.time() + MUTE_S, Point(*s.position)
                return False
            ignored = self._ignored
            if s.world.dead or not self.fighter.attackers() and not ignored:
                return False
        return False

    def _clear_to_read(self, timeout: float = 180.0) -> None:
        """What attacks breaks the cast of a scroll: it is fought, or run from."""
        if not self.fighter.runs_on():
            self.fighter.defend(timeout=timeout, or_run=True)
        if self.fighter.attackers() and self.fighter.runs_on():
            self.fighter.shake_off()

    def _read_escape(self) -> bool:
        s = self.session
        scroll = next(iter(s.items_of(SCROLL_OF_ESCAPE)), None)
        if scroll is None or s.world.dead:
            return False
        teleports, deaths = s.world.teleports, s.world.events.deaths
        self._ignored = False
        self.nav.stand_up()  # 2026-12-27: one sat for 16 minutes, scroll and /unstuck refused
        s.idle(0.6)  # it is not read on the run
        if self.observer is not None:
            self.observer.leaving("escape")
        s.send(packets.build_use_item(scroll["object_id"]))
        log.info("Reading a Scroll of Escape")
        read_at = time.time()

        def broken() -> bool:
            """A blow broke the cast: no use to stand there for the rest of it."""
            return read_at < s.cast_broken_at < time.time() - BROKEN_S

        def ignored() -> bool:
            """It never began."""
            return time.time() - read_at > BEGINS_S and s.world.cast_until <= read_at and s.cast_broken_at <= read_at

        struck: list[tuple[float, float]] = []

        def doomed() -> bool:
            """
            It would be dead before the scroll is read. 2027-01-01: a healer stood still under two wolves for the ten seconds
            it took them, not half through with the cast.
            """
            if not self.fighter.attackers():
                struck.clear()
                return False
            now, hp = time.time(), s.char.cur_hp
            if not struck:
                struck.append((now, hp))
            since, before = struck[0]
            return now - since >= DOOM_S and (before - hp) / (now - since) * (s.world.cast_until - now) > hp

        s.wait_until(lambda: s.world.teleports > teleports or s.world.dead or broken() or ignored() or doomed(), ESCAPE_CAST_S)
        if s.world.teleports == teleports and not s.world.dead and doomed():
            s.journal.hint(INTERRUPTED, "it would not live to the end of the cast")
            s.send(packets.build_target_cancel(cast_too=True))
            s.idle(0.5)
            return False
        if s.world.teleports == teleports and not s.world.dead and ignored():
            s.journal.hint(REFUSED, "the server did nothing")
            s.send(packets.build_target_cancel(cast_too=True))
            s.idle(1.0)
            self._ignored = True
            return False
        if s.world.teleports == teleports or s.world.events.deaths > deaths:
            s.journal.hint(INTERRUPTED, "the cast was broken")
            return False
        s.idle(2.0)
        if self.observer is not None:
            self.observer.after_jump()
        return True

    @recorded("journey", lambda self, goal, *a, **k: {"to": [goal.x, goal.y, goal.z], "adena": self.session.adena})
    def reach(self, goal: Point, arrive: float = 400.0, interrupt=None) -> bool:
        """
        Get to ``goal`` over the gatekeepers it takes, then on foot. A death that ends in a town ends the journey:
        whoever sent the character decides whether it needs gear, buffs or another level before it tries again.
        """
        s = self.session
        if self.island is not None and self.island.inside() and not self.island.holds(goal) and not self.island.home():
            s.journal.hint(REFUSED, "no way off the island")
            return False
        deaths = self.fighter.deaths
        on_foot, walked, jumped, arrival, cut_off = True, False, False, None, False
        self.held_back = False
        if self.observer is not None:
            self.observer.before_journey()
        may_jump = self.observer is None or self.observer.may_leave()
        legs, shut_ways = 0, 0
        while legs < LEGS and shut_ways < SHUT_WAYS:
            legs += 1
            hops = self.plan(goal, on_foot=on_foot)
            may_jump = may_jump and (self.observer is None or self.observer.may_leave())  # a jump may have left one
            if not may_jump and (hops or on_foot is False):
                self.held_back = True
                s.journal.hint(REFUSED, "the windows could not follow a jump")
                return False
            walk = _walk_effort(Point(*s.position), self._stand(hops[0].npc_id) if hops else goal, levels=False) / DETOUR
            x, y, _ = s.position
            in_town = any(stands.distance(x, y) < IN_TOWN for _, stands, _ in self._towns())
            # not from where a gatekeeper has just sent it: the long walk from there was the plan
            # out of a tower or ruins nobody fights his way back to the entrance
            out = realm(Point(*s.position)) not in ABOVE and realm(goal) in ABOVE
            if not in_town and not jumped and may_jump and s.item_count(SCROLL_OF_ESCAPE) and time.time() >= self._no_scroll_until \
                    and (walk > ESCAPE_FROM or hops is None or out or self._scroll_saves(goal, hops, walk)) and self.escape():
                continue
            if hops is None and not in_town and not jumped and may_jump and not s.item_count(SCROLL_OF_ESCAPE) \
                    and self._unstuck():
                continue  # at the bottom of a mine, half the world from every gatekeeper
            if hops is None:
                s.journal.hint(REFUSED, "no way, or too little adena for it")
                if self.fare_need is not None:
                    self.fare_need.refused(goal)
                return False
            if not hops:
                teleports, began = s.world.teleports, Point(*s.position)
                if self.walk(goal, arrive=arrive, timeout=1800, interrupt=interrupt):
                    return True
                if self.fighter.deaths > deaths and (jumped or began.distance(goal.x, goal.y) > JOURNEY):
                    self._dead_end(arrival if jumped else began, goal, "died on the way", DEADLY_ROUND)
                if s.world.dead or interrupt is not None and interrupt():
                    s.journal.hint(INTERRUPTED, "dead" if s.world.dead else "called off")
                    return False
                if self.fighter.deaths > deaths and s.world.teleports != teleports:
                    s.journal.hint(INTERRUPTED, "died on the way")
                    return False
                if s.world.teleports == teleports:
                    if self.interrupted or s.distance(goal.x, goal.y) < GATEKEEPER_FROM:
                        return False
                    if jumped and arrival is not None and self._leads_on(arrival, goal, near=0.0) and self.nav.geomap is not None:
                        # there is a way, it was lost: on from here the next time. Lost again: something stands in it that
                        # the map does not know (2026-12-27: six times at one spot of the Plains of Dion)
                        self._lost[arrival, goal] = self._lost.get((arrival, goal), 0) + 1
                        if self._lost[arrival, goal] >= LOST_TIMES:
                            del self._lost[arrival, goal]
                            self._dead_end(arrival, goal, "lost on the way")
                        return False
                    if jumped and arrival is not None:  # another destination of the gatekeepers then
                        self._dead_end(arrival, goal, "no way")
                        on_foot, jumped, arrival = False, False, None
                        continue
                    if walked:
                        return False
                    on_foot, walked = False, True  # mountains between: over a gatekeeper then
                continue  # or in a town now: another plan from there
            if not self._leads_on(hops[-1].arrival, goal):
                self._dead_end(hops[-1].arrival, goal, "no way")
                legs, shut_ways = legs - 1, shut_ways + 1  # looked up, not travelled
                continue
            # 2026-12-30: by the Sea of Spores to the gatekeeper of the Elven Village, 30 000 off with no way on foot: back by a
            # scroll, and the same journey again, for hours
            shut = next(((a, b) for a, b in zip([Point(*s.position), *(h.arrival for h in hops)],
                                                [self._stand(h.npc_id) for h in hops]) if not self._leads_on(a, b)), None)
            if shut is not None:
                self._dead_end(*shut, "no way to the gatekeeper")
                legs, shut_ways = legs - 1, shut_ways + 1
                continue
            log.info("Journey to %s: %s", goal, " > ".join(f"{h.destination} ({h.fee})" for h in hops))
            if not self.teleport(hops[0].npc_id, hops[0].destination, by_foot=True, listing=hops[0].listing) \
                    and not s.world.dead:
                # no way down to the gatekeeper (2026-12-28 a member stood on a ledge with the clan's herb for ten
                # minutes, scrolls in the bag): to a town by a scroll, once
                if not cut_off and may_jump and self._stand(hops[0].npc_id).distance(*s.position[:2]) > TOWN \
                        and (self.escape() if s.item_count(SCROLL_OF_ESCAPE) else self._unstuck()):
                    cut_off = True
                    continue
                return False
            on_foot, jumped = True, not s.world.dead  # from the new place
            arrival = hops[0].arrival
        return False

    def _leads_on(self, arrival: Point, goal: Point, near: float = JOURNEY) -> bool:
        """Whether the map knows a way on foot from a gatekeeper's destination: looked up before the jump is paid for."""
        geomap = self.nav.geomap
        return geomap is None or arrival.distance(goal.x, goal.y) < near or self.nav.way(arrival, goal) is not None

    def _dead_end(self, arrival: Point, goal: Point, why: str, around: float = 0.0) -> None:
        log.info("Not from %s to %s again soon: %s", arrival, goal, why)
        self._dead_ends[arrival, goal] = (time.time() + DEAD_END_S, around)


def gatekeeper_network(tables) -> list[tuple[int, Point, list[Hop]]]:
    """
    (gatekeeper, where it stands, its ordinary destinations) of every gatekeeper that has some, from the reference
    tables (:class:`~.kbservice.tables.KbTables`): the knowledge service builds it once.
    """
    t = tables.teleports
    t = t[(t["fee_item_id"] == 57) & t["name"].notna()
          & ((t["type"] == "NORMAL") | ((t["type"] == "OTHER") & t["list_name"].notna()
                                        & (t["list_name"] != "OTHER")))]
    out = []
    for npc_id, rows in t.groupby("npc_id"):
        spawns = tables.spawn_points(int(npc_id))
        if not spawns or npc_id not in tables.npcs.index or tables.npcs.at[npc_id, "type"] != "Teleporter":
            continue
        hops = [Hop(int(npc_id), r.name_, int(r.fee_count), Point(int(r.x), int(r.y), int(r.z)),
                    None if r.type == "NORMAL" else r.list_name)
                for r in rows.rename(columns={"name": "name_"}).itertuples()
                if r.type == "NORMAL" or spawns[0].distance(r.x, r.y) < LIFT_RANGE]
        if not hops:
            continue
        out.append((int(npc_id), spawns[0], hops))
    return out

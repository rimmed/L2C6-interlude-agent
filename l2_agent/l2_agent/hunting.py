"""
Hunting: which ground to go to, whom to fight there, what to do when nothing is in sight, the dwarves' Spoil and the
way back after a death. The fight itself is :class:`combat.Fighter`'s.
"""

from __future__ import annotations

import logging
import math
import random
import time
from typing import Callable

from l2_client import packets

from .combat import RAID_CLEAR, Fighter, HuntResult, Tally, judge_hunt
from .config import CharacterConfig
from .deadly import DEATHS_S
from .density import HIGH, TOP
from .journal import recorded
from .knowledge import Area, Point
from .market.gather_wish import GatherWish
from .mind.servitor import ServitorKeeper
from .pets.keeper import companion
from .raids import RAID_SPAWNS
from .regions import FAR_LEVEL, FIRST_TOWNS, REGIONS, TOWNS
from .roles import SUPPORTS
from .rooms.keeper import FIGHTS_S
from .rooms.table import dungeon_at
from .session import Session
from .spells import reach
from .travel import Traveller, hops_effort

log = logging.getLogger(__name__)

#: seconds without a monster to fight in sight before the character looks around, and how far from the spot it goes
LOOK_AFTER_S, LOOK_RANGE = 5.0, (900.0, 2200.0)
#: so many places of a quest's monsters are tried one after the other
SPOTS_TRIED = 4
#: monsters this near to a hunting ground are hunted from it too
COMPANY = 2500.0
#: the way to a hunting ground may cost one part in so many of the purse
FARE_SHARE = 3
#: ... none for so much: one that costs no more than this many times the cheapest
CHEAP = 1.25
#: a way this long makes a hunting ground about a third as attractive
FAR = 8000.0
#: grounds this near to one without a way to it are left out
NO_WAY_AROUND = 1500.0
#: from FAR_LEVEL on the way to a new ground is looked for on the geodata first, for so many of them at most: a search
#: takes up to a second
WAYS_CHECKED = 8
#: a ground not jumped to because the windows could not follow is kept off this long
HELD_S = 600.0
#: a whole hunt with fewer kills than this was against too strong ones: the next is so many levels lower, up to so many.
#: 2026-12-27: a bishop of level 59 fought one orc of level 55 for a quarter of an hour, two kills in 31 minutes
FEW_KILLS, EASIER, EASIEST, ENOUGH_KILLS = 2, 4, 16, 6
#: grounds this near to one that killed the character are left to others: the way there is mostly the same
DEADLY_AROUND = 6000.0
#: put farther than this from the hunting ground alive (not a respawn): the hunt there is over
TELEPORTED_FAR = 3000.0
#: the dwarves' skill, the system messages that it worked (now or before) and the casts at one monster at most
SPOIL, SPOILED, SPOIL_TRIES = 254, (612, 357), 8
#: Sweeper takes the spoil out of the corpse: so many casts at most, this often; a corpse is gone after a while
SWEEPER, SWEEP_TRIES, SWEEP_EVERY_S, CORPSE_S = 42, 3, 1.5, 120.0
#: no hit for so long, out of a rest, while some monsters in sight stand among too many: another ground; and on a ground of its
#: own choice without any such. 2027-01-02, a trial: two stood 7 minutes among huts with monsters 200 away they saw no line to
CAMPS_S, NO_FIGHT_S = 90.0, 180.0
#: a hunting ground's level is wanted this far around the character's
GROUND_BELOW, GROUND_ABOVE = 4, 2
#: a support alone hunts monsters so many levels under its own, those that attack nobody first
SUPPORT_BELOW = (5, 3)
#: anybody alone from level TOP on. 2026-12-28, deaths an hour of 115 characters: 21-37 among monsters of its level, 2-4
#: among weak ones; a death costs the experience of half an hour there, of two hours from 70 on
HIGH_BELOW = (8, 3)
#: ... under level TOP: alone at 61-69 it was 0.9 M of experience an hour among monsters 8-12 levels lower and 1.4 M among those
#: 5-8 lower, with as many deaths (2026-12-28); what killed were the crowds (:data:`.density.DEEPER`), not the levels
MIDDLE_BELOW = (7, 2)
#: ... and that from this level on. 2027-01-02, 13.5 hours of some 200 characters of 40-45, deaths an hour alone: of mages 3.5
#: among monsters over their level, 1.9 at it, 1.0 among those 4-6 lower; of fighters 1.3, 1.3 and 0.45. The experience
#: an hour, less what the deaths took, was not lower there, for the mages the highest
LOWER_FROM = 40
#: one too high for that (``Hunter.lightly``) has this many levels to choose from: monsters 11 levels lower give nothing
LIGHTLY_SPAN = 4
#: where the grounds are looked for when the area has none for the level or all of them have killed it, from this level
#: on: the one the gatekeepers of the villages take on at. The fields of Dion begin at 18, those of Giran at 28; with 18
#: here whoever stood there at 15-17 found nothing and asked again every half a minute (2026-12-26)
ELSEWHERE_LEVEL = 15
#: under this level the least crowded ground will do where all have too many aggressive monsters: rather than none
CROWDED_UNTIL = 20
#: with no way to any ground of its level (no adena for it), monsters so many levels under it where it stands will do
LAST_BELOW = 20
#: a town this far off is looked through first about a third as often as one near by
FAR_TOWN = 60000.0
#: classes without an attack spell until this level (the Orc Mystic's first is Life Drain at 7): they fight with
#: the staff in a robe and died 400 times in an evening against 18 deaths of the Orc Fighters
WEAK_UNTIL = {49: 7}
#: in a dungeon: a monster gone for and not in the fight after this long is left alone for so long
REACHED_S, LEFT_ALONE_S = 40.0, 120.0
#: a nest is counted so far around a spot, with monsters down to so many levels below the character
RIM_REACH, RIM_BELOW = 1000.0, 15
#: a spot with no more than so many is good enough
RIM_FEW = 6
#: a raid boss farther up or down than this lives on another floor
RAID_FLOOR = 1000.0


class Hunter:
    """Picks the hunting ground and hunts there."""

    #: called between two fights: the treasure chests in sight (:class:`~.enchant.chests.ChestVisit`)
    chests: Callable[[float, bool], bool] | None = None
    #: it hunts on a ground of its own choice: one where it finds no fight is left
    _stands = False

    def __init__(self, session: Session, traveller: Traveller, fighter: Fighter, cfg: CharacterConfig):
        self.session = session
        self.traveller = traveller
        self.fighter = fighter
        self.cfg = cfg
        self.rng = random.Random()
        #: called between two monsters, out of a fight (``BuffRun.between``: the buffers of the process)
        self.between: Callable[[float], None] | None = None
        #: what players buy of the loot (:class:`~.market.gather_wish.GatherWish`): such grounds are liked more
        self.gather: GatherWish | None = None
        #: the hunting ground the character keeps to at the moment: its spawn row
        self.ground: dict | None = None
        #: spawns of quest monsters and hunting grounds without a way to them
        self._unreachable: set[Point] = set()
        #: a support too high to hunt alone does it all the same: monsters at least so many levels lower, where it is quiet;
        #: 0: as everybody
        self.lightly = 0
        #: the monsters live nowhere else and are wanted: back to where the character died, then
        self.must = False
        #: so many levels lower it hunts since the last hunts brought nearly nothing
        self._eased = 0
        #: grounds the character did not jump to because its windows could not follow: when (kept off a while)
        self._held: dict[Point, float] = {}
        #: hunting grounds where or on the way to which the character died, and when: forgotten as the deaths are
        self._deadly: dict[Point, float] = {}
        #: when a monster to fight was last in sight
        self._seen_at = 0.0
        #: this hunt alone: the monsters seen, whether too many others live where each stands; the last blow of a fight
        self._camps: dict[int, bool] = {}
        self._dungeon = False
        self._fought_at = 0.0
        #: monsters to spoil in this hunt; the target being spoiled: (object id, casts, when the last was, it worked)
        self._to_spoil: set[int] = set()
        self._spoiling: tuple[int, int, float, bool] = (0, 0, 0.0, False)
        #: the spoiled ones to be swept once they are dead: object id -> (casts of Sweeper, when the last was)
        self._to_sweep: dict[int, tuple[int, float]] = {}
        #: in a dungeon: (the monster gone for, since when); monsters without a way to them -> until when
        self._pull: tuple[int, float] = (0, 0.0)
        self._skip: dict[int, float] = {}

    # ------------------------------------------------------------------
    # The ground
    # ------------------------------------------------------------------

    def hunt_ground(self, wanted: float, keep: bool, until: Callable[[], bool], timeout: float) -> HuntResult | None:
        """
        Hunt for a while on the ground the character keeps to, or on a new one with monsters of about ``wanted``
        level; ``None`` when there is none or no way to it. ``keep=False``: the old one is boring by now.
        """
        s = self.session
        companion(s, ServitorKeeper).bring(self._stand_up)
        ground = self._choose_ground(wanted, keep)
        if ground is None:
            log.warning("No hunting ground for level %d", s.char.level)
            return None
        home = Point(int(ground["cx"]), int(ground["cy"]), int(ground["cz"]) if ground["cz"] == ground["cz"] else s.position[2])
        deaths = self.fighter.deaths
        # 2026-12-27: one joined a party on the way to its ground, and walked on for twelve minutes while they waited
        if not self.traveller.reach(home, arrive=600, interrupt=until) and s.distance(home.x, home.y) > 1500:
            self.ground = None
            if until() and self.fighter.deaths == deaths:  # called off on the way: nothing is wrong with the ground
                return HuntResult(reason="done")
            if self.traveller.held_back:  # not the ground's fault: another one on foot for now
                self._held[home] = time.time()
                return None
            # the fare for another try would be lost as well
            if self.fighter.deaths > deaths:
                self._deadly[home] = time.time()
            else:
                self._unreachable.add(home)
            return None
        if s.players_near(home.x, home.y, self.cfg.crowd_radius) > max(1.0, self.cfg.crowd_share * float(ground["count"])):
            log.info("Others already hunt %s: another ground", ground["name"])
            self.ground = None
        self._stands = True
        try:
            result = self.hunt(home, until=until, timeout=timeout,
                               spoil=self.gather.to_spoil() if self.gather is not None else None)
        finally:
            self._stands = False
        log.info("Hunt: %s", result)
        if result.deaths or not result.kills or result.reason == "teleported":
            self.ground = None  # too hard, empty or not to be stayed in
        if result.deaths:
            self._deadly[home] = time.time()
        elif result.reason == "teleported":
            self._unreachable.add(home)
        elif result.reason == "no fight":
            self.ground, self._held[home] = None, time.time()
        elif result.reason == "timeout" and result.kills < FEW_KILLS:
            self.ground, self._eased = None, min(self._eased + EASIER, EASIEST)
            log.info("%d kills in %.0f s: monsters %d levels lower next", result.kills, timeout, self._eased)
        elif result.kills >= ENOUGH_KILLS:
            self._eased = max(self._eased - 1, 0)
            if self.alone and (deadly := getattr(self.fighter, "deadly", None)) is not None:
                deadly.proved()
        return result

    def _choose_ground(self, wanted: float, keep: bool) -> dict | None:
        s = self.session
        level = s.char.level
        weak = level < WEAK_UNTIL.get(s.char.class_id, 0)
        below, above, ways = GROUND_BELOW, 0 if weak else GROUND_ABOVE, (weak,)
        if s.char.class_id in SUPPORTS and self.alone:
            below, above, ways = SUPPORT_BELOW[0], -SUPPORT_BELOW[1], (True, False)
            wanted = min(wanted, level - sum(SUPPORT_BELOW) / 2)
        lightly = self.lightly if self.alone else 0
        if lightly:
            below, above, wanted = lightly + LIGHTLY_SPAN, -lightly, min(wanted, level - lightly - 1.0)
        elif self.alone and level >= LOWER_FROM and above > -(lower := HIGH_BELOW if level >= TOP else MIDDLE_BELOW)[1]:
            below, above, wanted = max(below, lower[0]), -lower[1], min(wanted, level - sum(lower) / 2)
        below, wanted = below + self._eased, wanted - self._eased
        most = None if ServitorKeeper.of(s).pet() is not None else reach(s.char)
        if self.alone and most is not None and most < level + above:
            # its spells are too old for the monsters of its level, and no servitor fights for it
            below, above = max(below, level - most + GROUND_BELOW), min(above, most - level)
            wanted = min(wanted, most - 1.0)
        ceiling = self.ceiling
        if ceiling is not None:  # it died and died, wherever it went: weaker ones
            below, above = max(below, level - ceiling + GROUND_BELOW), min(above, ceiling - level)
            wanted = min(wanted, ceiling - 1.0)
        here = self.traveller.here
        if keep and self.ground is not None and not self.avoids(self.ground["cx"], self.ground["cy"]) \
                and level - below <= self.ground["level"] <= level + (above if above < 0 else GROUND_ABOVE) \
                and here.contains(self.ground["cx"], self.ground["cy"]):  # not the one on the island it has left
            return self.ground
        areas, checks, last = (here, *self._elsewhere()), WAYS_CHECKED if level >= FAR_LEVEL else 0, None
        crowded: list[dict] = []
        dear: list[dict] = []
        for passive, area in ((passive, area) for passive in ways for area in areas):
            grounds = s.knowledge.hunting_grounds(area, level, below=below, above=above, passive_only=passive)
            crowded = crowded or grounds
            grounds = self._open(grounds)
            if lightly:
                grounds = self._quiet(grounds)
            last = last or grounds
            free = [g for g in grounds if not self._shut(g)]
            while free:
                ground = self._draw(free, wanted)
                if level >= FAR_LEVEL and self._way(ground) == float("inf"):  # then none of them has one
                    dear += free
                    break
                if checks <= 0 or self._has_way(ground):
                    return self._take(ground)
                checks -= 1
                self._unreachable.add(self._middle(ground))
                free = [g for g in free if not self._shut(g)]
        if not lightly and below < LAST_BELOW < level:
            easier = s.knowledge.hunting_grounds(here, level, below=LAST_BELOW, above=-below - 1, passive_only=False)
            easy = [g for g in self._open(easier) if not self._shut(g)]
            paid = [g for g in easy if self._way(g) < float("inf")]
            if paid:
                return self._take(self._draw(paid, wanted))
            dear += easy
        if not last and not lightly and level < CROWDED_UNTIL and (least := self._least_crowded(crowded)):
            return self._take(self._draw(least, wanted))
        if cheap := self._cheapest(dear):
            return self._take(self._draw(cheap, wanted))
        # nothing with a way to it: what there is, as a try
        return self._take(self._draw(last, wanted)) if last and not lightly else None

    def _cheapest(self, grounds: list[dict]) -> list[dict]:
        """
        Of ``grounds``, none of them to be had for a part of the purse, those that cost the least to get to. 2027-01-02: with
        50 000 adena one paid 39 000 for a ground beyond Schuttgart, died there and stood in Rune with 19 adena for the day.
        """
        fares = [(fare, g) for g in grounds if (fare := self.traveller.fare(self._middle(g))) is not None]
        least = min((fare for fare, _ in fares), default=0)
        return [g for fare, g in fares if fare <= least * CHEAP]

    def _bearable(self, grounds: list[dict]) -> list[dict]:
        """Those of ``grounds`` that did not kill it lately, outside the dungeons."""
        return [g for g in grounds if not self.avoids(g["cx"], g["cy"]) and not self._killed_it(g) and self._outside(g)]

    def _least_crowded(self, grounds: list[dict]) -> list[dict]:
        """Of ``grounds``, all of them with too many aggressive monsters, those with the fewest."""
        grounds = [g for g in self._bearable(grounds) if not self._shut(g)]
        density = getattr(self.fighter, "density", None)
        if density is None or not grounds:
            return grounds
        around = density.fierce([(p.x, p.y, p.z) for p in map(self._middle, grounds)])
        return [g for g, n in zip(grounds, around) if n == min(around)]

    def _open(self, grounds: list[dict]) -> list[dict]:
        """The :meth:`_bearable` ones of ``grounds`` without too many aggressive monsters."""
        grounds = self._bearable(grounds)
        packed = self.too_much([(g["cx"], g["cy"], g["cz"]) for g in grounds])
        return [g for g, much in zip(grounds, packed) if not much]

    def _quiet(self, grounds: list[dict]) -> list[dict]:
        """Those of ``grounds`` without packs and with hardly an aggressive monster around (:meth:`.density.Density.quiet`)."""
        density = getattr(self.fighter, "density", None)
        if density is None or not grounds:
            return grounds
        spots = [self._middle(g) for g in grounds]
        return [g for g, quiet in zip(grounds, density.quiet([(p.x, p.y, p.z) for p in spots])) if quiet]

    def _take(self, ground: dict) -> dict:
        self.ground = ground
        log.info("New hunting ground: %s (level %d, %d of them)", ground["name"], ground["level"], ground["count"])
        return ground

    def _draw(self, rows: list[dict], wanted: float) -> dict:
        """One of ``rows`` by chance: near ones with many monsters of about the ``wanted`` level mostly."""
        worth = [math.exp(-((g["level"] - wanted) ** 2) / 4.0) * max(float(g["count"]), 1.0)
                 * (self.gather.liking(g["npc_id"]) if self.gather is not None else 1.0) for g in rows]
        density = getattr(self.fighter, "density", None)
        if density is not None and rows and self.session.char.level >= HIGH:  # what a likely death there costs
            spots = [self._middle(g) for g in rows]
            worth = [w * share for w, share in zip(worth, density.worth([(p.x, p.y, p.z) for p in spots],
                                                                        [g["level"] for g in rows]))]
        weights = []
        for g in rows:
            # a place is worth all the fitting monsters around it, not only those of the one spawn
            company = sum(w for w, q in zip(worth, rows) if math.hypot(q["cx"] - g["cx"], q["cy"] - g["cy"]) < COMPANY)
            weights.append(company / (1.0 + self._way(g) / FAR) ** 1.5 + 1e-9)
        return self.rng.choices(rows, weights=weights)[0]

    def _middle(self, ground: dict) -> Point:
        z = ground["cz"]
        return Point(int(ground["cx"]), int(ground["cy"]), int(z if z == z else self.session.position[2]))

    def _shut(self, ground: dict) -> bool:
        """Whether no way was found to a place near ``ground``, or it was not to be jumped to lately."""
        x, y, now = ground["cx"], ground["cy"], time.time()
        return any(p.distance(x, y) < NO_WAY_AROUND for p in self._unreachable) \
            or any(p.distance(x, y) < NO_WAY_AROUND and now - at < HELD_S for p, at in self._held.items())

    def _outside(self, ground: dict) -> bool:
        """
        Not in a catacomb or necropolis, unless the character is in it: only their gatekeeper lets in who takes part in
        the Seven Signs (:mod:`.signs`). From level 66 on most of the spawns of the level are there.
        """
        spot = self._middle(ground)
        found = dungeon_at(spot.x, spot.y, spot.z)
        return found is None or found == dungeon_at(*self.session.position)

    def _has_way(self, ground: dict) -> bool:
        """Whether feet lead to ``ground`` from where the last gatekeeper puts the character: asked before the fare is paid."""
        geomap = getattr(getattr(self.traveller, "nav", None), "geomap", None)
        if geomap is None:
            return True
        goal = self._middle(ground)
        hops = self.traveller.plan(goal, adena=self.session.adena // FARE_SHARE)
        if hops is None:
            return False
        return geomap.find_path(hops[-1].arrival if hops else Point(*map(int, self.session.position)), goal) is not None

    def _stand_up(self) -> None:
        self.traveller.nav.stand_up()

    def _elsewhere(self) -> list[Area]:
        """
        The surroundings of the other towns, in the order to look for a ground in them: from :data:`.regions.FAR_LEVEL` on
        those that suit the level, the near ones mostly first (else everybody of a level would stand in the same fields).
        Too young for the towns: its own land, then those of the other races. 2026-12-29 seven of level 5-12 went to Gludin and
        Gludio to trade, found nothing to hunt there and stood for an hour.
        """
        level, (x, y, _) = self.session.char.level, self.session.position
        if level < FAR_LEVEL:
            if level >= ELSEWHERE_LEVEL:
                return [town.area for town in FIRST_TOWNS]
            own, here = self.traveller.region.area, self.traveller.here
            others = sorted((r.area for r in REGIONS.values() if r.area != own), key=lambda a: a.away(x, y))
            return [area for area in (own, *others) if area != here]
        towns = [town.area for town in TOWNS if town.suits(level)]
        return sorted(towns, key=lambda a: self.rng.random() ** ((1.0 + a.away(x, y) / FAR_TOWN) ** 1.5), reverse=True)

    def avoids(self, x: float, y: float) -> bool:
        """Whether the character died too often at (x, y) lately (:class:`~.deadly.DeadlyPlaces`)."""
        deadly = getattr(self.fighter, "deadly", None)
        return deadly is not None and deadly.avoids(x, y, self.session.char.level, time.time(), self.alone)

    def _killed_it(self, ground: dict) -> bool:
        """Whether a ground near by, or the way there, killed the character lately."""
        return any(time.time() - at < DEATHS_S and p.distance(ground["cx"], ground["cy"]) < DEADLY_AROUND
                   for p, at in self._deadly.items())

    @property
    def ceiling(self) -> int | None:
        """The strongest monsters it goes to alone after its deaths of late (:meth:`~.deadly.DeadlyPlaces.ceiling`)."""
        deadly = getattr(self.fighter, "deadly", None)
        return deadly.ceiling(self.session.char.level, time.time()) if deadly is not None and self.alone else None

    @property
    def alone(self) -> bool:
        party = getattr(self.session, "party", None)
        return party is None or not party.members

    def too_much(self, points: list[tuple[float, float, float]], passing: bool = False,
                 home: tuple[float, float, float] | None = None) -> list[bool]:
        """
        Whether too many aggressive monsters live around each of ``points`` for the character (:mod:`.density`), to hunt there
        or only to talk to somebody (``passing``); ``home``: where it hunts with as many around already.
        """
        density = getattr(self.fighter, "density", None)
        if density is None or not points:
            return [False] * len(points)
        z = self.session.position[2]
        return density.too_much([(px, py, pz if pz == pz else z) for px, py, pz in points],
                                **({"fewer": 1} if self.ceiling is not None else {}), passing=passing, home=home)

    def least_packed(self, points: list[Point]) -> list[Point]:
        """The third of ``points`` with the fewest monsters around, peaceful ones of a nest too: the rim of an ant hill, not its middle."""
        s = self.session
        if getattr(self.fighter, "density", None) is None or len(points) < 3:
            return points
        # a place is listed once for every monster of it: the full ones would raise the limit
        around = {p: sum(1 for _, _, z, _ in s.knowledge.threats(p, p, s.char.level - RIM_BELOW, RIM_REACH, company=True)
                         if abs(z - p.z) < RIM_REACH / 2) for p in dict.fromkeys(points)}
        limit = max(sorted(around.values())[(len(around) - 1) // 3], RIM_FEW)
        return [p for p in points if around[p] <= limit]

    def clear_of_raids(self, points: list[Point]) -> list[Point]:
        """Those of ``points`` with no raid boss near, where the fighter begins no fight; all of them when there are no others."""
        clear = [p for p in points if not any(p.distance(x, y) < RAID_CLEAR and abs(p.z - z) < RAID_FLOOR
                                              for x, y, z in RAID_SPAWNS)]
        return clear or points

    def _way(self, ground: dict) -> float:
        """The effort to get to ``ground``, in units walked: over the gatekeepers for a part of the purse, or on foot."""
        x, y, z = self.session.position
        goal = self._middle(ground)
        hops = self.traveller.plan(goal, adena=self.session.adena // FARE_SHARE)
        if hops is None:
            return float("inf")
        return hops_effort(hops) + (hops[-1].arrival if hops else Point(x, y, z)).distance(goal.x, goal.y)

    def go_to_monsters(self, monsters, interrupt: Callable[[], bool] | None = None) -> Area | None:
        """
        Travel to a place where ``monsters`` live; the area around it to hunt them in, ``None``: not reached, or
        ``interrupt()`` ended the way.
        """
        companion(self.session, ServitorKeeper).bring(self._stand_up)
        for _ in range(SPOTS_TRIED):
            spot = self._monster_spot(monsters)
            if spot is None:
                return None
            if self.traveller.reach(spot, arrive=900, interrupt=interrupt):
                return Area("quest hunt", spot.x - 7000, spot.x + 7000, spot.y - 7000, spot.y + 7000)
            if self.traveller.interrupted or self.session.world.dead:
                return None
            if not any(p != spot and p not in self._unreachable for m in monsters
                       for p in self.session.knowledge.spawn_points(m)):
                return None  # there is no other: the next try may start from a better place
            self._unreachable.add(spot)  # the middle of a territory may lie in a rock: another one then
        return None

    def _monster_spot(self, monsters) -> Point | None:
        """A spawn of ``monsters`` to go to: one of the near ones, else the one with company that is cheap to reach."""
        s, k = self.session, self.session.knowledge
        x, y, _ = s.position
        spots = [p for m in monsters for p in k.spawn_points(m) if p not in self._unreachable]
        safe = [p for p in spots if not self.avoids(p.x, p.y)]
        spots = self.clear_of_raids(safe or (spots if self.must else []))
        spots = [p for p, danger in zip(spots, k.dangerous_at(spots, s.char.level)) if not danger] or spots
        packed = self.too_much([(p.x, p.y, p.z) for p in spots])
        spots = [p for p, much in zip(spots, packed) if not much] or spots
        if self.must or all(packed):  # what is not fierce comes to the help of the others all the same
            spots = self.least_packed(spots)
        if not spots:
            return None
        here = [p for p in spots if p.distance(x, y) < 6000]
        if here:
            return self.rng.choice(here)

        def effort(p: Point) -> float:
            hops = self.traveller.plan_from_town(p)
            if hops is None:
                return float("inf")
            last = hops[-1].arrival if hops else Point(x, y, 0)
            company = sum(1 for q in spots if q.distance(p.x, p.y) < 3000)
            return (hops_effort(hops) + last.distance(p.x, p.y)) / math.sqrt(company)

        spot = min(self.rng.sample(spots, min(12, len(spots))), key=effort)
        return spot if effort(spot) < float("inf") else None

    # ------------------------------------------------------------------
    # The hunt
    # ------------------------------------------------------------------

    @recorded("hunt", lambda self, home, *a, monsters=None, **k: {"home": [home.x, home.y, home.z],
                                                                "monsters": sorted(monsters or [])}, judge_hunt)
    def hunt(self, home: Point, until: Callable[[], bool], timeout: float = 1800.0, max_deaths: int = 3,
             monsters: set[int] | None = None, spoil: set[int] | None = None) -> HuntResult:
        """
        Fight around ``home`` until ``until()`` holds. ``monsters``: template ids the character may fight, see
        :meth:`combat.Fighter.ready`. Who is alone does not come back after a death, whatever ``max_deaths`` says. ``spoil``: those of them a dwarf must spoil before the kill (a quest counts no
        other). In a catacomb or necropolis the keeper of the rooms leads (:mod:`rooms.keeper`): from room to room,
        ``home`` is only where it came in.
        """
        self._camps, self._fought_at = {}, time.time()
        self.fighter.off_limits = lambda entries: self._in_camps(home, entries)
        try:
            return self._hunt(home, until, timeout, 1 if self.alone else max_deaths, monsters, spoil)
        finally:
            self.fighter.off_limits = None
            self.fighter.rooms.own_rest(False)

    def _in_camps(self, home: Point, entries: list[dict]) -> list[dict]:
        """
        Of the monsters in sight those one alone leaves alone for the company they stand in, by the rule its ground was chosen
        by (:meth:`too_much`). Each is looked at once: it stays about its spawn. 2027-01-02: from a spot fit for one the nearest
        monster after the other led into the camp beside it; 91 of 158 who died alone at a quest stood where none may hunt.
        """
        if not self.alone or self._dungeon:
            return []
        new = [e for e in entries if e["object_id"] not in self._camps]
        if new:
            spots = [(e["x"], e["y"], e.get("z", home.z)) for e in new]
            self._camps.update(zip((e["object_id"] for e in new), self.too_much(spots, home=(home.x, home.y, home.z))))
        return [e for e in entries if self._camps[e["object_id"]]]

    def _no_fight(self, now: float) -> bool:
        """
        Whether it stands about without a fight for so long that another place is better. To have a target is no fight: one
        behind a wall is chosen again and again.
        """
        world = self.session.world
        if world.dead or world.sitting or self.fighter.attackers(now):
            self._fought_at = now
        self._fought_at = max(self._fought_at, world.last_hit_at)
        return now - self._fought_at > (CAMPS_S if any(self._camps.values()) else NO_FIGHT_S)

    def _hunt(self, home: Point, until: Callable[[], bool], timeout: float, max_deaths: int, monsters: set[int] | None,
              spoil: set[int] | None) -> HuntResult:
        s, fighter = self.session, self.fighter
        world = s.world
        world.home = (home.x, home.y, home.z)
        tally = Tally(fighter)
        deadline = time.time() + timeout
        was_dead = False
        teleports = world.teleports
        self._to_spoil = spoil or set()
        while True:
            if was_dead and not world.dead:
                # respawned in town: back to the hunting ground (the walk fights back on the way)
                s.idle(2.0)
                log.info("Back to the hunting ground at %s", home)
                fighter.recover()
                self.traveller.reach(home, arrive=400)
                world.home = (home.x, home.y, home.z)
            was_dead = world.dead
            if world.teleports != teleports and not world.dead:
                teleports = world.teleports
                if s.distance(home.x, home.y) > TELEPORTED_FAR:
                    # the server put it elsewhere alive (a zone that sends players out): this ground is no good
                    log.info("Teleported away from the hunting ground to %s", s.position)
                    return tally.result("teleported")
            if until():
                return tally.result("done")
            if time.time() > deadline:
                return tally.result("timeout")
            if fighter.deaths - tally.deaths >= max_deaths:
                return tally.result("deaths")
            s.pump(0.05)
            now = time.time()
            if self.between is not None and not world.dead and not fighter.attackers(now) \
                    and not world.target_alive() and not fighter.loot_near():
                self.between(now)  # out of a fight: the buffers (l2_agent.buffrun)
                now = time.time()
            if self.chests is not None and not world.dead and not world.sitting and not fighter.attackers(now) \
                    and not world.target_alive() and not fighter.loot_near() and self.chests(now, self.alone):
                continue
            if not world.dead and self._calls_servitor(now):
                continue
            rooms = fighter.rooms
            in_rooms = self._dungeon = not world.dead and rooms.tick(now)
            rooms.own_rest(in_rooms)
            if in_rooms and self._by_rooms(rooms, now, until, monsters):
                if rooms.order.kind == "leave" and s.distance(rooms.order.spot.x, rooms.order.spot.y) <= 400:
                    return tally.result("too strong")
                continue
            if not world.dead and self._sweep(now):
                continue
            if fighter.ready(now, monsters) and not self._spoil(now):
                fighter.decide(now)
            if (self._stands or any(self._camps.values())) and self.alone and not in_rooms and self._no_fight(now):
                log.info("No fight for a while around %s: another place", home)
                return tally.result("no fight")
            if timeout > 60 and not in_rooms:
                self._look_around(home, monsters, until, deadline)

    def _calls_servitor(self, now: float) -> bool:
        """Out of a fight a summoner sees to its servitor (a necromancer before the loot: the corpse is gone soon), others to their pet."""
        s, fighter = self.session, self.fighter
        keeper = companion(s, ServitorKeeper)
        keeper.say = None
        return keeper.tick(now, calm=not fighter.attackers(now) and not s.world.target_alive())

    def _by_rooms(self, rooms, now: float, until: Callable[[], bool], monsters: set[int] | None) -> bool:
        """In a dungeon: what the keeper of the rooms says; ``False``: a fight or the loot, the model's part."""
        s, world = self.session, self.session.world
        order = rooms.retreat(now, True)
        if order is not None:
            self._pull = (0, 0.0)
            rooms.act(order, self.traveller.nav, until, now)
            return True
        mob, since = self._pull
        engaged = rooms.engaged(now)
        if mob and (mob not in rooms.monsters() or now - since > REACHED_S and mob not in engaged):
            if mob in rooms.monsters():
                self._skip[mob] = now + LEFT_ALONE_S
            mob, self._pull = 0, (0, 0.0)
        if engaged or mob or self.fighter.loot_near():
            for oid in list(world.char.radar.entries):
                if oid not in engaged and oid != mob:
                    world.ignore_target(oid, FIGHTS_S / 4, now)  # the model sees the fight only
            rooms.sit(False, now)
            return False
        self._skip = {m: t for m, t in self._skip.items() if t > now}
        other = {m for m, e in rooms.monsters().items() if monsters is not None and e.get("npc_id") not in monsters}
        order = rooms.decide(now, skip=self._skip.keys() | other)
        if order.kind == "hit" and order.mob:
            rooms.sit(False, now)
            world.ignored.pop(order.mob, None)
            entry = world._ignored_entries.pop(order.mob, None)
            if entry is not None:
                world.char.radar.entries[order.mob] = entry
            self._pull = (order.mob, now)
            self.fighter.engage(order.mob)
            return False
        rooms.act(order, self.traveller.nav, until, now)
        return True

    def _look_around(self, home: Point, monsters: set[int] | None, until: Callable[[], bool], deadline: float) -> None:
        """Nothing to fight in sight: walk about the hunting ground until there is (the spawns lie far apart there)."""
        s, world = self.session, self.session.world
        geomap = self.traveller.nav.geomap

        def in_sight() -> bool:
            return any(monsters is None or e.get("npc_id") in monsters for e in world.char.radar.entries.values())

        now = time.time()
        # other players' drops and its own far ones stay where they are: they must not hold the character
        if in_sight() or self.fighter.attackers(now) or world.dead or world.sitting or self.fighter.loot_near():
            self._seen_at = now
            return
        if geomap is None or now - self._seen_at < LOOK_AFTER_S:
            return
        for _ in range(5):
            angle, far = self.rng.uniform(0, 2 * math.pi), self.rng.uniform(*LOOK_RANGE)
            x, y = int(home.x + far * math.cos(angle)), int(home.y + far * math.sin(angle))
            z = geomap.height_near(x, y, home.z)
            if z is None or abs(z - home.z) > 600 or self.alone and self.too_much([(x, y, z)], home=(home.x, home.y, home.z))[0]:
                continue
            if geomap.find_path(Point(*s.position), Point(x, y, z)):
                self.traveller.walk(Point(x, y, z), arrive=150, timeout=min(60.0, max(deadline - now, 1.0)),
                                    interrupt=lambda: in_sight() or until())
                break
        else:  # in a hole, or off the ground: back to its middle (out of the hole, if that is what it is)
            self.traveller.walk(home, arrive=100, timeout=min(60.0, max(deadline - now, 1.0)))
        self._seen_at = time.time() - LOOK_AFTER_S + 2.0

    def _sweep(self, now: float) -> bool:
        """Cast Sweeper at a spoiled monster that is dead; ``True`` while the hunt waits for it."""
        s = self.session
        for oid, (casts, at) in list(self._to_sweep.items()):
            npc = s.npcs.get(oid)
            if npc is None or casts >= SWEEP_TRIES or now - at > CORPSE_S:
                del self._to_sweep[oid]  # swept, or the corpse is gone
            elif npc.dead:
                if casts == 0 or now - at >= SWEEP_EVERY_S:
                    if s.world.target_id != oid:
                        s.send(packets.build_action(oid, npc.x, npc.y, npc.z))
                    s.send(packets.build_use_skill(SWEEPER))
                    self._to_sweep[oid] = (casts + 1, now)
                    self.fighter.did.append((round(now % 1000, 1), "sweep", casts + 1))
                return True
        return False

    def _spoil(self, now: float) -> bool:
        """Cast Spoil at a target whose kill counts only when spoiled; ``True`` while the fight waits for it."""
        s, world = self.session, self.session.world
        target = world.char.radar.entries.get(world.target_id) if world.target_id and world.target_alive() else None
        if target is None or target.get("npc_id") not in self._to_spoil or not any(k["id"] == SPOIL for k in s.char.skills):
            return False
        target_id, tries, at, done = self._spoiling
        if target_id != world.target_id:
            target_id, tries, at, done = world.target_id, 0, 0.0, False
        if not done and tries and any(t >= at and m in SPOILED for t, m in s.system_messages):
            done = True
            self._to_sweep[target_id] = (0, now)
            log.debug("Spoiled %s after %d", target.get("name"), tries)
        self._spoiling = (target_id, tries, at, done)
        if done or tries >= SPOIL_TRIES:
            return False
        far = world.distance_to(target["x"], target["y"])
        if now - at > 3.0 + min(far, 1500.0) / 120.0 * (tries == 0):
            s.send(packets.build_use_skill(SPOIL))  # the server walks up to the target first
            self._spoiling = (target_id, tries + 1, now, False)
            self.fighter.did.append((round(now % 1000, 1), "spoil", tries + 1))
        return True

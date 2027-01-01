"""
Path finding on the geodata (``l2jc6_geodata.parquet``, see ``l2_NN/tools/geodata2parquet.py``).

The server finds no path for some walks a player can make (into a shop whose counter shuts the merchant in, out of
a building whose cell holds only the roof, around the village fence), so the agent plans its own and sends the turns
as ordinary moves. The search itself (``pathfinder.py``, ``_astar.c``) is an A* in C that follows the server's rules for
a step; straight legs between its turns make the route.

The geodata has the sea bottom as ground, but a character in the water swims: slowly, for as long as its breath lasts.
So the paths go through the water zones (``l2jc6_zones.parquet``) only where the way around them is much longer.
Regions are read from the table when a path needs them, one row group each, and kept as ``.npy`` files in a shared
cache (``L2_GEO_CACHE``, default ``/dev/shm/l2_geocache``) that every agent maps into memory: a region takes about
300 MB, held once by the system for a whole fleet instead of once per agent.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from . import pathfinder
from .knowledge import DATA_DIR, Point

if TYPE_CHECKING:
    from .groundmap import GroundMap
    from .waytaste import Trip

log = logging.getLogger(__name__)

CELL = 16
REGION_CELLS = 2048
TILE_ZERO_X, TILE_ZERO_Y = 20, 18
#: the deepest step down (world units) between neighbour cells the agent takes ...
MAX_STEP = 48
#: a creature this far above or below the ground at most stands on it: the height of its spawn is not that of the ground
FLOATS = 128
#: ... and the highest climb: the server stops a move whose ground rises more than this from one cell to the next
#: (GeoEngine.HEIGHT_INCREASE_LIMIT); routes with steps of 41-48 up stalled in the Elven Village
MAX_CLIMB = 40
#: cells of room around start and goal the search may use; a failed search tries again with the next
MARGINS = (256, 1024)
#: sizes (powers of two) of the search's node table, the next when one is full (the last one full: no way)
NODE_BITS = (18, 21)
#: ... for a character sent deep into mines and lairs: 160 MB (340 MB) and seconds of search, for a way of 100000 units
FAR_NODE_BITS = (*NODE_BITS, 23, 24)
#: a way that took so long to find (s) is kept: from a spot within so many units of it the character gets back to it
LONG_SEARCH_S, BACK_TO_WAY = 1.0, 2500.0
#: the longest straight walk between two turns (cells)
LONGEST = 150
#: a goal cell may be wrong (a roof): the reachable cell nearest to it within this many cells will do
GOAL_CELLS = 14
#: a short way back goes no farther than so many cells round the two places (:meth:`GeoMap.comes_back`)
BACK_CELLS = 48
NO_WAY_S = 600.0
#: ... from the same square of so many cells
NO_WAY_CELLS = 64
#: a quick search that found no way (a goal on a wall, inside a fence) is not tried again for so long from the same
#: smaller square: a follower re-plans its walk every few steps, and the same failed search cost it again each time
QUICK_NO_WAY_S, QUICK_NO_WAY_CELLS = 120.0, 16
#: a run, units a second (the server moves a character ten times a second)
RUN = 150.0
#: regions kept mapped
CACHE = 6
#: a way to a player's taste may be so many times as long as the straight line, or as the shortest way, but no longer:
#: with so much of the taste it is tried again, then the shortest one is taken
DETOUR, LESS_TASTE = 1.35, 0.4
#: the farthest goal (cells along an axis) a path is searched to; a longer one needs a gatekeeper
MAX_SIDE = 6000
#: the regions as .npy files, mapped by every agent (written once by the first that needs one), in a directory per
#: state of the geodata table: a repaired table is not read from the old files
CACHE_DIR = Path(os.environ.get("L2_GEO_CACHE", "/dev/shm/l2_geocache"))


class GeoMap:
    """The cell grid of the regions in the geodata table."""

    node_bits = NODE_BITS
    #: the last way that took long to find: (cell of its goal, its turns, whether it keeps away from monsters)
    _long_way: tuple[tuple[int, int], list[Point], bool] | None = None
    #: the roads and the monsters' fields, for the ways to a player's taste; ``None``: every way is the shortest one
    ground: GroundMap | None = None

    def __init__(self, path: Path | str = DATA_DIR / "l2jc6_geodata.parquet",
                 zones: Path | str | None = DATA_DIR / "l2jc6_zones.parquet"):
        self.path = Path(path)
        stat = self.path.stat()
        self.cache_dir = CACHE_DIR / f"{stat.st_mtime_ns:x}_{stat.st_size:x}"
        zones = Path(zones) if zones is not None and Path(zones).exists() else None
        zstat = zones.stat() if zones is not None else None
        water_file = self.cache_dir / (f"water_{zstat.st_mtime_ns:x}_{zstat.st_size:x}.json" if zstat else "water_none.json")
        if not (self.cache_dir / "index.npy").exists() or not water_file.exists():
            _prep("index", str(self.path), str(zones or ""), str(self.cache_dir), str(water_file))
        #: (rx, ry) -> (row group, row in it) of the region
        self.index = {(int(rx), int(ry)): (int(g), int(o)) for rx, ry, g, o in np.load(self.cache_dir / "index.npy")}
        self._regions: OrderedDict[tuple[int, int], tuple[np.ndarray, np.ndarray, np.ndarray]] = OrderedDict()
        self.water = [_Zone(z["shape"], z["nodes"], z["min_z"], z["max_z"], z["radius"])
                      for z in json.loads(water_file.read_text())]
        #: the regions as the rough search to a taste sees them
        self._coarse: dict[tuple[int, int], np.ndarray | None] = {}
        self._views: OrderedDict[tuple[int, int, int, int], tuple] = OrderedDict()
        #: goal cells found out of reach, until when to take that for granted
        self._no_way: dict[tuple, float] = {}
        self._wet: dict[tuple[int, int, int], bool] = {}
        # one map for all the characters of a process: the windows search on a worker thread while the main character
        # searches on its own; the caches are kept under this lock, the searches (C, without the GIL) run outside it
        self._lock = threading.RLock()
        #: searches by thread name: [calls, seconds, failed, failed seconds] (``stats``)
        self._stats: dict[str, list] = {}
        log.info("Geodata: %d region(s), %d water zone(s)", len(self.index), len(self.water))

    # ------------------------------------------------------------------
    # Regions and cells
    # ------------------------------------------------------------------

    def region(self, rx: int, ry: int) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
        """(layers, height, nswe) arrays of region ``rx_ry``, read on first use."""
        key = (rx, ry)
        with self._lock:
            if key in self._regions:
                self._regions.move_to_end(key)
                return self._regions[key]
            where = self.index.get(key)
            if where is None:
                return None
            data = self._mapped(key, *where)
            self._regions[key] = data
            while len(self._regions) > CACHE:
                self._regions.popitem(last=False)
            return data

    def _mapped(self, key: tuple[int, int], group: int, offset: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """The region's arrays mapped from the shared cache, written there first when missing."""
        names = ("layers", "height", "nswe")
        paths = [self.cache_dir / f"{key[0]}_{key[1]}_{n}.npy" for n in names]
        if not all(p.exists() for p in paths):  # another agent may be writing it too: each writes its own and renames
            _prep("region", str(self.path), str(self.cache_dir), str(key[0]), str(key[1]))
        return tuple(np.load(p, mmap_mode="r") for p in paths)

    def height_near(self, x: float, y: float, z: float) -> int | None:
        """The ground height at ``(x, y)`` nearest to ``z``, ``None`` off the map."""
        here = self.layer(*self.cell(x, y), z)
        return here[0] if here is not None else None

    def grounded(self, spot: Point) -> Point:
        """
        The ground under a creature. The server leaves a monster at the height of its spawn, tens of units above the
        ground at times, and counts its lines to it from the ground: so must whoever asks for a line to it.
        """
        ground = self.height_near(spot.x, spot.y, spot.z)
        return spot if ground is None or abs(ground - spot.z) > FLOATS else Point(spot.x, spot.y, ground)

    @staticmethod
    def cell(x: float, y: float) -> tuple[int, int]:
        return int(x) // CELL, int(y) // CELL

    @staticmethod
    def centre(cx: int, cy: int) -> tuple[int, int]:
        return cx * CELL + CELL // 2, cy * CELL + CELL // 2

    @staticmethod
    def _region_of(cx: int, cy: int) -> tuple[int, int]:
        return (cx >> 11) + TILE_ZERO_X, (cy >> 11) + TILE_ZERO_Y

    def covers(self, x: float, y: float) -> bool:
        return self._region_of(*self.cell(x, y)) in self.index

    def layer(self, cx: int, cy: int, z: float) -> tuple[int, int] | None:
        """(height, nswe) of the layer of cell ``(cx, cy)`` nearest to ``z``; ``None`` outside the map or no layer."""
        region = self.region(*self._region_of(cx, cy))
        if region is None:
            return None
        layers, height, nswe = region
        lx, ly = cx & 2047, cy & 2047
        n = int(layers[lx, ly])
        if n == 0:
            return None
        h = height[lx, ly, :n].astype(np.int32)
        i = int(np.argmin(np.abs(h - int(z)))) if n > 1 else 0
        return int(h[i]), int(nswe[lx, ly, i])

    def wet(self, cx: int, cy: int, height: int) -> bool:
        """Whether a character on the layer at ``height`` of cell ``(cx, cy)`` is in a water zone (swims)."""
        key = (cx, cy, height >> 3)
        wet = self._wet.get(key)
        if wet is None:
            x, y = self.centre(cx, cy)
            wet = any(zone.contains(x, y, height) for zone in self.water)
            self._wet[key] = wet
        return wet

    def wet_cells(self, cx: np.ndarray, cy: np.ndarray, height: np.ndarray) -> np.ndarray:
        """:meth:`wet` for many cells at once."""
        x, y = cx * CELL + CELL // 2, cy * CELL + CELL // 2
        wet = np.zeros(x.shape, bool)
        if not x.size:
            return wet
        box = x.min(), x.max(), y.min(), y.max()
        for zone in self.water:
            x0, x1, y0, y1 = zone.box
            if x0 <= box[1] and x1 >= box[0] and y0 <= box[3] and y1 >= box[2]:
                wet |= zone.contains_many(x, y) & (height >= zone.min_z) & (height <= zone.max_z)
        return wet

    def off_water(self, x: float, y: float, z: float, far: int) -> int:
        """How far a place is from the water zones: 0 in one, ``far`` when none is that near, else something between."""
        near = [q for q in self.water if z <= q.max_z + far and q.box[0] - far < x < q.box[1] + far
                and q.box[2] - far < y < q.box[3] + far]
        return 0 if any(q.contains(x, y, z) for q in near) else far // 2 if near else far

    # ------------------------------------------------------------------
    # Paths
    # ------------------------------------------------------------------

    def _compiled(self, x0: int, y0: int, x1: int, y1: int):
        """The regions and water zones that touch the cells of a box, as the compiled search takes them."""
        key = (x0 >> 11, y0 >> 11, x1 >> 11, y1 >> 11)
        with self._lock:
            if key in self._views:
                self._views.move_to_end(key)
                return self._views[key]
            layers, heights, nswes, grid, gx0, gy0, zones, nodes = self.box_arrays(x0, y0, x1, y1)
            view = (pathfinder.regions(layers, heights, nswes, grid, gx0, gy0), pathfinder.water(zones, nodes))
            self._views[key] = view
            while len(self._views) > CACHE:
                self._views.popitem(last=False)
            return view

    def box_arrays(self, x0: int, y0: int, x1: int, y1: int) -> tuple:
        """
        The arrays of the regions and water zones that touch the cells of a box: lists of the regions' layers, heights
        and nswe, the grid of their entries from region ``gx0, gy0`` on, the water zones and their nodes.
        """
        gx0, gy0, gx1, gy1 = x0 >> 11, y0 >> 11, x1 >> 11, y1 >> 11
        grid = np.full((gx1 - gx0 + 1, gy1 - gy0 + 1), -1, np.int64)
        lists = ([], [], [])
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                region = self.region(gx + TILE_ZERO_X, gy + TILE_ZERO_Y)
                if region is not None:
                    grid[gx - gx0, gy - gy0] = len(lists[0])
                    for items, array in zip(lists, region):
                        items.append(np.asarray(array))
        bx0, by0, bx1, by1 = (gx0 << 11) * CELL, (gy0 << 11) * CELL, ((gx1 + 1) << 11) * CELL, ((gy1 + 1) << 11) * CELL
        zones, nodes = [], []
        for z in self.water:
            if z.box[0] <= bx1 and z.box[1] >= bx0 and z.box[2] <= by1 and z.box[3] >= by0:
                kind = {"Cylinder": 1, "NPoly": 2}.get(z.shape, 0)
                zones.append((kind, *z.box, z.min_z, z.max_z, z.radius, len(nodes), len(nodes) + len(z.nodes)))
                nodes.extend(z.nodes)
        return (*lists, grid, gx0, gy0, np.array(zones, np.int64).reshape(-1, 10), np.array(nodes, np.int64).reshape(-1, 2))

    def find_path(self, start: Point, goal: Point, danger: list[tuple] = (),
                  trip: Trip | None = None) -> list[Point] | None:
        """
        Turn points from ``start`` to ``goal`` (to the reachable cell nearest to the goal within ``GOAL_CELLS`` when
        the goal's own cell is out of reach), or ``None`` when there is no way. ``danger``: (x, y, z, range) of the
        monsters to keep away from where there is another way. ``trip``: the journey of a player, who walks to its taste;
        without one, or where the ground is not known (:attr:`ground`), it is the shortest way.
        """
        if not (self.covers(start.x, start.y) and self.covers(goal.x, goal.y)):
            return None
        s, g = self.cell(start.x, start.y), self.cell(goal.x, goal.y)
        tried = (s[0] // NO_WAY_CELLS, s[1] // NO_WAY_CELLS, g)  # from elsewhere there may be a way
        # a goal near a failed one fails as well (a follower's goals walk along a fence): squares at both ends
        quick = (s[0] // QUICK_NO_WAY_CELLS, s[1] // QUICK_NO_WAY_CELLS,
                 g[0] // QUICK_NO_WAY_CELLS, g[1] // QUICK_NO_WAY_CELLS)
        now = time.time()
        if max(abs(s[0] - g[0]), abs(s[1] - g[1])) > MAX_SIDE or now < self._no_way.get(tried, 0.0) \
                or now < self._no_way.get(quick, 0.0):
            return None
        started = time.time()
        shut: set[int] = set()
        route = self._back_to_way(start, g, danger) or self._to_taste(start, goal, s, g, danger, trip, shut) \
            or self._search(start, goal, s, g, danger, shut=shut)
        spent = time.time() - started
        if route is not None and spent > LONG_SEARCH_S:
            self._long_way = (g, route, bool(danger))
        with self._lock:
            st = self._stats.setdefault(threading.current_thread().name, [0, 0.0, 0, 0.0])
            st[0] += 1
            st[1] += spent
            if route is None:
                st[2] += 1
                st[3] += spent
                # the whole surroundings searched: do not do it again for every try; a quick failure for a while
                if spent > 1.0:
                    self._no_way[tried] = time.time() + NO_WAY_S
                self._no_way[quick] = time.time() + QUICK_NO_WAY_S
                if len(self._no_way) > 4096:
                    self._no_way = {k: t for k, t in self._no_way.items() if t > time.time()}
        if route is None:
            log.info("Geodata: no way from %s to %s", start, goal)
        return route

    def _to_taste(self, start: Point, goal: Point, s: tuple[int, int], g: tuple[int, int], danger: list[tuple],
                  trip: Trip | None, shut: set[int]) -> list[Point] | None:
        """
        The way this player likes, ``None``: it has no taste, or none was found (there may still be a shortest).
        ``shut``: as in :meth:`_search`.
        """
        if trip is None or self.ground is None:
            return None
        longest, shortest = DETOUR * start.distance(goal.x, goal.y), None
        for share in (trip.share, trip.share * LESS_TASTE):
            route = self._search(start, goal, s, g, danger, trip.weaker(share), shut)
            if route is None:
                return None
            if way_length(start, route) <= longest:
                return route
            if shut:
                # far round: the plain search has no rough one to lead it and may take seconds there, so no comparison
                return self._search(start, goal, s, g, danger, trip.weaker(trip.share * LESS_TASTE), shut) or route
            if shortest is None:
                shortest = self._search(start, goal, s, g, danger)
                longest = max(longest, DETOUR * way_length(start, shortest or route))
                if way_length(start, route) <= longest:
                    return route
        return shortest

    def _back_to_way(self, start: Point, goal: tuple[int, int], danger: list[tuple]) -> list[Point] | None:
        """The rest of the long way to the same goal, when ``start`` is beside it (a fight on the way)."""
        if self._long_way is None or self._long_way[0] != goal or danger and not self._long_way[2]:
            return None
        way = self._long_way[1]

        def off(i: int) -> float:
            """How far the start is from the part of the way between turns ``i`` and ``i + 1``."""
            a, b, p = (np.array((q.x, q.y, q.z), float) for q in (way[i], way[i + 1], start))
            along = b - a
            t = np.clip((p - a) @ along / max(along @ along, 1.0), 0.0, 1.0)
            return float(np.linalg.norm(p - a - t * along))

        near = min(range(len(way) - 1), key=off, default=None)
        if near is None or off(near) > BACK_TO_WAY:
            return None
        turn = way[near + 1]
        back = self._search(start, turn, self.cell(start.x, start.y), self.cell(turn.x, turn.y), danger)
        return None if back is None else [*back, *way[near + 2:]]

    def last_both_ways(self, start: Point, route: list[Point]) -> Point | None:
        """
        The last turn of ``route`` (from ``start``) with a way back to ``start``: past it the ground lets the character in
        but not out again, as the step down behind the counter of Giran's armour shop. ``None``: no turn has one.
        """
        home = self.cell(start.x, start.y)
        # not find_path: its memory of ways not found knows only squares of 256
        return next((p for p in reversed(route) if self._search(p, start, self.cell(p.x, p.y), home, ())), None)

    def comes_back(self, spot: Point, home: Point) -> bool:
        """
        Whether a step to ``spot`` can be taken back: a short way leads from there to ``home``. The rim of a crater lets
        the character down and not up again (2026-12-27, the crater of the Ivory Tower: 24 units back, 25,000 on foot).
        Off the map everything counts as open.
        """
        a, b = self.cell(spot.x, spot.y), self.cell(home.x, home.y)
        there, here = self.layer(*a, spot.z), self.layer(*b, home.z)
        if a == b or there is None or here is None:
            return True
        if max(abs(a[0] - b[0]), abs(a[1] - b[1])) > MAX_SIDE:
            return False
        box = (min(a[0], b[0]) - BACK_CELLS, min(a[1], b[1]) - BACK_CELLS,
               max(a[0], b[0]) + BACK_CELLS + 1, max(a[1], b[1]) + BACK_CELLS + 1)
        regs, water = self._compiled(box[0], box[1], box[2] - 1, box[3] - 1)
        # the line's end is a height: the same cell on another floor is not home
        end = pathfinder.line(regs, water, *a, there[0], *b, MAX_CLIMB, MAX_STEP, False)
        if end != pathfinder.BLOCKED and abs(end - here[0]) <= MAX_STEP:
            return True
        for bits in self.node_bits:
            # no nearest cell instead of the goal's own: below the rim that one is still in the hole
            way, status = pathfinder.search(regs, water, pathfinder.NO_DANGER, *a, there[0], *b, here[0], box, 0,
                                            MAX_CLIMB, MAX_STEP, bits)
            if status >= 0:
                break
        return status > 0 and abs(int(way[-1, 2]) - here[0]) <= MAX_STEP

    def stats(self) -> dict[str, list]:
        """Searches by thread name: [calls, seconds, failed, failed seconds] since the start."""
        with self._lock:
            return {k: list(v) for k, v in self._stats.items()}

    def _search(self, start: Point, goal: Point, s: tuple[int, int], g: tuple[int, int],
                danger: list[tuple], trip: Trip | None = None, shut: set[int] | None = None) -> list[Point] | None:
        """
        ``shut``: the :data:`MARGINS` that are known to hold no way, whatever the taste and the monsters: they are left
        out, and those found so are added.
        """
        shut = set() if shut is None else shut
        threats = pathfinder.danger(np.array([(*self.cell(x, y), z, r / CELL) for x, y, z, r in danger], np.float64))
        status = 0
        for margin in [m for m in MARGINS if m not in shut]:
            box = (min(s[0], g[0]) - margin, min(s[1], g[1]) - margin,
                   max(s[0], g[0]) + margin + 1, max(s[1], g[1]) + margin + 1)
            regs, water = self._compiled(box[0], box[1], box[2] - 1, box[3] - 1)
            taste = () if trip is None else (self._taste(box, trip),)
            for bits in self.node_bits:
                way, status = pathfinder.search(regs, water, threats, *s, int(start.z), *g, int(goal.z), box, GOAL_CELLS,
                                                MAX_CLIMB, MAX_STEP, bits, *taste)
                if status >= 0:
                    break
            if status > 0:
                picks = pathfinder.turns(regs, water, threats, way, MAX_CLIMB, MAX_STEP, LONGEST, *taste) \
                    if len(way) > 1 else [0]
                return [Point(*self.centre(int(way[i, 0]), int(way[i, 1])), int(way[i, 2])) for i in picks]
            if status == 0:
                shut.add(margin)
        if status < 0 and danger and trip is None:
            # the monsters' ground takes so many cells to go round that the table is full before the goal: not "no way"
            return self._search(start, goal, s, g, [], shut=shut)
        return None

    def _taste(self, box: tuple[int, int, int, int], trip: Trip) -> pathfinder.Taste:
        """The trip's taste for the regions of a box, in the order of :meth:`box_arrays`."""
        there = [(gx + TILE_ZERO_X, gy + TILE_ZERO_Y) for gx in range(box[0] >> 11, (box[2] - 1 >> 11) + 1)
                 for gy in range(box[1] >> 11, (box[3] - 1 >> 11) + 1)]
        there = [r for r in there if r in self.index]
        return pathfinder.taste(self.ground.maps(there), [self._overview(*r) for r in there], *trip.weights(), trip.seed)

    def _overview(self, rx: int, ry: int) -> np.ndarray | None:
        with self._lock:
            if (rx, ry) not in self._coarse:
                self._coarse[rx, ry] = self.ground.coarse(rx, ry, self.region(rx, ry), self.cache_dir)
            return self._coarse[rx, ry]

    def spread(self, start: Point, radius: int) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
        """The ways from ``start`` to every cell within ``radius`` cells (``pathfinder.spread``)."""
        x, y = self.cell(start.x, start.y)
        regs, water = self._compiled(x - radius, y - radius, x + radius, y + radius)
        return pathfinder.spread(regs, water, x, y, int(start.z), radius, MAX_CLIMB, MAX_STEP)

    def turns(self, way: np.ndarray) -> list[Point]:
        """The turn points of a way over cells (rows of cell x, cell y, height)."""
        if len(way) < 2:
            return [Point(*self.centre(int(x), int(y)), int(z)) for x, y, z in way]
        (x0, y0, _), (x1, y1, _) = way.min(axis=0), way.max(axis=0)
        regs, water = self._compiled(int(x0), int(y0), int(x1), int(y1))
        picks = pathfinder.turns(regs, water, pathfinder.NO_DANGER, way, MAX_CLIMB, MAX_STEP, LONGEST)
        return [Point(*self.centre(int(way[i, 0]), int(way[i, 1])), int(way[i, 2])) for i in picks]

    def straight(self, start: Point, goal: Point, strict: bool = True) -> bool:
        """Whether the server lets a character walk straight from ``start`` to ``goal`` (``strict``: over open cells)."""
        a, b = self.cell(start.x, start.y), self.cell(goal.x, goal.y)
        if max(abs(a[0] - b[0]), abs(a[1] - b[1])) > MAX_SIDE:
            return False
        regs, water = self._compiled(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
        end = pathfinder.line(regs, water, *a, int(start.z), *b, MAX_CLIMB, MAX_STEP, strict)
        return end != pathfinder.BLOCKED and abs(end - goal.z) <= MAX_STEP

    def last_free(self, start: Point, goal: Point, reach: float = 0.0, speed: float = RUN) -> tuple[Point, bool]:
        """
        Where an attack order from ``start`` at a target at ``goal``, struck from ``reach``, ends, and whether the
        character strikes from there. The server walks an attacker straight, without a way around, over cells open on
        all sides only: a wall beside the way stops it as one across does (``_astar.c``).
        """
        far = start.distance(goal.x, goal.y)
        if far <= reach:
            return start, True
        a, b = self.cell(start.x, start.y), self.cell(goal.x, goal.y)
        if max(abs(a[0] - b[0]), abs(a[1] - b[1])) > MAX_SIDE:
            return start, False
        regs, water = self._compiled(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
        share = (far - reach) / far
        end = pathfinder.last_free(regs, water, start.x, start.y, int(start.z), start.x + (goal.x - start.x) * share,
                                   start.y + (goal.y - start.y) * share, max(speed / 10, 1.0), MAX_CLIMB, MAX_STEP)
        return (start, False) if end is None else (Point(*end[:3]), end[3])


def way_length(start: Point, route: list[Point]) -> float:
    return sum(a.distance(b.x, b.y) for a, b in zip([start, *route], route))


class _Zone:
    """A water zone: a box, a polygon or a cylinder between ``min_z`` and ``max_z`` (the surface)."""

    def __init__(self, shape: str, nodes: list, min_z: int, max_z: int, radius: int | None):
        self.shape, self.min_z, self.max_z, self.radius = shape, min_z, max_z, radius or 0
        self.nodes = [(int(x), int(y)) for x, y in nodes]
        xs, ys = [n[0] for n in self.nodes], [n[1] for n in self.nodes]
        r = self.radius if shape == "Cylinder" else 0
        self.box = (min(xs) - r, max(xs) + r, min(ys) - r, max(ys) + r)

    def contains(self, x: float, y: float, z: float) -> bool:
        if not self.min_z <= z <= self.max_z:
            return False
        return bool(self.contains_many(np.array([x]), np.array([y]))[0])

    def contains_many(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """Whether the points (any shape of arrays) lie inside the zone's outline (its height is not checked)."""
        x0, x1, y0, y1 = self.box
        inside = (x >= x0) & (x <= x1) & (y >= y0) & (y <= y1)
        if self.shape == "Cylinder":
            cx, cy = self.nodes[0]
            return inside & (np.hypot(x - cx, y - cy) <= self.radius)
        if self.shape == "NPoly":
            poly = np.zeros(x.shape, bool)
            for (ax, ay), (bx, by) in zip(self.nodes, self.nodes[1:] + self.nodes[:1]):
                if ay == by:
                    continue
                crosses = (ay > y) != (by > y)
                poly ^= crosses & (x < ax + (y - ay) * (bx - ax) / (by - ay))
            return inside & poly
        return inside  # Cuboid: the box


def _prep(*args: str) -> None:
    """Have ``geoprep.py`` turn the Parquet tables into the cache's files (pyarrow in that process, not here)."""
    started = time.monotonic()
    subprocess.run([sys.executable, str(Path(__file__).with_name("geoprep.py")), *args], check=True,
                   stdout=subprocess.DEVNULL)
    log.info("Geodata %s %s prepared in %.1f s", args[0], " ".join(args[3:]) if args[0] == "region" else "",
             time.monotonic() - started)


def _water_zones(path: Path | str) -> list[_Zone]:
    """The water zones of a zones table (the map tools; the agent reads them from the cache)."""
    import pyarrow.parquet as pq  # noqa: PLC0415

    table = pq.read_table(path, columns=["type", "shape", "nodes", "min_z", "max_z", "radius"]).to_pylist()
    return [_Zone(r["shape"], r["nodes"], r["min_z"], r["max_z"], r["radius"]) for r in table
            if r["type"] == "WaterZone" and r["nodes"] and r["min_z"] is not None and r["max_z"] is not None]

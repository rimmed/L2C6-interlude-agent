"""
The rooms of a catacomb or necropolis, found in the geodata.

A room is a space with monsters between walls, with any number of ways in (:mod:`prep` tells how it is found); what lies
between the rooms, and a space without a spawn area, is passage: nobody owns it.

One map for a process, kept in the geodata's cache directory for the others (labels of one byte a cell).
"""

from __future__ import annotations

import logging
import math
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..geomap import CELL, GeoMap
from ..knowledge import Point
from ..pathfinder import STEPS
from .table import Dungeon, Mob, Spawn, dungeon_at, mob

log = logging.getLogger(__name__)

#: the label of the cells between the rooms, of the rest (walls)
PASSAGE, WALL = 255, 0
#: ... and of those a living monster looks at (only in a window)
LIVE = 254
#: a file of the cache with another number is written anew
VERSION = 1
#: a character looks this far on foot for another room or a place to rest (cells): first near, then far
NEAR, FAR = 190, 440
#: the server lets no monster see farther, whatever its own number says (NPC.ini, MaxAggroRange)
SEES = 450.0
#: a flight in a corridor the character has not walked yet counts as so much longer; from so near a walked place is known
UNKNOWN, KNOWN = 800.0, 200.0
#: a monster strolls this far from where it was born
DRIFT = 300
#: a place to rest is this much farther from the aggressive monsters than they see, this far from where others stand
SPARE, QUIET = 100, 250
#: the places looked at lie this far apart (cells), so many of them are told
STEP, SPOTS = 5, 4


@dataclass(frozen=True)
class Room:
    """A space with monsters."""

    id: int
    middle: Point
    #: floor (square units)
    area: float
    spawns: tuple[Spawn, ...]

    @property
    def mobs(self) -> list[tuple[Mob, int]]:
        """The monsters born in it: (kind, how many)."""
        return [(m, n) for s in self.spawns for i, n in s.npcs if (m := mob(i)) is not None]

    @property
    def count(self) -> int:
        return sum(s.count for s in self.spawns)

    @property
    def level(self) -> float:
        return sum(m.level * n for m, n in self.mobs) / max(self.count, 1)

    @property
    def respawn_s(self) -> tuple[int, int]:
        """A monster killed is back after so many seconds: at least, at most."""
        delay, spread = self.spawns[0].respawn
        return delay - spread, delay + spread


@dataclass(frozen=True)
class SafeSpot:
    """A place to rest: where, how far on foot, ``passage`` or ``corner`` (of the room itself)."""

    point: Point
    way: float
    kind: str


def spaces_of(s: Spawn, origin: tuple[int, int], labels: np.ndarray) -> np.ndarray:
    """The labels of the spaces that hold a good part of a spawn area."""
    cells = [GeoMap.cell(*p) for p in s.poly]
    x0, y0 = min(c[0] for c in cells) - origin[0], min(c[1] for c in cells) - origin[1]
    x1, y1 = max(c[0] for c in cells) - origin[0], max(c[1] for c in cells) - origin[1]
    part = labels[max(x0, 0):x1 + 1, max(y0, 0):y1 + 1]
    count = np.bincount(part[(part != WALL) & (part != PASSAGE)], minlength=1)
    return np.nonzero(count > 0.3 * max(count.sum(), 1))[0]


class RoomMap:
    """The rooms of one dungeon."""

    _shared: dict[tuple, "RoomMap"] = {}  # noqa: RUF012 (one for the process)
    _lock = threading.Lock()

    def __init__(self, geomap: GeoMap, dungeon: Dungeon):
        self.geomap = geomap
        self.dungeon = dungeon
        self.origin, self.labels = self._load()
        self.rooms = self._rooms()
        self._around: dict[int, list[tuple[Room, float]]] = {}
        self._stands: dict[int, np.ndarray] = {}
        #: cell -> the rooms whose aggressive monsters may see who passes there
        self._seen: dict[tuple[int, int], frozenset[int]] = {}

    @classmethod
    def at(cls, geomap: GeoMap | None, x: float, y: float, z: float) -> "RoomMap | None":
        """The map of the dungeon a place lies in, ``None`` outside of them; made once for the process."""
        dungeon = dungeon_at(x, y, z) if geomap is not None else None
        if dungeon is None or not geomap.covers(x, y):
            return None
        key = (id(geomap), dungeon.name)
        with cls._lock:
            if key not in cls._shared:
                if not dungeon.spawns:  # the knowledge service is down
                    return None
                cls._shared[key] = cls(geomap, dungeon)
            return cls._shared[key]

    # ------------------------------------------------------------------
    # The rooms of the geodata
    # ------------------------------------------------------------------

    def _load(self) -> tuple[tuple[int, int], np.ndarray]:
        """(first cell, labels) from the cache; a process apart writes them there first (:mod:`prep`: it needs scipy)."""
        path = self.geomap.cache_dir / f"rooms{VERSION}_{self.dungeon.name}.npz"
        if not path.exists():
            started = time.monotonic()
            subprocess.run([sys.executable, "-m", "l2_agent.rooms.prep", self.dungeon.name, str(path), str(self.geomap.path)],
                           check=True, cwd=Path(__file__).resolve().parents[2], stdout=subprocess.DEVNULL)
            log.info("Rooms of %s found in %.1f s", self.dungeon.name, time.monotonic() - started)
        with np.load(path) as kept:
            return tuple(map(int, kept["origin"])), kept["labels"]

    def _rooms(self) -> dict[int, Room]:
        spawns: dict[int, list[Spawn]] = {}
        for s in self.dungeon.spawns:
            for n in spaces_of(s, self.origin, self.labels):
                spawns.setdefault(int(n), []).append(s)
        out = {}
        for n, born in sorted(spawns.items()):
            xs, ys = np.nonzero(self.labels == n)
            i = int(np.argmin((xs - xs.mean()) ** 2 + (ys - ys.mean()) ** 2))
            out[n] = Room(n, self._point(int(xs[i]), int(ys[i]), born[0].z), len(xs) * CELL * CELL, tuple(born))
        return out

    def _point(self, x: int, y: int, z: int) -> Point:
        wx, wy = GeoMap.centre(x + self.origin[0], y + self.origin[1])
        height = self.geomap.height_near(wx, wy, z)
        return Point(wx, wy, height if height is not None else z)

    # ------------------------------------------------------------------
    # What is asked of it
    # ------------------------------------------------------------------

    def label(self, x: float, y: float) -> int:
        cx, cy = GeoMap.cell(x, y)
        cx, cy = cx - self.origin[0], cy - self.origin[1]
        w, h = self.labels.shape
        return int(self.labels[cx, cy]) if 0 <= cx < w and 0 <= cy < h else WALL

    def room_of(self, x: float, y: float) -> Room | None:
        """The room a place lies in (a monster may stand on a cell beside the wall), ``None``: a passage."""
        for dx, dy in ((0, 0), (48, 0), (-48, 0), (0, 48), (0, -48)):
            label = self.label(x + dx, y + dy)
            if label != WALL:
                return self.rooms.get(label)
        return None

    def ways(self, start: Point, reach: int = NEAR) -> dict[int, float]:
        """Room -> how far it is on foot from a place (0 inside), of the rooms within ``reach`` cells."""
        spread = self.geomap.spread(start, reach)
        if spread is None:
            return {}
        length, labels = spread[0], self._window(start, reach)
        found = (length >= 0) & (labels != WALL) & (labels != PASSAGE)
        n, far = labels[found], length[found]
        out = {}
        order = np.argsort(far, kind="stable")
        for i in np.unique(n[order], return_index=True)[1]:
            out[int(n[order][i])] = float(far[order][i]) * CELL
        return {k: v for k, v in out.items() if k in self.rooms}

    def routes(self, start: Point, reach: int = NEAR) -> dict[int, tuple[float, frozenset[int]]]:
        """Room -> (the way to it, the other rooms it leads through), of the rooms within ``reach`` cells."""
        spread = self.geomap.spread(start, reach)
        if spread is None:
            return {}
        length, _, came = spread
        labels = self._window(start, reach)
        out = {}
        for n in self.rooms:
            xs, ys = np.nonzero((labels == n) & (length >= 0))
            if not len(xs):
                continue
            i = int(np.argmin(length[xs, ys]))
            x, y = int(xs[i]), int(ys[i])
            far, through = float(length[x, y]) * CELL, set()
            while came[x, y]:
                dx, dy = STEPS[came[x, y]]
                x, y = x - dx, y - dy
                through.add(int(labels[x, y]))
            out[n] = (far, frozenset(through - {WALL, PASSAGE, n}))
        return out

    def neighbours(self, room: Room) -> list[tuple[Room, float]]:
        """The rooms around one and the way to each from its middle, the nearest first."""
        if room.id not in self._around:
            ways = self.ways(room.middle)
            self._around[room.id] = sorted(((self.rooms[n], w) for n, w in ways.items() if n != room.id), key=lambda r: r[1])
        return self._around[room.id]

    def _window(self, start: Point, reach: int) -> np.ndarray:
        """The labels of the cells a spread of ``reach`` around a place covers."""
        cx, cy = GeoMap.cell(start.x, start.y)
        x0, y0 = cx - reach - self.origin[0], cy - reach - self.origin[1]
        out = np.zeros((2 * reach + 1, 2 * reach + 1), np.uint8)
        w, h = self.labels.shape
        a, b, c, d = max(x0, 0), min(x0 + out.shape[0], w), max(y0, 0), min(y0 + out.shape[1], h)
        if a < b and c < d:
            out[a - x0:b - x0, c - y0:d - y0] = self.labels[a:b, c:d]
        return out

    def _stand(self, room: Room) -> np.ndarray:
        """Places the monsters of a room may stand at: (x, y, sight) rows, sight 0 for those that attack nobody."""
        if room.id not in self._stands:
            xs, ys = np.nonzero(self.labels == room.id)
            coarse = (xs % 12 == 0) & (ys % 12 == 0)
            wx, wy = (xs[coarse] + self.origin[0]) * CELL + 8, (ys[coarse] + self.origin[1]) * CELL + 8
            rows = []
            for s in room.spawns:
                px, py = [p[0] for p in s.poly], [p[1] for p in s.poly]
                near = (wx >= min(px) - DRIFT) & (wx <= max(px) + DRIFT) & (wy >= min(py) - DRIFT) & (wy <= max(py) + DRIFT)
                sight = max((m.aggro for i, _ in s.npcs if (m := mob(i)) is not None), default=0)
                rows += [(x, y, sight) for x, y in zip(wx[near], wy[near])]
            self._stands[room.id] = np.array(rows or [(room.middle.x, room.middle.y, 0)], np.int32)
        return self._stands[room.id]

    def safe(self, spot: Point, empty: set[int] = frozenset()) -> bool:
        """
        Whether no monster notices a character there: the aggressive ones of the rooms around do not see it, and nobody
        is born beside it. ``empty``: rooms whose monsters are dead at the moment.
        """
        for room in self.rooms.values():
            if room.id in empty:
                continue
            stand = self._stand(room)
            far = np.hypot(stand[:, 0] - spot.x, stand[:, 1] - spot.y)
            if (far < QUIET).any():
                return False
            for x, y, _ in stand[far < stand[:, 2] + SPARE]:
                if self.geomap.straight(spot, Point(int(x), int(y), spot.z), strict=False):
                    return False
        return True

    def safe_spots(self, start: Point, empty: set[int] = frozenset(), avoid: list[Point] = (),
                   wild: list[tuple[float, float, float]] = ()) -> list[SafeSpot]:
        """
        The places to rest nearest on foot: in the passages (mostly the one before the room), else a far corner of the
        room itself. The way there leads through the room of ``start`` and passages only. ``avoid``: places where
        strangers are. ``wild``: living monsters (x, y, sight) no way may come near to.
        """
        out: list[SafeSpot] = []
        own = self.room_of(start.x, start.y)
        open_ = {PASSAGE, *([own.id] if own else []), *empty}
        for reach in (NEAR, FAR):
            spread = self.geomap.spread(start, reach)
            if spread is None:
                return out
            length, height, came = spread
            labels = self._window(start, reach)
            for mx, my, sight in wild:
                self._close(labels, start, reach, mx, my, sight)
            grid = np.zeros(length.shape, bool)
            grid[::STEP, ::STEP] = True
            xs, ys = np.nonzero(grid & (length >= 0) & np.isin(labels, list(open_)))
            for i in np.argsort(length[xs, ys], kind="stable"):
                x, y = int(xs[i]), int(ys[i])
                wx, wy = GeoMap.centre(x + GeoMap.cell(start.x, 0)[0] - reach, y + GeoMap.cell(0, start.y)[1] - reach)
                spot = Point(wx, wy, int(height[x, y]))
                if any(s.point.distance(wx, wy) < 300 for s in out) or any(p.distance(wx, wy) < 400 for p in avoid) \
                        or not self._through(x, y, came, labels, open_) or not self.safe(spot, empty):
                    continue
                kind = "passage" if labels[x, y] == PASSAGE else "corner"
                out.append(SafeSpot(spot, float(length[x, y]) * CELL, kind))
                if len(out) >= SPOTS:
                    return out
            if out:
                return out
        return out or (self._corner(own, start, empty, avoid) if own is not None and not wild else [])

    @staticmethod
    def _close(labels: np.ndarray, start: Point, reach: int, x: float, y: float, sight: float) -> None:
        """Mark what a monster sees in a window as closed; who stands within that already may only go away from it."""
        (cx, cy), (mx, my) = GeoMap.cell(start.x, start.y), GeoMap.cell(x, y)
        r = min(sight, math.hypot(x - start.x, y - start.y) - 2 * CELL) / CELL
        if r <= 0:
            return
        mx, my = mx - cx + reach, my - cy + reach
        a, b = max(int(mx - r), 0), min(int(mx + r) + 1, labels.shape[0])
        c, d = max(int(my - r), 0), min(int(my + r) + 1, labels.shape[1])
        if a < b and c < d:
            gx, gy = np.ogrid[a:b, c:d]
            part = labels[a:b, c:d]
            part[((gx - mx) ** 2 + (gy - my) ** 2 <= r * r) & (part != WALL)] = LIVE

    def looked_at(self, cx: int, cy: int, z: int) -> frozenset[int]:
        """The rooms whose aggressive monsters may see who passes a cell (they stand where they are born or near it)."""
        if (cx, cy) not in self._seen:
            here, rooms = Point(*GeoMap.centre(cx, cy), z), set()
            for room in self.rooms.values():
                stand = self._stand(room)
                far = np.hypot(stand[:, 0] - here.x, stand[:, 1] - here.y)
                if any(self.geomap.straight(here, Point(int(x), int(y), z), strict=False)
                       for x, y, _ in stand[far < np.minimum(stand[:, 2], SEES)]):
                    rooms.add(room.id)
            self._seen[cx, cy] = frozenset(rooms)
        return self._seen[cx, cy]

    def flight(self, start: Point, most: float, least: float = 0.0, ours: frozenset[int] = frozenset(),
               walked: list[tuple[float, float]] = (), wild: list[tuple[float, float, float]] = ()) -> SafeSpot | None:
        """
        Where to run with monsters behind: the nearest place from ``least`` to ``most`` on foot that no monster looks at,
        rather in a corridor that was ``walked`` already. The way there leads through the passages only and out of the
        sight of the other rooms: each would send its own after the runner. ``ours``: the rooms whose monsters are after
        us anyway; ``wild``: living monsters outside of these (x, y, sight). ``None``: no such way.
        """
        spread = self.geomap.spread(start, FAR)
        if spread is None:
            return None
        length, height, came = spread
        own, labels = self.room_of(start.x, start.y), self._window(start, FAR)
        open_ = {PASSAGE, *([own.id] if own else [])}
        ours = frozenset(ours) | open_
        grid = np.zeros(length.shape, bool)
        grid[::STEP, ::STEP] = True
        xs, ys = np.nonzero(grid & (length >= 0) & (length * CELL >= least) & (length * CELL <= most) & (labels == PASSAGE))
        cx, cy = GeoMap.cell(start.x, start.y)
        cost = length[xs, ys] * float(CELL)
        if len(walked):
            wx, wy = (xs + cx - FAR) * CELL + CELL // 2, (ys + cy - FAR) * CELL + CELL // 2
            cost = cost + UNKNOWN * (np.min([np.hypot(wx - x, wy - y) for x, y in walked], axis=0) > KNOWN)

        def clean(x: int, y: int) -> bool:
            """Whether nobody but ours sees the way to a cell; looked at where it crosses every eighth line."""
            while came[x, y]:
                if (x % 8 == 0 or y % 8 == 0) and length[x, y] * CELL > 200:
                    if self.looked_at(x + cx - FAR, y + cy - FAR, int(height[x, y])) - ours:
                        return False
                    at = Point(*GeoMap.centre(x + cx - FAR, y + cy - FAR), int(height[x, y]))
                    if any(at.distance(mx, my) < sight and self.geomap.straight(at, Point(int(mx), int(my), at.z), strict=False)
                           for mx, my, sight in wild):
                        return False
                dx, dy = STEPS[came[x, y]]
                x, y = x - dx, y - dy
            return True

        for i in np.argsort(cost, kind="stable"):
            x, y = int(xs[i]), int(ys[i])
            if not self._through(x, y, came, labels, open_) or not clean(x, y):
                continue
            spot = Point(*GeoMap.centre(x + cx - FAR, y + cy - FAR), int(height[x, y]))
            if self.safe(spot):
                return SafeSpot(spot, float(length[x, y]) * CELL, "passage")
        return None

    def _corner(self, room: Room, start: Point, empty: set[int], avoid: list[Point]) -> list[SafeSpot]:
        """
        A room at the end of others has no passage of its own: the place in it farthest from where its monsters are
        born that no other room looks into. It serves only while the room is clear.
        """
        length, height, _ = self.geomap.spread(start, NEAR)
        xs, ys = np.nonzero((self._window(start, NEAR) == room.id) & (length >= 0))
        keep = (xs % STEP == 0) & (ys % STEP == 0)
        xs, ys = xs[keep], ys[keep]
        cx, cy = GeoMap.cell(start.x, start.y)
        wx, wy = (xs + cx - NEAR) * CELL + CELL // 2, (ys + cy - NEAR) * CELL + CELL // 2
        far = np.full(len(xs), np.inf)
        for s in room.spawns:
            px, py = [p[0] for p in s.poly], [p[1] for p in s.poly]
            far = np.minimum(far, np.hypot(np.maximum(0, np.maximum(min(px) - wx, wx - max(px))),
                                           np.maximum(0, np.maximum(min(py) - wy, wy - max(py)))))
        for i in np.argsort(-far, kind="stable"):
            spot = Point(int(wx[i]), int(wy[i]), int(height[xs[i], ys[i]]))
            if not any(p.distance(spot.x, spot.y) < 400 for p in avoid) and self.safe(spot, {*empty, room.id}):
                return [SafeSpot(spot, float(length[xs[i], ys[i]]) * CELL, "corner")]
        return []

    @staticmethod
    def _through(x: int, y: int, came: np.ndarray, labels: np.ndarray, open_: set[int]) -> bool:
        """Whether the way to a cell keeps to the given labels."""
        while came[x, y]:
            if labels[x, y] != WALL and int(labels[x, y]) not in open_:
                return False
            dx, dy = STEPS[came[x, y]]
            x, y = x - dx, y - dy
        return True

"""
The floor under a party's game: the cells of the geodata one can walk on, with the rooms of a catacomb or a necropolis.

An area is a dungeon (its rooms and passages from ``l2_agent.rooms.map``) or a stretch of open ground around the tracks:
all one can walk to from where the characters were. A game that goes on elsewhere after a teleport has several.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from l2_agent.geomap import CELL, GeoMap
from l2_agent.knowledge import Point
from l2_agent.rooms.map import PASSAGE, WALL, RoomMap
from l2_agent.rooms.table import dungeon_at

#: open ground: places this near (units) belong together, the ways are looked for from one place of every square of
#: ``SEED`` units, so far (cells): more than the picture shows
BLOCK, SEED, REACH = 2048, 512, 140
#: the storeys of open ground (a tower) are kept apart by this height
STOREY = 1024


@dataclass
class Area:
    """Labels of cells, ``[x, y]`` from the cell ``origin``: ``WALL``, ``PASSAGE`` or the number of a room."""

    name: str  # of the dungeon, "" on open ground
    origin: tuple[int, int]
    labels: np.ndarray
    #: the blocks of open ground it was made from
    blocks: frozenset[tuple[int, int, int]] = frozenset()

    def cell(self, x: float, y: float) -> tuple[float, float]:
        """A place in cells from the corner of the area."""
        return x / CELL - self.origin[0], y / CELL - self.origin[1]

    def rooms(self) -> dict[int, tuple[float, float]]:
        """Room -> its middle (in cells)."""
        out = {}
        for n in np.unique(self.labels):
            if n in (WALL, PASSAGE):
                continue
            xs, ys = np.nonzero(self.labels == n)
            i = int(np.argmin((xs - xs.mean()) ** 2 + (ys - ys.mean()) ** 2))
            out[int(n)] = (float(xs[i]) + 0.5, float(ys[i]) + 0.5)
        return out


def _block(x: float, y: float, z: float) -> tuple[int, int, int]:
    return int(x // BLOCK), int(y // BLOCK), int(z // STOREY)


def _together(blocks: Iterable[tuple[int, int, int]]) -> list[frozenset[tuple[int, int, int]]]:
    """The blocks in groups of neighbours."""
    left, out = set(blocks), []
    while left:
        edge = [left.pop()]
        group = set(edge)
        while edge:
            x, y, z = edge.pop()
            near = {b for b in left if max(abs(b[0] - x), abs(b[1] - y), abs(b[2] - z)) <= 1}
            left -= near
            group |= near
            edge += near
        out.append(frozenset(group))
    return out


class Floor:
    """The areas of a game."""

    def __init__(self, areas: list[Area]):
        self.areas = areas
        self._dungeons = {a.name: a for a in areas if a.name}
        self._blocks = {b: a for a in areas for b in a.blocks}

    @classmethod
    def under(cls, geomap: GeoMap, places: Iterable[tuple[float, float, float]]) -> Floor:
        """The floor of the geodata under these places."""
        dungeons, seeds = {}, {}
        for x, y, z in places:
            d = dungeon_at(x, y, z)
            if d is not None:
                dungeons.setdefault(d.name, (x, y, z))
            else:
                seeds.setdefault((int(x // SEED), int(y // SEED), int(z // SEED)), (x, y, z))
        areas = []
        for name, place in dungeons.items():
            rooms = RoomMap.at(geomap, *place)
            if rooms is not None:
                areas.append(Area(name, tuple(rooms.origin), np.asarray(rooms.labels)))
        for group in _together({_block(*p) for p in seeds.values()}):
            area = cls._open(geomap, [p for p in seeds.values() if _block(*p) in group], group)
            if area is not None:
                areas.append(area)
        return cls(areas)

    @staticmethod
    def _open(geomap: GeoMap, seeds: list[tuple[float, float, float]], blocks: frozenset) -> Area | None:
        cells = [GeoMap.cell(x, y) for x, y, _ in seeds]
        x0, y0 = (min(c[i] for c in cells) - REACH for i in (0, 1))
        x1, y1 = (max(c[i] for c in cells) + REACH + 1 for i in (0, 1))
        labels = np.zeros((x1 - x0, y1 - y0), np.uint8)
        for (x, y, z), (cx, cy) in zip(seeds, cells, strict=True):
            height = geomap.height_near(x, y, z)
            spread = geomap.spread(Point(int(x), int(y), height), REACH) if height is not None else None
            if spread is not None:
                a, b = cx - REACH - x0, cy - REACH - y0
                labels[a:a + 2 * REACH + 1, b:b + 2 * REACH + 1][spread[0] >= 0] = PASSAGE
        return Area("", (x0, y0), labels, blocks) if labels.any() else None

    def area(self, x: float, y: float, z: float) -> Area | None:
        """The area a place lies in."""
        d = dungeon_at(x, y, z)
        return self._dungeons.get(d.name) if d is not None else self._blocks.get(_block(x, y, z))

    def save(self, path: Path | str) -> None:
        """Keep it in a file (.npz), to draw where there is no geodata."""
        arrays = {}
        for i, a in enumerate(self.areas):
            arrays |= {f"name{i}": np.array(a.name), f"origin{i}": np.array(a.origin), f"labels{i}": a.labels,
                       f"blocks{i}": np.array(sorted(a.blocks), int).reshape(-1, 3)}
        with open(path, "wb") as f:
            np.savez_compressed(f, count=np.array(len(self.areas)), **arrays)

    @classmethod
    def load(cls, path: Path | str) -> Floor:
        with np.load(path) as kept:
            return cls([Area(str(kept[f"name{i}"]), tuple(map(int, kept[f"origin{i}"])), kept[f"labels{i}"],
                             frozenset(tuple(map(int, b)) for b in kept[f"blocks{i}"]))
                        for i in range(int(kept["count"]))])

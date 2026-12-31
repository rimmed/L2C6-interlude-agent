"""
The rooms of a dungeon counted from the geodata into the cache :class:`map.RoomMap` reads: run apart, so the agent never
loads scipy.

    python -m l2_agent.rooms.prep CatacombOfTheBranded OUT.npz [GEODATA.parquet]

The cells farther than ``NECK`` from a wall fall apart into cores, as the ways in are narrower than the rooms; a core
grown back to its walls is a space, and the narrow rest between the spaces is the passage. A space without a spawn area
is passage as well.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
from scipy import ndimage

from ..geomap import CELL, GeoMap
from ..knowledge import Point
from ..testing.books import open_books
from .map import PASSAGE, WALL, spaces_of
from .table import Dungeon, dungeons

#: a cell this far from every wall is the core of a space (160-280 give the same rooms)
NECK = 200
#: a core smaller than this (cells) is a corner of a passage; a leftover smaller than this goes to the one space it touches
LEAST_CORE, LEAST_REST = 40, 900


def floor(geomap: GeoMap, dungeon: Dungeon) -> tuple[tuple[int, int], np.ndarray]:
    """The cells one can walk to from the spawn areas."""
    x0, x1, y0, y1, *_ = dungeon.box
    a, b = GeoMap.cell(x0, y0), GeoMap.cell(x1, y1)
    free = np.zeros((b[0] - a[0], b[1] - a[1]), bool)
    reach = 420
    for s in dungeon.spawns:
        m = s.middle
        c = GeoMap.cell(m.x, m.y)
        z = geomap.height_near(m.x, m.y, m.z)
        length, _, _ = geomap.spread(Point(m.x, m.y, z if z is not None else m.z), reach)
        xs, ys = np.nonzero(length >= 0)
        gx, gy = xs + c[0] - reach - a[0], ys + c[1] - reach - a[1]
        ok = (gx >= 0) & (gx < free.shape[0]) & (gy >= 0) & (gy < free.shape[1])
        free[gx[ok], gy[ok]] = True
    return a, free


def clearance(free: np.ndarray) -> np.ndarray:
    """How far each cell is from the nearest wall (units)."""
    return (ndimage.distance_transform_edt(np.pad(free, 1))[1:-1, 1:-1] * CELL).astype(np.float32)


def split(free: np.ndarray, clear: np.ndarray, neck: float = NECK) -> np.ndarray:
    """The labels: ``WALL``, ``PASSAGE`` or the number of a space."""
    eight = np.ones((3, 3), bool)
    cores, n = ndimage.label(clear > neck, eight)
    size = np.bincount(cores.ravel(), minlength=n + 1)
    size[0] = 0
    good = np.nonzero(size >= LEAST_CORE)[0]
    if len(good) >= PASSAGE:
        raise ValueError(f"{len(good)} rooms do not fit into a byte")
    number = np.zeros(n + 1, np.int32)
    number[good] = np.arange(1, len(good) + 1)
    cores = number[cores]
    far, (ix, iy) = ndimage.distance_transform_edt(cores == 0, return_indices=True)
    labels = np.where(free & (far * CELL <= neck * 1.08), cores[ix, iy], 0)
    # the rest: small and beside one space only it is a part of that (an aisle behind the pillars), else a passage
    rest, m = ndimage.label(free & (labels == 0), eight)
    high = ndimage.maximum_filter(labels, 3)
    low = ndimage.minimum_filter(np.where(labels > 0, labels, np.iinfo(np.int32).max), 3)
    index = np.arange(1, m + 1)
    into = np.full(m + 1, PASSAGE, np.int32)
    if m:
        top = ndimage.maximum(high, rest, index).astype(np.int64)
        bottom = ndimage.minimum(low, rest, index).astype(np.int64)
        one = (top == bottom) & (np.bincount(rest.ravel(), minlength=m + 1)[1:] < LEAST_REST)
        into[1:][one] = top[one]
    into[0] = 0
    return np.where(labels > 0, labels, into[rest]).astype(np.uint8)


def rooms(geomap: GeoMap, dungeon: Dungeon) -> tuple[tuple[int, int], np.ndarray]:
    """(first cell, labels)"""
    origin, free = floor(geomap, dungeon)
    labels = split(free, clearance(free))
    lived = {int(n) for s in dungeon.spawns for n in spaces_of(s, origin, labels)}
    labels[~np.isin(labels, [WALL, PASSAGE, *lived])] = PASSAGE
    return origin, labels


def main(name: str, out: str, geodata: str | None = None) -> None:
    open_books()
    origin, labels = rooms(GeoMap(geodata) if geodata else GeoMap(), dungeons()[name])
    path = Path(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f"{path.stem}.{os.getpid()}.npz")  # another agent may be writing it too
    np.savez_compressed(part, origin=np.array(origin), labels=labels)
    part.replace(path)


if __name__ == "__main__":
    main(*sys.argv[1:])

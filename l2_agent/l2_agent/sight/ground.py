"""The relief under the page: square tiles of the geodata as numbers, the browser shades them."""

from __future__ import annotations

import gzip
from collections import OrderedDict

import numpy as np

from ..geomap import CELL, TILE_ZERO_X, TILE_ZERO_Y, GeoMap

#: cells along a side of a tile: 2048 units, a sixteenth of a region's side
SIDE = 128
#: tiles are cut for heights rounded to this: the floor nearest to it is drawn
STEP_Z = 256
#: no ground at all
NOTHING = -32768
#: tiles kept packed
KEPT = 400


class Ground:
    """Tiles of the geodata, made when they are asked for."""

    def __init__(self, geomap: GeoMap):
        self.geomap = geomap
        self._tiles: OrderedDict[tuple[int, int, int], bytes] = OrderedDict()

    def tile(self, tx: int, ty: int, tz: int) -> bytes | None:
        """
        Gzipped: ``SIDE * SIDE`` heights (int16, little endian, row by row from the north), then as many bytes, 1 where a
        cell is shut on some side. ``None``: off the map.
        """
        key = (tx, ty, tz)
        found = self._tiles.get(key)
        if found is None:
            made = self._cut(tx, ty, tz * STEP_Z)
            if made is None:
                return None
            heights, shut = made
            found = gzip.compress(heights.astype("<i2").tobytes() + shut.astype(np.uint8).tobytes(), 4)
            self._tiles[key] = found
            while len(self._tiles) > KEPT:
                self._tiles.popitem(last=False)
        return found

    def _cut(self, tx: int, ty: int, z: int) -> tuple[np.ndarray, np.ndarray] | None:
        """(heights, shut) of a tile, both by [y, x]."""
        cx, cy = tx * SIDE, ty * SIDE
        region = self.geomap.region((cx >> 11) + TILE_ZERO_X, (cy >> 11) + TILE_ZERO_Y)
        if region is None:
            return None
        lx, ly = cx & 2047, cy & 2047
        layers, height, nswe = (np.asarray(a[lx:lx + SIDE, ly:ly + SIDE]) for a in region)
        there = np.arange(height.shape[2]) < layers[..., None]
        off = np.where(there, np.abs(height.astype(np.int32) - z), 1 << 30)
        nearest = off.argmin(axis=2)[..., None]
        heights = np.take_along_axis(height, nearest, 2)[..., 0].astype(np.int32)
        sides = np.take_along_axis(nswe, nearest, 2)[..., 0]
        empty = layers == 0
        heights[empty] = NOTHING
        return heights.T, ((sides & 15) != 15).T & ~empty.T


assert SIDE * CELL == 2048  # the page counts on it

"""
What the ground looks like to a player: the roads painted on it and the fields where monsters live
(``data/ground.npz``, made by ``geo/roads.py`` from the client's maps and the server's spawns).

The path search takes it as one array a region (:meth:`GroundMap.maps`), kept as ``.npy`` files in the shared cache of the
geodata, which all the agents of a machine map: 2 MB a region, once.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterable
from pathlib import Path

import numpy as np

from .geomap import CACHE_DIR, TILE_ZERO_X, TILE_ZERO_Y

TABLE = Path(__file__).with_name("data") / "ground.npz"
#: pixels a side of a region: of the road map, of the monsters, of the heights
SIDE, WILD_SIDE, LEVEL_SIDE = 1024, 256, 128
REGION = 32768
#: farther above or below the painted ground than this one is in a cave or up in a tower: nothing here holds there
OFF_GROUND = 500.0


class GroundMap:
    """Roads and monsters' fields of the regions, read when a walk needs them."""

    def __init__(self, table: Path = TABLE, cache_dir: Path = CACHE_DIR):
        stat = table.stat()
        self._table = np.load(table)
        self.regions = {name.rsplit("_", 1)[0] for name in self._table.files}
        self.dir = cache_dir / f"ground_{stat.st_mtime_ns:x}_{stat.st_size:x}"
        self._maps: dict[str, np.ndarray] = {}
        self._coarse: dict[str, np.ndarray] = {}
        self._levels: dict[str, np.ndarray] = {}
        self._lock = threading.Lock()  # the windows of a process search on threads of their own

    def maps(self, regions: Iterable[tuple[int, int]]) -> list[np.ndarray | None]:
        """For each region ``(rx, ry)``: uint8 [1024, 1024, 2] of (off the road, among monsters), rows = y."""
        return [self._map(f"{rx}_{ry}") for rx, ry in regions]

    def _map(self, name: str) -> np.ndarray | None:
        if name not in self.regions:
            return None
        with self._lock:
            if name not in self._maps:
                path = self.dir / f"{name}.npy"
                if not path.exists():
                    self._write(name, path)
                self._maps[name] = np.load(path, mmap_mode="r")
            return self._maps[name]

    def coarse(self, rx: int, ry: int, geodata: tuple[np.ndarray, np.ndarray, np.ndarray], cache: Path) -> np.ndarray | None:
        """
        The region for the rough search, int16 [256, 256, 5], rows = y: off the road, among monsters, not open on all sides
        (0-255), the height, that of the painted ground. Made once of its ``geodata`` (layers, heights, nswe) and kept in ``cache``, the geodata's.
        """
        name = f"{rx}_{ry}"
        fine = self._map(name)
        if fine is None:
            return None
        with self._lock:
            if name not in self._coarse:
                path = cache / self.dir.name / f"{name}_rough.npy"
                if not path.exists():
                    _save(path, _overview(fine, self._table[f"{name}_level"], *geodata))
                self._coarse[name] = np.load(path, mmap_mode="r")
            return self._coarse[name]

    def _write(self, name: str, path: Path) -> None:
        both = np.empty((SIDE, SIDE, 2), np.uint8)
        both[..., 0] = 255 * (1 - np.unpackbits(self._table[f"{name}_road"], axis=1))
        k = SIDE // WILD_SIDE
        both[..., 1] = self._table[f"{name}_wild"].repeat(k, 0).repeat(k, 1)
        _save(path, both)

    def outside(self, x: float, y: float, z: float) -> bool:
        """Whether the spot is on the painted ground: not in a cave under it nor on a floor of a tower."""
        rx, ry = int(x // REGION), int(y // REGION)
        name = f"{rx + TILE_ZERO_X}_{ry + TILE_ZERO_Y}"
        if name not in self.regions:
            return False
        with self._lock:
            if name not in self._levels:
                self._levels[name] = self._table[f"{name}_level"]
            level = self._levels[name]
        unit = REGION / LEVEL_SIDE
        return abs(float(level[int((y - ry * REGION) / unit), int((x - rx * REGION) / unit)]) - z) < OFF_GROUND

    def price(self, x: float, y: float) -> tuple[float, float]:
        """(off the road, among monsters), 0-1, at a spot (the measurements)."""
        rx, ry = int(x // REGION), int(y // REGION)
        ground = self._map(f"{rx + TILE_ZERO_X}_{ry + TILE_ZERO_Y}")
        if ground is None:
            return 1.0, 0.0
        off, wild = ground[int(y - ry * REGION) // 32, int(x - rx * REGION) // 32]
        return off / 255, wild / 255


def _save(path: Path, array: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.stem}.{os.getpid()}.tmp.npy")  # agents starting together: each its own, renamed
    np.save(tmp, array)
    os.replace(tmp, path)


def _overview(fine: np.ndarray, level: np.ndarray, layers: np.ndarray, height: np.ndarray, nswe: np.ndarray) -> np.ndarray:
    """:meth:`GroundMap.coarse` of a region: of each cell the layer nearest to the painted ground, of a block the middle."""
    n, cells = WILD_SIDE, 2048 // WILD_SIDE
    painted = level.repeat(2048 // LEVEL_SIDE, 0).repeat(2048 // LEVEL_SIDE, 1).T.astype(np.int32)  # [x, y] as the geodata
    best, here, side = np.full((2048, 2048), 1 << 30, np.int32), np.zeros((2048, 2048), np.int32), np.zeros((2048, 2048), np.uint8)
    for k in range(height.shape[2]):
        h = height[:, :, k].astype(np.int32)
        off = np.abs(h - painted)
        nearer = (k < layers) & (off < best)
        best[nearer], here[nearer], side[nearer] = off[nearer], h[nearer], nswe[:, :, k][nearer]
    ground = best < 1 << 30

    def blocks(a: np.ndarray) -> np.ndarray:
        return a.reshape(n, cells, n, cells).sum((1, 3), dtype=np.int64).T  # to rows = y

    some = np.maximum(blocks(ground), 1)
    out = np.empty((n, n, 5), "<i2")
    # a road narrower than a block is a road all the same
    road = (fine[..., 0] == 0).reshape(n, SIDE // n, n, SIDE // n).mean((1, 3))
    out[..., 0] = 255 * (1 - np.minimum(road * 2.5, 1))
    out[..., 1] = fine[::SIDE // n, ::SIDE // n, 1]
    out[..., 2] = 255 * blocks(ground & (side != 15)) // some
    out[..., 3] = np.where(blocks(ground) > 0, blocks(np.where(ground, here, 0)) // some, -32768)
    out[..., 4] = level.repeat(n // LEVEL_SIDE, 0).repeat(n // LEVEL_SIDE, 1)
    return out

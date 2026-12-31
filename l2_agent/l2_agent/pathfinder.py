"""
The compiled part of the path finding: A* over the cells of the geodata with the server's own movement rules
(``_astar.c``, see there), called through ctypes.

The C source is built into a shared library with the system's C compiler the first time an agent needs it, once per
machine and version of the source (``L2_ASTAR_DIR``, default ``~/.cache/l2agent``); ``python -m l2_agent.pathfinder
build`` builds it ahead. No Python headers: the same library serves any Python.

The regions come as three lists of arrays (layers, heights, nswe) and a grid that says which list entry holds which
region (:func:`regions`); the arrays stay in the shared memory map and only the cells the search looks at are read.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np

BLOCKED = -99999
SOURCE = Path(__file__).with_name("_astar.c")
BUILD_DIR = Path(os.environ.get("L2_ASTAR_DIR", Path.home() / ".cache" / "l2agent"))
#: no -ffast-math, no contraction into fused multiply-adds: the sums round as in the reference
CFLAGS = ("-O2", "-fPIC", "-shared", "-ffp-contract=off", "-fno-fast-math", "-std=c11")

_i64 = ctypes.c_int64
_p64 = ctypes.POINTER(ctypes.c_int64)
_p32 = ctypes.POINTER(ctypes.c_int32)
#: the monsters are looked up by squares of ground of 2**SQUARE cells, as in ``_astar.c``
SQUARE = 5


class Regs(ctypes.Structure):
    """``Regs`` of ``_astar.c``: the regions of a box."""

    _fields_ = [("layers", ctypes.POINTER(ctypes.c_void_p)), ("height", ctypes.POINTER(ctypes.c_void_p)),
                ("nswe", ctypes.POINTER(ctypes.c_void_p)), ("depth", _p64), ("grid", _p64),
                ("gw", _i64), ("gh", _i64), ("gx0", _i64), ("gy0", _i64)]


class Water(ctypes.Structure):
    """``Water`` of ``_astar.c``: the water zones."""

    _fields_ = [("zones", _p64), ("count", _i64), ("nodes", _p64)]


class Danger(ctypes.Structure):
    """``Danger`` of ``_astar.c``: the aggressive monsters."""

    _fields_ = [("rows", ctypes.POINTER(ctypes.c_double)), ("count", _i64), ("starts", _p64), ("near", _p32),
                *((n, _i64) for n in ("x0", "y0", "gw", "gh"))]


class Taste(ctypes.Structure):
    """``Taste`` of ``_astar.c``: what a walker likes."""

    _fields_ = [("maps", ctypes.POINTER(ctypes.c_void_p)), ("coarse", ctypes.POINTER(ctypes.c_void_p)),
                *((n, ctypes.c_double) for n in ("field", "wild", "slope", "drift", "greed")), ("seed", _i64)]


def library_path() -> Path:
    digest = hashlib.sha256(SOURCE.read_bytes() + " ".join(CFLAGS).encode()).hexdigest()[:16]
    return BUILD_DIR / f"astar-{digest}.so"


def build(force: bool = False) -> Path:
    """Compile ``_astar.c`` (when this version is not built yet); the library's path."""
    out = library_path()
    if out.exists() and not force:
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f"{out.name}.{os.getpid()}.tmp")
    cc = os.environ.get("CC", "cc")
    subprocess.run([cc, *CFLAGS, "-o", str(tmp), str(SOURCE), "-lm"], check=True)
    os.replace(tmp, out)  # agents starting together may build it at once: each its own file, renamed
    return out


@lru_cache(maxsize=1)
def _lib() -> ctypes.CDLL:
    # L2_ASTAR_SO: a library built otherwise (the tests' one with AddressSanitizer)
    lib = ctypes.CDLL(os.environ.get("L2_ASTAR_SO") or str(build()))
    R, W, D, T = ctypes.POINTER(Regs), ctypes.POINTER(Water), ctypes.POINTER(Danger), ctypes.POINTER(Taste)
    lib.astar_price.argtypes = [R, T, _i64, _i64, _i64]
    lib.astar_price.restype = ctypes.c_double
    lib.astar_nearest.argtypes = [R, _i64, _i64, _i64, _p64, _p64]
    lib.astar_nearest.restype = _i64
    lib.astar_is_wet.argtypes = [W, _i64, _i64, _i64]
    lib.astar_is_wet.restype = ctypes.c_int
    lib.astar_peril.argtypes = [D, ctypes.c_double, ctypes.c_double, ctypes.c_double]
    lib.astar_peril.restype = ctypes.c_double
    lib.astar_squares.argtypes = [D, _p64, _p32]
    lib.astar_squares.restype = _i64
    lib.astar_exposure.argtypes = [D, _i64, _i64, _i64, _i64, _i64]
    lib.astar_exposure.restype = ctypes.c_double
    lib.astar_line.argtypes = [R, W, _i64, _i64, _i64, _i64, _i64, _i64, _i64, ctypes.c_int, ctypes.c_int]
    lib.astar_line.restype = _i64
    f64 = ctypes.c_double
    lib.astar_last_free.argtypes = [R, W, f64, f64, _i64, f64, f64, f64, _i64, _i64, _p64]
    lib.astar_last_free.restype = ctypes.c_int
    lib.astar_search.argtypes = [R, W, D, T, _i64, _i64, _i64, _i64, _i64, _i64, _p64, _i64, _i64, _i64, _i64,
                                 ctypes.POINTER(ctypes.POINTER(ctypes.c_int32)), _p64]
    lib.astar_search.restype = ctypes.c_int
    lib.astar_turns.argtypes = [R, W, D, T, ctypes.POINTER(ctypes.c_int32), _i64, _i64, _i64, _i64, _p64]
    lib.astar_turns.restype = _i64
    lib.astar_spread.argtypes = [R, W, _i64, _i64, _i64, _i64, _i64, _i64, ctypes.c_void_p, ctypes.c_void_p,
                                 ctypes.c_void_p]
    lib.astar_spread.restype = ctypes.c_int
    lib.astar_free.argtypes = [ctypes.c_void_p]
    lib.astar_free.restype = None
    return lib


# -- the inputs: the C structures, holding on to the arrays they point into ---------------------------------------

def regions(layers: list, heights: list, nswes: list, grid: np.ndarray, gx0: int, gy0: int) -> Regs:
    """The regions of a box: ``grid[rx, ry]`` is the entry of the three lists holding region ``gx0 + rx, gy0 + ry``."""
    keep = [np.ascontiguousarray(a) for a in (*layers, *heights, *nswes)]
    n = len(layers)
    layers_c, heights_c, nswes_c = keep[:n], keep[n:2 * n], keep[2 * n:]
    for a, dtype in ((layers_c, np.uint8), (heights_c, np.dtype("<i2")), (nswes_c, np.uint8)):
        if any(x.dtype != dtype for x in a):
            raise TypeError(f"region arrays must be {dtype}")
    grid = np.ascontiguousarray(grid, np.int64)
    depth = np.array([h.shape[2] for h in heights_c], np.int64)
    ptrs = [(ctypes.c_void_p * max(n, 1))(*[a.ctypes.data for a in arrays]) for arrays in (layers_c, heights_c, nswes_c)]
    r = Regs(ctypes.cast(ptrs[0], ctypes.POINTER(ctypes.c_void_p)), ctypes.cast(ptrs[1], ctypes.POINTER(ctypes.c_void_p)),
             ctypes.cast(ptrs[2], ctypes.POINTER(ctypes.c_void_p)), depth.ctypes.data_as(_p64),
             grid.ctypes.data_as(_p64), grid.shape[0], grid.shape[1], int(gx0), int(gy0))
    r._keep = (keep, ptrs, depth, grid)
    return r


def water(zones: np.ndarray, nodes: np.ndarray) -> Water:
    """Zones: rows of (kind 0 box / 1 cylinder / 2 polygon, x0, x1, y0, y1, z0, z1, radius, first, last node)."""
    zones = np.ascontiguousarray(zones, np.int64).reshape(-1, 10)
    nodes = np.ascontiguousarray(nodes, np.int64).reshape(-1, 2)
    w = Water(zones.ctypes.data_as(_p64), zones.shape[0], nodes.ctypes.data_as(_p64))
    w._keep = (zones, nodes)
    return w


def danger(rows: np.ndarray) -> Danger:
    """Rows of (cell x, cell y, height, range in cells) of the aggressive monsters."""
    rows = np.ascontiguousarray(rows, np.float64).reshape(-1, 4)
    d = Danger(rows.ctypes.data_as(ctypes.POINTER(ctypes.c_double)), rows.shape[0])
    d._keep = rows
    if len(rows):
        lo, hi = (np.floor(v).astype(np.int64) for v in ((rows[:, :2] - rows[:, 3:]).min(0), (rows[:, :2] + rows[:, 3:]).max(0)))
        d.x0, d.y0 = lo.tolist()
        d.gw, d.gh = ((hi - lo >> SQUARE) + 1).tolist()
        starts = np.empty(d.gw * d.gh + 1, np.int64)
        d.starts = starts.ctypes.data_as(_p64)
        near = np.empty(_lib().astar_squares(ctypes.byref(d), d.starts, None), np.int32)
        d.near = near.ctypes.data_as(_p32)
        _lib().astar_squares(ctypes.byref(d), d.starts, d.near)
        d._keep = rows, starts, near
    return d


NO_DANGER = danger(np.zeros((0, 4)))


# -- the calls ----------------------------------------------------------------------------------------------------

def taste(maps: list[np.ndarray | None], coarse: list[np.ndarray | None], field: float, wild: float, slope: float,
          drift: float, greed: float, seed: int) -> Taste:
    """
    For each entry of the lists of :func:`regions` the ground, rows = y, ``None``: not known. ``maps``: uint8
    [1024, 1024, 2], 255 off the road, 255 where monsters stand thick; ``coarse``: int16 [256, 256, 5], the same two, the
    share (0-255) of cells not open on all sides, the height (-32768: no ground) and that of the painted ground.
    """
    fine, rough = _pointers(maps, np.uint8, (1024, 1024, 2)), _pointers(coarse, np.dtype("<i2"), (256, 256, 5))
    t = Taste(fine[0], rough[0], field, wild, slope, drift, greed, seed)
    t._keep = (fine, rough)
    return t


def _pointers(arrays: list[np.ndarray | None], dtype, shape: tuple[int, ...]) -> tuple:
    """The C array of the arrays' addresses (NULL for ``None``), and what it points into."""
    keep = [None if a is None else np.ascontiguousarray(a) for a in arrays]
    if any(a is not None and (a.dtype != dtype or a.shape != shape) for a in keep):
        raise TypeError(f"ground maps must be {dtype} {shape}")
    ptrs = (ctypes.c_void_p * max(len(keep), 1))(*[None if a is None else a.ctypes.data for a in keep])
    return ctypes.cast(ptrs, ctypes.POINTER(ctypes.c_void_p)), ptrs, keep


def _ref(t: Taste | None):
    return None if t is None else ctypes.byref(t)


def price(regs: Regs, t: Taste, cx: int, cy: int, z: int) -> float:
    """What a cell of the way costs the walker at the spot (1: a road)."""
    return float(_lib().astar_price(ctypes.byref(regs), ctypes.byref(t), cx, cy, z))


def nearest(regs: Regs, cx: int, cy: int, z: int) -> tuple[int, int, int]:
    """(layer, height, nswe) of the layer of the cell nearest to ``z``; layer -1 off the map."""
    h, n = _i64(), _i64()
    layer = _lib().astar_nearest(ctypes.byref(regs), cx, cy, z, ctypes.byref(h), ctypes.byref(n))
    return int(layer), int(h.value), int(n.value)


def is_wet(w: Water, cx: int, cy: int, z: int) -> bool:
    return bool(_lib().astar_is_wet(ctypes.byref(w), cx, cy, z))


def peril(d: Danger, cx: float, cy: float, z: float) -> float:
    return float(_lib().astar_peril(ctypes.byref(d), cx, cy, z))


def exposure(d: Danger, x0: int, y0: int, x1: int, y1: int, z: int) -> float:
    return float(_lib().astar_exposure(ctypes.byref(d), x0, y0, x1, y1, z))


def line(regs: Regs, w: Water, x0: int, y0: int, z0: int, x1: int, y1: int, max_climb: int, max_drop: int,
         strict: bool, swim: bool = False) -> int:
    """Height at the end of a straight walk from cell to cell along the server's line, or ``BLOCKED``."""
    return int(_lib().astar_line(ctypes.byref(regs), ctypes.byref(w), x0, y0, z0, x1, y1, max_climb, max_drop,
                                 int(strict), int(swim)))


def last_free(regs: Regs, w: Water, ax: float, ay: float, az: int, bx: float, by: float, stride: float,
              max_climb: int, max_drop: int) -> tuple[int, int, int, bool] | None:
    """Where an attack order from a to b (world units) ends and whether that is b; ``None`` without ground at a."""
    last = (ctypes.c_int64 * 3)()
    status = _lib().astar_last_free(ctypes.byref(regs), ctypes.byref(w), ax, ay, az, bx, by, stride, max_climb, max_drop,
                                    last)
    return None if status < 0 else (int(last[0]), int(last[1]), int(last[2]), status == 1)


def search(regs: Regs, w: Water, d: Danger, sx: int, sy: int, sz: int, gx: int, gy: int, gz: int,
           box: tuple[int, int, int, int], goal_cells: int, max_climb: int, max_drop: int,
           bits: int, t: Taste | None = None) -> tuple[np.ndarray, int]:
    """
    The cells of the way, an array (n, 3) of cell x, cell y, height, and a status: 1 found, 0 no way, -1 the table of
    nodes (``2**bits``) is too small. ``box``: (x0, y0, x1, y1), the cells the search may use. ``t``: the walker's :func:`taste`.
    """
    lib = _lib()
    box_c = (ctypes.c_int64 * 4)(*box)
    out, n = ctypes.POINTER(ctypes.c_int32)(), _i64()
    status = lib.astar_search(ctypes.byref(regs), ctypes.byref(w), ctypes.byref(d), _ref(t), sx, sy, sz, gx, gy, gz, box_c,
                              goal_cells, max_climb, max_drop, bits, ctypes.byref(out), ctypes.byref(n))
    if status == -2:
        raise MemoryError("A*: out of memory")
    if status != 1:
        return np.zeros((0, 3), np.int32), status
    try:
        way = np.ctypeslib.as_array(out, shape=(n.value, 3)).copy()
    finally:
        lib.astar_free(out)
    return way, 1


def turns(regs: Regs, w: Water, d: Danger, way: np.ndarray, max_climb: int, max_drop: int, longest: int,
          t: Taste | None = None) -> list[int]:
    """Indices into ``way`` of the turn points: each is in a straight walk of the one before (``longest`` cells)."""
    way = np.ascontiguousarray(way, np.int32)
    out = np.empty(max(len(way), 1), np.int64)
    count = _lib().astar_turns(ctypes.byref(regs), ctypes.byref(w), ctypes.byref(d), _ref(t),
                               way.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)), len(way), max_climb, max_drop,
                               longest, out.ctypes.data_as(_p64))
    if count < 0:
        raise MemoryError("A*: out of memory")
    return [int(i) for i in out[:count]]


#: the steps of :func:`spread` (``DX``, ``DY`` of ``_astar.c``), counted from 1
STEPS = ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))


def spread(regs: Regs, w: Water, sx: int, sy: int, sz: int, radius: int, max_climb: int,
           max_drop: int) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """
    The ways from a cell to all within ``radius`` cells: arrays [2 * radius + 1, 2 * radius + 1] around it of the way's
    length in cells (-1: none), the height there and the last step (index into ``STEPS``); ``None`` without ground.
    """
    side = 2 * radius + 1
    length, height, came = (np.empty((side, side), t) for t in (np.float32, np.int16, np.uint8))
    status = _lib().astar_spread(ctypes.byref(regs), ctypes.byref(w), sx, sy, sz, radius, max_climb, max_drop,
                                 length.ctypes.data, height.ctypes.data, came.ctypes.data)
    if status == -2:
        raise MemoryError("spread: out of memory")
    return (length, height, came) if status else None


if __name__ == "__main__":
    if sys.argv[1:] == ["build"]:
        print(build(force=True))
    else:
        print("python -m l2_agent.pathfinder build")

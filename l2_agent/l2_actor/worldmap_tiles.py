"""
Relief tiles of the whole world for the dashboard's map (``/map``), made once from the geodata.

Each region of ``l2jc6_geodata.parquet`` (2048 x 2048 cells of 16 world units) is read alone, shaded (the top layer
of every cell: a hillshade over a colour ramp of the height, the water zones of ``l2jc6_zones.parquet`` in blue) and
cut into 256-pixel PNG tiles of a Leaflet pyramid, then dropped, so the memory stays at a few hundred MB whatever the
number of regions.

The pyramid (see ``ZOOM_MAX``): at zoom ``z`` a pixel is ``2048 / 2**z`` world units, ``x`` grows east and ``y``
south as in the game, and pixel (0, 0) is the north-west corner of region ``ORIGIN`` (15_10). At ``ZOOM_MAX`` (6) a
pixel is 32 units (2 x 2 cells) and a region 4 x 4 tiles; at zoom 4 a region is one tile; zooms 3..0 are made from
the zoom-4 tiles. The page shows the map deeper by stretching the zoom-6 tiles.

Usage (from ``l2_agent/``)::

    python -m l2_actor.worldmap_tiles                 # every region -> checkpoints/worldmap_tiles/
    python -m l2_actor.worldmap_tiles --only 17_25 23_11 --out /tmp/tiles   # a few regions, to measure
"""

from __future__ import annotations

import argparse
import json
import logging
import struct
import time
import zlib
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

from l2_agent.geomap import _water_zones
from l2_agent.knowledge import DATA_DIR

log = logging.getLogger(__name__)

OUT = Path(__file__).resolve().parents[1] / "checkpoints" / "worldmap_tiles"
REGION_CELLS = 2048
REGION_UNITS = REGION_CELLS * 16
TILE_ZERO_X, TILE_ZERO_Y = 20, 18
#: the north-west region of the map: pixel (0, 0) of every zoom is its corner
ORIGIN = (15, 10)
#: the deepest zoom made: one pixel per 2 x 2 cells (32 world units)
ZOOM_MAX = 6
#: the zoom at which a region is one tile
ZOOM_REGION = 4
TILE = 256
#: colour of cells without geodata (and of the page behind missing tiles)
NODATA = (24, 28, 33)
#: height (world units) -> colour of the ground; between the stops the colour is interpolated
RAMP = [(-8000, (40, 70, 60)), (-4500, (70, 110, 70)), (-3000, (110, 140, 80)), (-1500, (165, 165, 100)),
        (0, (175, 150, 105)), (2000, (150, 125, 100)), (4500, (165, 160, 155)), (8000, (235, 235, 235))]
WATER = np.array((52, 98, 150), np.float32)
#: a region whose ground varies less than this (world units) is a filler without real ground
FLAT = 16
#: light from the north-west, 45 degrees up; ``EXAGGERATION`` steepens the slopes for the shade
AZIMUTH, ALTITUDE, EXAGGERATION = 315.0, 45.0, 2.0


def world_to_pixel(x: float, y: float, zoom: int = ZOOM_MAX) -> tuple[float, float]:
    """Pixel of world point ``(x, y)`` at ``zoom`` (the page does the same with its CRS)."""
    scale = 2 ** zoom / 2048
    return ((x - (ORIGIN[0] - TILE_ZERO_X) * REGION_UNITS) * scale,
            (y - (ORIGIN[1] - TILE_ZERO_Y) * REGION_UNITS) * scale)


def write_png(path: Path, img: np.ndarray) -> None:
    """An RGB image (h, w, 3 uint8) as a PNG, each row with the Up filter (shaded relief packs about twice as tight)."""
    h, w, _ = img.shape
    rows = img.reshape(h, w * 3)
    up = rows.copy()
    up[1:] = rows[1:] - rows[:-1]  # uint8 wraps: the PNG Up filter
    raw = np.empty((h, w * 3 + 1), np.uint8)
    raw[:, 0] = 2
    raw[0, 0] = 0
    raw[0, 1:] = rows[0]
    raw[1:, 1:] = up[1:]

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw.tobytes(), 9)) + chunk(b"IEND", b""))


def read_png(path: Path) -> np.ndarray:
    """An RGB PNG written by ``write_png`` back into (h, w, 3) uint8."""
    data = path.read_bytes()
    pos, idat, w, h = 8, b"", 0, 0
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            w, h = struct.unpack(">II", body[:8])
        elif kind == b"IDAT":
            idat += body
        pos += 12 + n
    raw = np.frombuffer(zlib.decompress(idat), np.uint8).reshape(h, w * 3 + 1)
    rows = raw[:, 1:].copy()
    for r in range(1, h):
        if raw[r, 0] == 2:
            rows[r] += rows[r - 1]
    return rows.reshape(h, w, 3)


def ramp(height: np.ndarray) -> np.ndarray:
    """Colour (…, 3 float32) of each height."""
    stops = np.array([s[0] for s in RAMP], np.float32)
    colours = np.array([s[1] for s in RAMP], np.float32)
    return np.stack([np.interp(height, stops, colours[:, c]) for c in range(3)], axis=-1).astype(np.float32)


def hillshade(height: np.ndarray, spacing: float) -> np.ndarray:
    """Light (0..1) on each point of a height grid indexed [x, y] (x east, y south), ``spacing`` units apart."""
    gx, gy = np.gradient(height.astype(np.float32) * EXAGGERATION, spacing)
    # Image convention: rows go south, so the north-facing slope is -gy.
    slope = np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gy, -gx)  # direction the slope faces (downhill), in map axes with y north
    az, alt = np.radians(90.0 - AZIMUTH), np.radians(ALTITUDE)
    shade = np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(az - aspect)
    return np.clip(shade, 0.0, 1.0)


def region_image(layers: np.ndarray, height: np.ndarray, rx: int, ry: int, water: list) -> np.ndarray:
    """
    The region shaded at ``ZOOM_MAX`` (1024 x 1024 x 3 uint8, indexed [row = y, column = x]): the top layer of each
    cell (layer 0 is the highest), averaged over 2 x 2 cells; water where a water zone's surface lies over it.
    """
    top = height[..., 0].astype(np.float32)  # [x, y]
    has = layers > 0
    if has.any() and float(top[has].max() - top[has].min()) < FLAT:
        has = np.zeros_like(has)  # a filler region of one height (no real ground): drawn as no data
    if has.any() and not has.all():  # holes take the mean height, so the shade does not see cliffs at their edges
        top[~has] = float(top[has].mean())
    light = hillshade(top, 16.0)
    colour = ramp(top) * (0.35 + 0.85 * light[..., None])
    # Water: inside a zone's outline and under its surface (the sea bottom is the ground of the geodata).
    x0, y0 = (rx - TILE_ZERO_X) * REGION_UNITS, (ry - TILE_ZERO_Y) * REGION_UNITS
    zones = [z for z in water if z.box[0] <= x0 + REGION_UNITS and z.box[1] >= x0
             and z.box[2] <= y0 + REGION_UNITS and z.box[3] >= y0]
    if zones:
        step = 32  # the test on the 1024 grid, broadcast back to the cells
        xs = x0 + np.arange(REGION_CELLS // 2) * step + step // 2
        ys = y0 + np.arange(REGION_CELLS // 2) * step + step // 2
        gx, gy = np.meshgrid(xs, ys, indexing="ij")
        depth = np.full(gx.shape, -1.0, np.float32)
        top2 = top.reshape(REGION_CELLS // 2, 2, REGION_CELLS // 2, 2).mean(axis=(1, 3))
        for zone in zones:
            inside = zone.contains_many(gx, gy) & (top2 <= zone.max_z) & (top2 >= zone.min_z - 2000)
            depth = np.where(inside, np.maximum(depth, zone.max_z - top2), depth)
        wet = np.repeat(np.repeat(depth >= 0, 2, axis=0), 2, axis=1)
        d = np.repeat(np.repeat(np.clip(depth, 0, 1500) / 1500, 2, axis=0), 2, axis=1)[..., None]
        tint = WATER * (1.0 - 0.45 * d) * (0.75 + 0.35 * light[..., None])
        colour = np.where(wet[..., None], tint, colour)
    colour[~has] = NODATA
    small = colour.reshape(REGION_CELLS // 2, 2, REGION_CELLS // 2, 2, 3).mean(axis=(1, 3))
    return np.clip(small, 0, 255).astype(np.uint8).transpose(1, 0, 2)  # [x, y] -> [row = y, column = x]


def shrink(img: np.ndarray) -> np.ndarray:
    """Half the size, each pixel the mean of 2 x 2."""
    h, w, _ = img.shape
    return img.reshape(h // 2, 2, w // 2, 2, 3).mean(axis=(1, 3)).astype(np.uint8)


def cut(img: np.ndarray, zoom: int, tx0: int, ty0: int, out: Path) -> int:
    """Writes the tiles of an image whose corner is tile ``(tx0, ty0)`` of ``zoom``; returns the bytes written."""
    total = 0
    for i in range(img.shape[1] // TILE):
        for j in range(img.shape[0] // TILE):
            path = out / str(zoom) / str(tx0 + i) / f"{ty0 + j}.png"
            write_png(path, np.ascontiguousarray(img[j * TILE:(j + 1) * TILE, i * TILE:(i + 1) * TILE]))
            total += path.stat().st_size
    return total


def generate(out: Path, only: set[tuple[int, int]] | None = None) -> dict:
    geo = pq.ParquetFile(DATA_DIR / "l2jc6_geodata.parquet")
    water = _water_zones(DATA_DIR / "l2jc6_zones.parquet")
    keys = geo.read(columns=["rx", "ry"]).to_pylist()
    groups = [g for g in range(geo.num_row_groups) for _ in range(geo.metadata.row_group(g).num_rows)]
    regions: dict[tuple[int, int], np.ndarray] = {}  # zoom-4 image of each region, for the zooms above
    total, started = 0, time.monotonic()
    for i, (key, group) in enumerate(zip(keys, groups)):
        rx, ry = key["rx"], key["ry"]
        if only and (rx, ry) not in only:
            continue
        table = geo.read_row_group(group, columns=["rx", "ry", "max_layers", "layers", "height"])
        row = next(r for r in table.to_pylist() if (r["rx"], r["ry"]) == (rx, ry))
        del table
        shape = (REGION_CELLS, REGION_CELLS)
        layers = np.frombuffer(row["layers"], np.uint8).reshape(shape)
        height = np.frombuffer(row["height"], "<i2").reshape(*shape, row["max_layers"])
        img = region_image(layers, height, rx, ry, water)
        del row, layers, height
        for zoom in range(ZOOM_MAX, ZOOM_REGION - 1, -1):
            n = 2 ** (zoom - ZOOM_REGION)
            total += cut(img, zoom, (rx - ORIGIN[0]) * n, (ry - ORIGIN[1]) * n, out)
            if zoom > ZOOM_REGION:
                img = shrink(img)
        regions[(rx, ry)] = img
        log.info("Region %d_%d done (%d/%d), %.1f MB so far, %.0f s", rx, ry, i + 1, len(keys), total / 1e6,
                 time.monotonic() - started)
    # Zooms 3..0: each tile is 2 x 2 tiles of the zoom below, shrunk; the regions not made now come from disk.
    level = {(rx - ORIGIN[0], ry - ORIGIN[1]): img for (rx, ry), img in regions.items()}
    for key in keys:
        tile = (key["rx"] - ORIGIN[0], key["ry"] - ORIGIN[1])
        path = out / str(ZOOM_REGION) / str(tile[0]) / f"{tile[1]}.png"
        if tile not in level and path.exists():
            level[tile] = read_png(path)
    for zoom in range(ZOOM_REGION - 1, -1, -1):
        upper: dict[tuple[int, int], np.ndarray] = {}
        for tx, ty in {(x // 2, y // 2) for x, y in level}:
            block = np.empty((2 * TILE, 2 * TILE, 3), np.uint8)
            block[:] = NODATA
            for dx in range(2):
                for dy in range(2):
                    child = level.get((2 * tx + dx, 2 * ty + dy))
                    if child is not None:
                        block[dy * TILE:(dy + 1) * TILE, dx * TILE:(dx + 1) * TILE] = child
            upper[(tx, ty)] = shrink(block)
            path = out / str(zoom) / str(tx) / f"{ty}.png"
            write_png(path, upper[(tx, ty)])
            total += path.stat().st_size
        level = upper
    meta = {"origin": ORIGIN, "zoom_max": ZOOM_MAX, "zoom_region": ZOOM_REGION, "tile": TILE, "nodata": NODATA,
            "regions": sorted(f"{k['rx']}_{k['ry']}" for k in keys), "made": len(regions), "bytes": total}
    (out / "meta.json").write_text(json.dumps(meta))
    log.info("Done: %d region(s), %.1f MB in %.0f s", len(regions), total / 1e6, time.monotonic() - started)
    return meta


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Relief tiles of the world map from the geodata.")
    p.add_argument("--out", type=Path, default=OUT)
    p.add_argument("--only", nargs="*", default=None, help="Regions rx_ry to make (default: all)")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname).1s %(message)s", datefmt="%H:%M:%S")
    only = {tuple(int(v) for v in r.split("_")) for r in args.only} if args.only else None
    generate(args.out, only)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

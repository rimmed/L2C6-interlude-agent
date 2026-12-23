"""
The geodata's Parquet tables turned into the files an agent maps (:class:`l2_agent.geomap.GeoMap`): run apart, so the
agent never loads pyarrow.

    python l2_agent/geoprep.py index GEODATA.parquet ZONES.parquet CACHE_DIR [WATER.json]  # index.npy, the zones
    python l2_agent/geoprep.py region GEODATA.parquet CACHE_DIR RX RY           # RX_RY_{layers,height,nswe}.npy
    python l2_agent/geoprep.py all GEODATA.parquet ZONES.parquet CACHE_DIR      # the index and every region

The agent runs the first two itself (a subprocess, once per machine and region while the cache lives); ``all``
prepares a cache ahead (about 50 MB a region, 173 regions). Each file is written under another name and renamed:
agents may ask for the same region at once. No imports of the package, so the agent can run it by its path.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np

REGION_CELLS = 2048
ARRAYS = ("layers", "height", "nswe")


def _write(path: Path, write) -> None:
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    with open(tmp, "wb") as f:
        write(f)
    os.replace(tmp, path)


def index(geodata: str, zones: str, cache_dir: str, water_file: str | None = None) -> None:
    """(rx, ry, row group, row in it) of every region; the water zones' outlines."""
    import pyarrow.parquet as pq  # noqa: PLC0415

    file = pq.ParquetFile(geodata)
    names = file.read(columns=["rx", "ry"]).to_pylist()
    groups = [g for g in range(file.num_row_groups) for _ in range(file.metadata.row_group(g).num_rows)]
    offsets = [i - groups.index(g) for i, g in enumerate(groups)]
    rows = np.array([(r["rx"], r["ry"], groups[i], offsets[i]) for i, r in enumerate(names)], dtype=np.int32)
    out = Path(cache_dir)
    _write(out / "index.npy", lambda f: np.save(f, rows))
    water = []
    if zones and Path(zones).exists():
        table = pq.read_table(zones, columns=["type", "shape", "nodes", "min_z", "max_z", "radius"]).to_pylist()
        water = [{k: r[k] for k in ("shape", "nodes", "min_z", "max_z", "radius")} for r in table
                 if r["type"] == "WaterZone" and r["nodes"] and r["min_z"] is not None and r["max_z"] is not None]
    _write(Path(water_file) if water_file else out / "water.json", lambda f: f.write(json.dumps(water).encode()))


def region(geodata: str, cache_dir: str, rx: int, ry: int) -> bool:
    """The region's three arrays as .npy files; ``False`` when the table has no such region."""
    import pyarrow.parquet as pq  # noqa: PLC0415

    out = Path(cache_dir)
    rows = np.load(out / "index.npy")
    hit = rows[(rows[:, 0] == rx) & (rows[:, 1] == ry)]
    if not len(hit):
        return False
    group, offset = int(hit[0, 2]), int(hit[0, 3])
    file = pq.ParquetFile(geodata)
    row = file.read_row_group(group, columns=["max_layers", *ARRAYS]).slice(offset, 1).to_pylist()[0]
    k, shape = row["max_layers"], (REGION_CELLS, REGION_CELLS)
    arrays = (np.frombuffer(row["layers"], np.uint8).reshape(shape),
              np.frombuffer(row["height"], "<i2").reshape(*shape, k),
              np.frombuffer(row["nswe"], np.uint8).reshape(*shape, k))
    for name, array in zip(ARRAYS, arrays):
        _write(out / f"{rx}_{ry}_{name}.npy", lambda f, a=array: np.save(f, a))
    return True


def main(argv: list[str]) -> int:
    cmd, *rest = argv
    if cmd == "index":
        index(*rest)
    elif cmd == "region":
        geodata, cache_dir, rx, ry = rest
        return 0 if region(geodata, cache_dir, int(rx), int(ry)) else 2
    elif cmd == "all":
        geodata, zones, cache_dir = rest
        index(geodata, zones, cache_dir)
        for rx, ry, _, _ in np.load(Path(cache_dir) / "index.npy"):
            region(geodata, cache_dir, int(rx), int(ry))
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

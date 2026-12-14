"""
Compare repaired regions with what they were before and report what a repair must not do: steps opened through a
wall of the client, new pockets, spawn points that lost their floor. Changes no file; exits with 1 on a finding.
``added_apart`` counts the added layers one cannot walk to and back from (closed houses, or floor behind rock).

Usage (from ``l2_agent/``)::

    python -m geo.audit 25_12 --before ../geodata_work/stazis --after ../geodata_work/stazis ../geodata_work/mithril
"""

from __future__ import annotations

import argparse
import json
import sys

import numpy as np

from . import l2j, topology
from .repair import DIRECTIONS
from .scan import DATA, NPC_DZ, load_overlay, monster_points, npc_points
from .walls import Walls


def _padded(a: np.ndarray, k: int) -> np.ndarray:
    return np.pad(a, ((0, 0), (0, 0), (0, k - a.shape[2])))


def changed_cells(before: l2j.Region, after: l2j.Region) -> np.ndarray:
    """(n, 2) region cells whose layers or directions differ."""
    k = max(before.height.shape[2], after.height.shape[2])
    differ = before.layers != after.layers
    for name in ("height", "nswe"):
        differ |= (_padded(getattr(before, name), k) != _padded(getattr(after, name), k)).any(2)
    return np.argwhere(differ)


def _step(region: l2j.Region, cx: int, cy: int, height: int, dx: int, dy: int) -> int | None:
    """The height a step lands on, ``None`` when it leaves the region or goes up too far."""
    a, b = cx + dx, cy + dy
    if not (0 <= a < l2j.REGION_CELLS and 0 <= b < l2j.REGION_CELLS) or not region.layers[a, b]:
        return None
    to = int(region.height[a, b, region.nearest_layer(a, b, height)])
    return None if to - height > topology.STEP_UP_LIMIT else to


def opened_through_walls(before: l2j.Region, after: l2j.Region, walls: Walls) -> list[tuple[int, int, int]]:
    """World points of the layers with a step of ``after`` that ``before`` did not have and that crosses a wall."""
    ox, oy = after.origin
    around = {(int(x) + dx, int(y) + dy) for x, y in changed_cells(before, after)
              for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1))}
    out = []
    for cx, cy in around:
        if not (0 <= cx < l2j.REGION_CELLS and 0 <= cy < l2j.REGION_CELLS):
            continue
        old = {int(h): int(n) for h, n in zip(before.height[cx, cy, :before.layers[cx, cy]], before.nswe[cx, cy])}
        for h, n in zip(after.height[cx, cy, :after.layers[cx, cy]].tolist(), after.nswe[cx, cy].tolist()):
            for bit, dx, dy, _opp in DIRECTIONS:
                to = _step(after, cx, cy, h, dx, dy) if n & bit else None
                if to is None or (old.get(h, 0) & bit and _step(before, cx, cy, h, dx, dy) == to):
                    continue
                if walls.blocked(cx, cy, dx, dy, h, to):
                    out.append((ox + cx * 16 + 8, oy + cy * 16 + 8, h))
                    break
    return out


def new_pockets(before: l2j.Region, after: l2j.Region) -> list[tuple[int, int, int, int]]:
    """(nodes, x, y, z) of the pockets of ``after`` that share no node with one of ``before``."""
    known = set().union(*topology.region_pockets(before))
    ox, oy = after.origin
    out = []
    for pocket in topology.region_pockets(after):
        if known.isdisjoint(pocket):
            cx, cy, h = min(pocket)
            out.append((len(pocket), ox + cx * 16 + 8, oy + cy * 16 + 8, h))
    return sorted(out, reverse=True)


def spawn_points(reg: str) -> list[tuple[int, int, int]]:
    """Every fixed spawn point of the region, NPCs and monsters."""
    points = [(x, y, z) for _f, _id, x, y, z in npc_points()]
    for f in sorted((DATA / "spawns").rglob("*.xml")):
        points += [(x, y, z) for _id, x, y, z in monster_points(str(f.relative_to(DATA / "spawns")))]
    return [p for p in points if "%d_%d" % l2j.region_of(p[0], p[1]) == reg]


def without_floor(region: l2j.Region, points: list[tuple[int, int, int]]) -> set[tuple[int, int, int]]:
    out = set()
    for x, y, z in points:
        cx, cy = region.cell_of(x, y)
        hs = region.height[cx, cy, :region.layers[cx, cy]]
        if not len(hs) or np.abs(hs - z).min() > NPC_DZ:
            out.add((x, y, z))
    return out


def audit(reg: str, before: l2j.Region, after: l2j.Region) -> dict:
    points = spawn_points(reg)
    bare_before, bare_after = without_floor(before, points), without_floor(after, points)
    through, pockets = opened_through_walls(before, after, Walls(reg)), new_pockets(before, after)
    return {"region": reg, "changed_cells": len(changed_cells(before, after)),
            "layers_added": int(after.layers.sum(dtype=np.int64) - before.layers.sum(dtype=np.int64)),
            "through_walls": len(through), "through_walls_at": through[:5],
            "new_pockets": len(pockets), "new_pockets_at": pockets[:5],
            "spawn_points": len(points), "without_floor_before": len(bare_before), "without_floor_after": len(bare_after),
            "added_apart": len(topology.added_apart(before, after)),
            "lost_floor": sorted(bare_after - bare_before)[:5]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("regions", nargs="+")
    ap.add_argument("--before", nargs="+", required=True, help="geodata folders, later ones replacing regions of earlier ones")
    ap.add_argument("--after", nargs="+", required=True)
    args = ap.parse_args()
    bad = False
    for reg in args.regions:
        report = audit(reg, load_overlay(args.before, reg), load_overlay(args.after, reg))
        bad |= bool(report["through_walls"] or report["new_pockets"] or report["lost_floor"])
        print(json.dumps(report), flush=True)
    sys.exit(bad)


if __name__ == "__main__":
    main()

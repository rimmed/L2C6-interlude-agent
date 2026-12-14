"""
The client's walls between neighbouring geodata cells: steep BSP polygons and colliding static mesh faces. A wall
stands on a floor, so the floor's height alone does not tell that two cells are apart; the repair asks here before
it joins them.
"""

from __future__ import annotations

from collections import defaultdict

import numpy as np

from . import l2j, scene, unreal

#: a face whose normal is flatter than this is a wall, not a ramp or a floor
STEEP = 0.5
#: heights over the higher floor of a step at which a wall stops it: over the step a character climbs (40), under its head
CHEST = (45, 60)
#: the world-sized hull of a map
HULL = 40000
#: the geodata stores a floor this far over the client's (``repair.GEO_ABOVE_FLOOR``)
OVER_FLOOR = 32
#: cells per bucket of the index
BUCKET = 16


class Walls:
    """Whether the client has a wall between two neighbouring cells of one region."""

    def __init__(self, region: str) -> None:
        self.region = region
        ox, oy = l2j.region_origin(*map(int, region.split("_")))
        tris = self._steep(self._triangles(region))
        # in cell units, with cell centres at whole numbers; z stays in world units
        tris[:, :, 0] = (tris[:, :, 0] - ox) / l2j.CELL_SIZE - 0.5
        tris[:, :, 1] = (tris[:, :, 1] - oy) / l2j.CELL_SIZE - 0.5
        self._tris = tris
        self._lo, self._hi = (tris.min(1), tris.max(1)) if len(tris) else (np.zeros((0, 3)), np.zeros((0, 3)))
        self._index = self._buckets()

    @staticmethod
    def _triangles(region: str) -> np.ndarray:
        """World triangles (m, 3, 3) of everything a character collides with."""
        package = scene.map_package(region)
        bsp = []
        for poly, _normal, flags in unreal.bsp_polygons(package):
            if np.ptp(poly[:, :2], axis=0).max() > HULL or flags & (scene.PF_NOT_SOLID | scene.PF_PORTAL):
                continue
            bsp += [(poly[0], poly[k], poly[k + 1]) for k in range(1, len(poly) - 1)]
        parts = [np.array(bsp, float).reshape(-1, 3, 3)]
        for actor in unreal.mesh_actors(package):
            mesh = scene._mesh(actor.mesh)
            if mesh is not None and len(mesh.triangles):
                parts.append(actor.transform(mesh.vertices)[mesh.triangles[mesh.collides]].astype(float))
        return np.concatenate(parts)

    @staticmethod
    def _steep(tris: np.ndarray) -> np.ndarray:
        normal = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
        length = np.linalg.norm(normal, axis=1)
        return tris[(length > 1e-6) & (np.abs(normal[:, 2]) < STEEP * length)].copy()

    def _buckets(self) -> dict[tuple[int, int], np.ndarray]:
        index = defaultdict(list)
        first = np.floor(self._lo[:, :2] / BUCKET).astype(int)
        last = np.floor(self._hi[:, :2] / BUCKET).astype(int)
        for t, ((x0, y0), (x1, y1)) in enumerate(zip(first.tolist(), last.tolist())):
            for bx in range(x0, x1 + 1):
                for by in range(y0, y1 + 1):
                    index[bx, by].append(t)
        return {k: np.array(v) for k, v in index.items()}

    def blocked(self, cx: int, cy: int, dx: int, dy: int, height: int, to_height: int) -> bool:
        """
        Whether a wall stands between region cell ``(cx, cy)`` and its neighbour ``(dx, dy)`` away, for a step
        between layers at the given geodata heights.
        """
        floor = max(height, to_height) - OVER_FLOOR
        near = self._near(cx, cy, cx + dx, cy + dy)
        return any(self._crosses(near, cx, cy, dx, dy, floor + up) for up in CHEST)

    def _near(self, x0: int, y0: int, x1: int, y1: int) -> np.ndarray:
        x0, x1, y0, y1 = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
        keys = {(x0 // BUCKET, y0 // BUCKET), (x1 // BUCKET, y1 // BUCKET)}
        found = [self._index[k] for k in keys if k in self._index]
        if not found:
            return np.zeros(0, int)
        t = found[0] if len(found) == 1 else np.unique(np.concatenate(found))
        lo, hi = self._lo[t], self._hi[t]
        return t[(lo[:, 0] <= x1) & (hi[:, 0] >= x0) & (lo[:, 1] <= y1) & (hi[:, 1] >= y0)]

    def _crosses(self, near: np.ndarray, cx: int, cy: int, dx: int, dy: int, z: float) -> bool:
        """Whether one of the triangles ``near`` cuts the horizontal line between the two cell centres at height ``z``."""
        along = 0 if dx else 1
        line = cy if dx else cx
        start, end = sorted((cx, cx + dx) if dx else (cy, cy + dy))
        for t in near[(self._lo[near, 2] <= z) & (self._hi[near, 2] >= z)]:
            tri = self._tris[t]
            cut = []
            for a, b in ((0, 1), (1, 2), (2, 0)):
                if (tri[a, 2] > z) != (tri[b, 2] > z):
                    cut.append(tri[a] + (z - tri[a, 2]) / (tri[b, 2] - tri[a, 2]) * (tri[b] - tri[a]))
            if len(cut) != 2:
                continue
            d0, d1 = cut[0][1 - along] - line, cut[1][1 - along] - line
            if (d0 > 0) != (d1 > 0) and start <= cut[0][along] + d0 / (d0 - d1) * (cut[1][along] - cut[0][along]) <= end:
                return True
        return False

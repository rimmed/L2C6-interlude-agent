"""
The roads painted on the ground and the places where monsters live, for ways a person would walk (``l2_agent/groundmap.py``).

    python -m geo.roads build [--client client_files] [--spawns .../data/spawns --npcs .../data/stats/npcs] [-r 19_21 ...]
    python -m geo.roads pictures OUT_DIR [-r ...]      # the ground, the roads and the monsters, to look over by eye

``build`` writes ``l2_agent/data/ground.npz``, small enough for the repository. Of every region (rows = y, cols = x):

* ``XX_YY_road``: 1024 x 1024 bits (32 units a pixel), a road there;
* ``XX_YY_wild``: 256 x 256 uint8 (128 units), how thick monsters live there, 255: one in every 600 x 600 units or more;
* ``XX_YY_level``: 128 x 128 int16 (256 units), the height of the painted ground: a cave under it has no roads.

Which textures are roads says ``geo/roads.json``: found by eye on the masks of all the regions.
"""

from __future__ import annotations

import argparse
import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy import ndimage

from .ground import CLIENT, PIXEL, SIDE, GroundLayers

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "l2_agent" / "data" / "ground.npz"
RULES = Path(__file__).with_name("roads.json")
GAME = ROOT.parent / "L2J_Mobius" / "L2J_Mobius_CT_0_Interlude" / "dist" / "game" / "data"
WILD_SIDE, LEVEL_SIDE = 256, 128
#: one monster in a square of so many units: as thick as it gets for a traveller
THICK = 600.0
#: a monster's surroundings (units) that a traveller keeps out of
AROUND = 300.0
#: a spawn this far above or below the ground is in a cave or a tower: no matter to who walks past outside
OFF_GROUND = 500.0


@dataclass
class RoadRules:
    """The road textures: everywhere, in single regions, and the base layer that is a road where it shows in the grass."""

    textures: set[str]
    regions: dict[str, set[str]] = field(default_factory=dict)
    gaps: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path = RULES) -> "RoadRules":
        d = json.loads(path.read_text(encoding="utf-8"))
        return cls(set(d["textures"]), {k: set(v) for k, v in d["regions"].items()}, d["gaps"])


class RoadMask:
    """The roads of a region from its painted layers: specks away, small breaks closed."""

    #: how much of the road's texture is seen on a road
    SEEN = 0.3
    #: breaks up to so many pixels are closed; what is no longer than so many is a speck
    CLOSE, SPECK = 4, 24
    #: for the gaps in the grass: bare ground wider than so many pixels is a square, and only long ones are roads
    WIDE, LONG = 12, 150

    def __init__(self, rules: RoadRules):
        self.rules = rules

    def of(self, region: str, ground: GroundLayers) -> np.ndarray:
        """SIDE x SIDE booleans."""
        seen = ground.visible()
        names = self.rules.textures | self.rules.regions.get(region, set())
        paint = sum((a for name, a in seen.items() if name in names), np.zeros((SIDE, SIDE), np.float32))
        mask = self._tidy(ndimage.gaussian_filter(paint, 1.0) > self.SEEN, self.SPECK)
        base = self.rules.gaps.get(region)
        if base in seen:
            bare = ndimage.uniform_filter(seen[base], 7) > 0.55
            disc = _disc(self.WIDE)
            wide = ndimage.binary_dilation(ndimage.binary_opening(np.pad(bare, 32, mode="edge"), disc), _disc(5))
            bare &= ~wide[32:-32, 32:-32] & (steepness(ground) < 0.8)
            mask |= self._tidy(bare, self.LONG, close=6)
        return mask

    def _tidy(self, mask: np.ndarray, speck: int, close: int | None = None) -> np.ndarray:
        r = close or self.CLOSE
        closed = ndimage.binary_closing(np.pad(mask, r + 1), _disc(r))[r + 1:-r - 1, r + 1:-r - 1]
        labels, n = ndimage.label(closed, np.ones((3, 3)))
        keep = np.zeros(n + 1, bool)
        for i, (ys, xs) in enumerate(ndimage.find_objects(labels), 1):
            keep[i] = max(ys.stop - ys.start, xs.stop - xs.start) > speck
        return keep[labels]


def _disc(r: int) -> np.ndarray:
    y, x = np.ogrid[-r:r + 1, -r:r + 1]
    return x * x + y * y <= r * r + 1


def heights(ground: GroundLayers) -> np.ndarray:
    """The ground's height at the pixels' centres (the edge's where the terrain has none)."""
    x0, y0 = ground.origin
    at = (np.arange(SIDE) + 0.5) * PIXEL
    x, y = np.meshgrid(x0 + at, y0 + at)
    z = ground.terrain.height_at(x, y)
    if np.isnan(z).any():
        near = ndimage.distance_transform_edt(np.isnan(z), return_distances=False, return_indices=True)
        z = z[tuple(near)]
    return z


def steepness(ground: GroundLayers) -> np.ndarray:
    """Rise over run at each pixel."""
    return np.hypot(*np.gradient(heights(ground), PIXEL))


class Monsters:
    """Where the server puts monsters (``data/spawns``): fixed points, and crowds spread over a territory."""

    def __init__(self, spawns: Path, npcs: Path):
        kinds = {n.get("id") for f in npcs.rglob("*.xml") for n in ET.parse(f).getroot().iter("npc")
                 if n.get("type") == "Monster"}
        self.points: list[tuple[float, float, float]] = []
        #: (outline, lowest, highest, how many)
        self.crowds: list[tuple[np.ndarray, float, float, int]] = []
        for f in sorted(spawns.rglob("*.xml")):
            root = ET.parse(f).getroot()
            if root.get("enabled", "true").lower() == "false":
                continue
            for spawn in root.iter("spawn"):
                self._add(spawn, kinds)

    def _add(self, spawn: ET.Element, kinds: set[str]) -> None:
        npcs = [n for n in spawn.iter("npc") if n.get("id") in kinds]
        self.points += [(float(n.get("x")), float(n.get("y")), float(n.get("z"))) for n in npcs if n.get("x")]
        crowd = sum(int(n.get("count", 1)) for n in npcs if not n.get("x"))
        lands = [t for t in spawn.iter("territory") if len(t.findall("node")) > 2]
        for t in lands if crowd else ():
            outline = np.array([(float(n.get("x")), float(n.get("y"))) for n in t.findall("node")])
            self.crowds.append((outline, float(t.get("minZ")), float(t.get("maxZ")), max(crowd // len(lands), 1)))

    def wild(self, origin: tuple[int, int], level: np.ndarray) -> np.ndarray:
        """WILD_SIDE x WILD_SIDE uint8 of the region at ``origin``; ``level``: the ground's height at those pixels."""
        unit = SIDE * PIXEL / WILD_SIDE
        pad = 8  # the neighbours' monsters reach over the border
        n = WILD_SIDE + 2 * pad
        thick = np.zeros((n, n))
        z = np.pad(level, pad, mode="edge")
        x0, y0 = origin[0] - pad * unit, origin[1] - pad * unit
        for x, y, h in self.points:
            i, j = int((y - y0) // unit), int((x - x0) // unit)
            if 0 <= i < n and 0 <= j < n and abs(z[i, j] - h) < OFF_GROUND:
                thick[i, j] += 1
        px, py = np.meshgrid(x0 + (np.arange(n) + 0.5) * unit, y0 + (np.arange(n) + 0.5) * unit)
        for outline, low, high, count in self.crowds:
            if outline[:, 0].max() < x0 or outline[:, 0].min() > x0 + n * unit \
                    or outline[:, 1].max() < y0 or outline[:, 1].min() > y0 + n * unit:
                continue
            area = _area(outline) / unit ** 2
            inside = _inside(outline, px, py) & (z > low - OFF_GROUND) & (z < high + OFF_GROUND)
            thick[inside] += count / max(area, 1.0)
        # a monster is felt in a disc around its place; so many in a square of THICK make it full
        r = AROUND / unit
        near = ndimage.gaussian_filter(thick, r / 1.5) * (THICK / unit) ** 2
        return np.round(np.clip(near, 0, 1)[pad:-pad, pad:-pad] * 255).astype(np.uint8)


def _area(p: np.ndarray) -> float:
    x, y = p[:, 0], p[:, 1]
    return abs(float(x @ np.roll(y, -1) - y @ np.roll(x, -1))) / 2


def _inside(outline: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    inside = np.zeros(x.shape, bool)
    for (ax, ay), (bx, by) in zip(outline, np.roll(outline, -1, 0)):
        if ay != by:
            inside ^= ((ay > y) != (by > y)) & (x < ax + (y - ay) * (bx - ax) / (by - ay))
    return inside


def regions(client: Path) -> list[str]:
    """The maps of the client with ground textures of their own (the rest is sea)."""
    own = {f.stem.lower()[2:] for f in (client / "textures").glob("[tT]_[0-9][0-9]_[0-9][0-9].utx")
           if f.stat().st_size > 400_000}
    return sorted(r for r in own if (client / "maps" / f"{r}.unr").exists())


def _build_one(job: tuple[str, Path, RoadRules, Monsters]) -> tuple[str, dict[str, np.ndarray] | None]:
    region, client, rules, monsters = job
    ground = GroundLayers.read(region, client)
    if ground is None or ground.terrain is None:
        return region, None
    z = heights(ground)
    level = z.reshape(LEVEL_SIDE, SIDE // LEVEL_SIDE, LEVEL_SIDE, -1).mean((1, 3))
    mid = z.reshape(WILD_SIDE, SIDE // WILD_SIDE, WILD_SIDE, -1).mean((1, 3))
    road = RoadMask(rules).of(region, ground)
    return region, {"road": np.packbits(road, axis=1), "wild": monsters.wild(ground.origin, mid),
                    "level": np.round(level).astype(np.int16)}


def build(client: Path, spawns: Path, npcs: Path, only: list[str] | None, out: Path) -> None:
    """Write the table; with ``only`` the other regions of the old one stay."""
    from multiprocessing import Pool  # noqa: PLC0415

    monsters, rules = Monsters(spawns, npcs), RoadRules.load()
    arrays: dict[str, np.ndarray] = dict(np.load(out)) if only and out.exists() else {}
    jobs = [(r, client, rules, monsters) for r in only or regions(client)]
    with Pool(4) as pool:
        for region, got in pool.imap(_build_one, jobs):
            for name, array in (got or {}).items():
                arrays[f"{region}_{name}"] = array
            print(region, "no terrain" if got is None else
                  f"road {np.unpackbits(got['road']).mean():.1%} wild {got['wild'].mean() / 255:.1%}", flush=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "wb") as f:
        np.savez_compressed(f, **arrays)
    print(f"{len(arrays) // 3} region(s), {out.stat().st_size / 1e6:.2f} MB: {out}")


def picture(region: str, client: Path, table: dict[str, np.ndarray]):
    """The region seen from above: slopes grey-brown, roads yellow, monsters red."""
    from PIL import Image  # noqa: PLC0415

    ground = GroundLayers.read(region, client)
    steep = np.clip(steepness(ground), 0, 1.5) / 1.5
    rgb = np.stack([60 + steep * 120, 80 + steep * 60, 55 + steep * 60], -1)
    wild = np.asarray(Image.fromarray(table[f"{region}_wild"]).resize((SIDE, SIDE), Image.BILINEAR)) / 255
    rgb = rgb * (1 - 0.55 * wild[..., None]) + np.array([210, 50, 50]) * 0.55 * wild[..., None]
    rgb[np.unpackbits(table[f"{region}_road"], axis=1).astype(bool)] = (245, 210, 120)
    return Image.fromarray(rgb.astype(np.uint8))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=("build", "pictures"))
    p.add_argument("folder", nargs="?", type=Path, help="pictures: where to")
    p.add_argument("--client", type=Path, default=CLIENT)
    p.add_argument("--spawns", type=Path, default=GAME / "spawns")
    p.add_argument("--npcs", type=Path, default=GAME / "stats" / "npcs")
    p.add_argument("--table", type=Path, default=OUT)
    p.add_argument("-r", "--regions", nargs="*")
    a = p.parse_args()
    if a.what == "build":
        build(a.client, a.spawns, a.npcs, a.regions, a.table)
        return
    table = np.load(a.table)
    a.folder.mkdir(parents=True, exist_ok=True)
    for r in a.regions or sorted({k.rsplit("_", 1)[0] for k in table.files}):
        picture(r, a.client, table).save(a.folder / f"{r}.png")


if __name__ == "__main__":
    main()

"""
What the client paints on the ground of a map region: the texture layers of its terrain.

A ``TerrainInfo`` holds up to 32 layers, each a tiled texture and an alpha map (1024 x 1024 for the region's 32768 units,
rows = y, cols = x). They are painted one over the other, so a layer shows through only where the later ones are
transparent: :meth:`GroundLayers.visible` says how much of each is seen.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import unreal
from .scene import CLIENT

#: pixels of a region along an axis, and the world units of one
SIDE = 1024
PIXEL = 32
#: texture formats of the client (``ETextureFormat``)
P8, DXT1, RGBA8, DXT3, DXT5 = 0, 3, 5, 7, 8


@dataclass
class Layer:
    """One painted layer: the texture's name (lower case, ``package.name``) and its alpha (SIDE x SIDE, 0-1)."""

    texture: str
    alpha: np.ndarray


def decode(fmt: int, width: int, height: int, raw: bytes) -> np.ndarray:
    """The pixels (height, width, 4) of a texture's first mip."""
    from PIL import Image  # noqa: PLC0415 - an offline tool's need, not the agent's

    if fmt in (DXT1, DXT3, DXT5):
        kind = {DXT1: 1, DXT3: 2, DXT5: 3}[fmt]
        return np.array(Image.frombytes("RGBA", (width, height), raw, "bcn", kind))
    if fmt == RGBA8:
        return np.frombuffer(raw, np.uint8, width * height * 4).reshape(height, width, 4)[:, :, [2, 1, 0, 3]]
    if fmt == P8:  # an alpha map: the palette is a grey ramp
        grey = np.frombuffer(raw, np.uint8, width * height).reshape(height, width)
        return np.stack([grey] * 4, -1)
    raise ValueError(f"texture format {fmt} is not known")


@lru_cache(maxsize=4)
def _files(folder: Path) -> dict[str, Path]:
    return {f.stem.lower(): f for f in folder.glob("*.[uU][tT][xX]")}


@lru_cache(maxsize=24)
def _package(path: Path) -> unreal.Package:
    return unreal.Package.open(path)


def texture(path: str, client: Path = CLIENT) -> np.ndarray | None:
    """The pixels of ``Package.Group.Name``; ``None`` when the client has no such package or texture."""
    names = path.split(".")
    file = _files(client / "textures").get(names[0].lower())
    if file is None:
        return None
    p = _package(file)
    e = next((x for x in p.exports if x.cls == "Texture" and x.name.lower() == names[-1].lower()), None)
    return decode(*unreal.texture_mip0(p, e)) if e is not None else None


class GroundLayers:
    """The painted layers of a region, the lowest first."""

    def __init__(self, layers: list[Layer], origin: tuple[int, int], terrain: unreal.Terrain | None = None):
        self.layers = layers
        #: world x, y of the region's corner
        self.origin = origin
        self.terrain = terrain

    @classmethod
    def read(cls, region: str, client: Path = CLIENT) -> "GroundLayers | None":
        """The layers of map ``region`` (``19_21``); ``None`` for a map without a terrain."""
        p = unreal.Package.open(client / "maps" / f"{region}.unr")
        info = next((e for e in p.exports if e.cls == "TerrainInfo"), None)
        if info is None:
            return None
        props, _ = p.export_properties(info)
        numbered = sorted((v.array_index, v) for k, v in props.items() if k.split("[")[0] == "Layers")
        layers = []
        for _, prop in numbered:
            s = unreal.struct_properties(p, prop.raw)
            if "Texture" not in s or not unreal.as_object(s["Texture"]):
                continue
            name = p.object_path(unreal.as_object(s["Texture"]))
            alpha = texture(p.object_path(unreal.as_object(s["AlphaMap"])), client) if "AlphaMap" in s else None
            if alpha is None and layers:
                continue  # without its mask nobody knows where it lies; the first one covers everything
            parts = name.lower().split(".")
            layers.append(Layer(f"{parts[0]}.{parts[-1]}", _fit(alpha)))
        rx, ry = map(int, region.split("_"))
        return cls(layers, ((rx - 20) * SIDE * PIXEL, (ry - 18) * SIDE * PIXEL),
                   unreal.terrain(p, client / "textures"))

    def visible(self) -> dict[str, np.ndarray]:
        """How much (0-1) of every texture is seen at each pixel; layers with the same texture add up."""
        out: dict[str, np.ndarray] = {}
        left = np.ones((SIDE, SIDE), np.float32)
        for layer in reversed(self.layers):
            seen = left * layer.alpha
            out[layer.texture] = out.get(layer.texture, 0) + seen
            left = left - seen
        return out


def _fit(alpha: np.ndarray | None) -> np.ndarray:
    from PIL import Image  # noqa: PLC0415

    if alpha is None:
        return np.ones((SIDE, SIDE), np.float32)
    grey = Image.fromarray(np.ascontiguousarray(alpha[:, :, 3]))
    if grey.size != (SIDE, SIDE):
        grey = grey.resize((SIDE, SIDE), Image.BILINEAR)
    return np.asarray(grey, np.float32) / 255

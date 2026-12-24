"""
How far the leader of a party goes for the next monster in a dungeon: counted on foot from the healer, not in a straight
line - the monster 1400 behind two walls stands in another room, which may be another party's.

Only in the catacombs and necropolises: elsewhere the ground is no one's room.
"""

from __future__ import annotations

from types import SimpleNamespace

from ..knowledge import Point
from ..localmap import LocalMap

#: how far on foot (tuning ``pull_way``): a room is up to 1440 long, the next one begins 900 from the middle of one
PULL_WAY = 1000.0
#: where the monsters of each stand (x, x, y, y, z, z), from the datapack (tests/test_near.py checks it); the walls lie
#: this much farther out
DUNGEONS = {
    "CatacombOfDarkOmens": (-19420, -8404, 13160, 24136, -4944, -4728),
    "CatacombOfTheApostate": (-20536, -9512, -251089, -240160, -8205, -8026),
    "CatacombOfTheBranded": (46264, 57202, 169978, 180934, -5022, -4842),
    "CatacombOfTheForbiddenPath": (12645, 23661, -248894, -243522, -9616, -9412),
    "CatacombOfTheHeretic": (-53176, -42216, -250586, -239619, -7953, -7770),
    "CatacombOfTheWitch": (140432, 151400, 79313, 90309, -5476, -5264),
    "NecropolisOfDevotion": (-52257, -41307, 78774, 89722, -4789, -4621),
    "NecropolisOfMartyrdom": (118332, 129251, 132449, 137766, -4876, -4660),
    "NecropolisOfSacrifice": (-52220, -41175, 209793, 220736, -5132, -4922),
    "NecropolisOfTheDisciples": (172299, 183340, -17960, -6932, -4940, -4712),
    "NecropolisOfThePatriots": (-21693, -10770, 77059, 88001, -5214, -5009),
    "NecropolisOfThePilgrims": (44919, 55887, 112901, 123864, -5455, -5274),
    "NecropolisOfTheSaints": (83104, 94051, 208836, 219860, -5484, -5268),
    "NecropolisOfWorship": (111283, 122227, 173648, 184698, -5480, -5269),
}
EDGE, EDGE_Z = 800, 300


def dungeon_at(x: float, y: float, z: float) -> str | None:
    """The catacomb or necropolis a place lies in."""
    for name, (x0, x1, y0, y1, z0, z1) in DUNGEONS.items():
        if x0 - EDGE <= x <= x1 + EDGE and y0 - EDGE <= y <= y1 + EDGE and z0 - EDGE_Z <= z <= z1 + EDGE_Z:
            return name
    return None


class Near:
    """The ground around the healer of one party play."""

    def __init__(self, play):
        self.play = play
        self._map: LocalMap | None = None
        self._radius = 0.0

    def limited(self, home: Point) -> bool:
        """Whether the healer at ``home`` is in a dungeon: the pulls keep to :meth:`within` then."""
        ground = getattr(self.play.fighter.approach, "map", None)
        if ground is None or dungeon_at(home.x, home.y, home.z) is None:
            return False
        if self._map is None or self._map.geomap is not ground.geomap or self._radius != self.limit:
            self._radius = self.limit
            self._map = LocalMap(SimpleNamespace(position=(0, 0, 0)), ground.geomap, self._radius + 100.0)
        self._map.session.position = (home.x, home.y, home.z)
        return True

    @property
    def limit(self) -> float:
        return self.play.tuning.get("pull_way", PULL_WAY)

    def within(self, spot: Point) -> bool:
        """Whether a place is near enough to the healer on foot (after :meth:`limited`)."""
        way = self._map.length_to(spot)
        return way is not None and way <= self.limit

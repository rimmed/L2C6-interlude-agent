"""
The market spots of the towns (:data:`MARKETS`): where stores stand and players walk by, and the town a chat line means.
A character sells in the nearest one; two who agreed on a deal in the chat meet in the one the ad named, at the
landmark (:data:`LANDMARKS`) the seller names there: a town is thousands of units wide, and nobody sees across it.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from ..knowledge import Point

#: Gludin: the square west of the lottery seller. The others: squares where the server puts who comes back to life in
#: the town (``mapregion/*_castle_town.xml``); stores were not tried there yet
MARKETS: dict[str, Point] = {
    "Gludin": Point(-81000, 150000, -3040),
    "Gludio": Point(-14288, 122752, -3112),
    "Dion": Point(18717, 145711, -3097),
    "Giran": Point(82480, 149087, -3464),
    "Hunters Village": Point(116704, 75695, -2728),
    "Aden": Point(146819, 28063, -2252),
    "Goddard": Point(147680, -56928, -2779),
    "Rune": Point(43792, -48928, -800),
}
#: the markets of the levels from forty on. 2026-12-28 a hundred agents of level 40-76 bought 38 of their 63 loads of shots
#: at the merchants of Hunters Village, Aden, Goddard and Rune, where no player sold any
FAR_MARKETS = ("Hunters Village", "Aden", "Goddard", "Rune")
#: a market farther than this is not in reach on foot
REACH = 20000.0
#: the towns as players write them, on the skeleton of a line
WORDS = {"Gludin": r"\bh?gludin\w*|\bhludin\w*", "Gludio": r"\bgludi?o\w*|\bhludio\w*", "Dion": r"\bdion\w*",
         "Giran": r"\bgiran\w*|\bhiran\w*",
         # as a skeleton; "аден" alone, "адени" is the money
         "Hunters Village": r"\bhunters? vil\w*|\bhanters?\b|\bhv\b", "Aden": r"\baden\b|\badentovn\b",
         "Goddard": r"\bgodard\w*|\bhodard\w*", "Rune": r"\brune (?:town|tovn)\b|\brune$|\bruni?$"}
#: the same on the line as it was typed
TOWN_WORDS = {"Gludin": r"\bgludin|\bглудін|\bглудин", "Gludio": r"\bgludio|\bглудіо", "Dion": r"\bdion|\bдіон|\bдьон|\bдион",
              "Giran": r"\bgiran|\bгіран", "Hunters Village": r"\bhunters?'? vil|\bхантерс|\bhv\b",
              "Aden": r"\baden\b|\bаден\b|\bадені\b", "Goddard": r"\bgoddard|\bгодд?ард",
              "Rune": r"\brune\b|\bрун[аіу]?\b"}


@dataclass(frozen=True)
class Landmark:
    """An NPC of a market town everybody finds: ``kind`` is ``gatekeeper``, ``warehouse`` or ``merchant``."""

    town: str
    kind: str
    npc: str
    spot: Point

    @property
    def beside(self) -> str:
        """As a player says it: "біля гк", "біля складу, Randolf", "біля торговця Asha"."""
        return {"gatekeeper": "біля гк", "warehouse": f"біля складу, {self.npc}"}.get(self.kind, f"біля торговця {self.npc}")


#: one of each kind in a town, the one nearest to its market (``l2jc6_spawns.parquet``)
LANDMARKS = (
    Landmark("Gludin", "gatekeeper", "Richlin", Point(-80752, 149776, -3044)),
    Landmark("Gludin", "warehouse", "Norman", Point(-81857, 153545, -3171)),
    Landmark("Gludin", "merchant", "Asha", Point(-81266, 152076, -3125)),
    Landmark("Gludio", "gatekeeper", "Bella", Point(-12736, 122816, -3114)),
    Landmark("Gludio", "warehouse", "Ballin", Point(-13049, 124737, -3118)),
    Landmark("Gludio", "merchant", "Simplon", Point(-15132, 123282, -3107)),
    Landmark("Dion", "gatekeeper", "Trisha", Point(15631, 142885, -2704)),
    Landmark("Dion", "warehouse", "Aldo", Point(20777, 144971, -3068)),
    Landmark("Dion", "merchant", "Lara", Point(19223, 146228, -3069)),
    Landmark("Giran", "gatekeeper", "Clarissa", Point(83396, 147904, -3404)),
    Landmark("Giran", "warehouse", "Randolf", Point(82405, 149905, -3520)),
    Landmark("Giran", "merchant", "Groot", Point(83305, 150521, -3514)),
    Landmark("Hunters Village", "gatekeeper", "Esmeralda", Point(117129, 76917, -2689)),
    Landmark("Hunters Village", "warehouse", "Silva", Point(115435, 76541, -2649)),
    Landmark("Hunters Village", "merchant", "Hally", Point(116646, 74820, -2581)),
    Landmark("Aden", "gatekeeper", "Elisa", Point(146737, 25807, -2013)),
    Landmark("Aden", "warehouse", "Romp", Point(148859, 27258, -2216)),
    Landmark("Aden", "merchant", "Holly", Point(146054, 27988, -2250)),
    Landmark("Goddard", "gatekeeper", "Tatiana", Point(147966, -55228, -2728)),
    Landmark("Goddard", "warehouse", "Lietta", Point(146440, -57500, -2965)),
    Landmark("Goddard", "merchant", "Liesel", Point(149312, -57360, -2966)),
    Landmark("Rune", "gatekeeper", "Ilyana", Point(43824, -47664, -800)),
    Landmark("Rune", "warehouse", "Daisy", Point(43556, -48640, -800)),
    Landmark("Rune", "merchant", "Alisha", Point(44620, -47620, -800)),
)
#: farther than this from its market spot a character is not in the town any more
TOWN_REACH = 6500.0
#: this near a landmark a character stands "beside" it
BESIDE = 500.0
#: the landmarks as players write them
KIND_WORDS = {"gatekeeper": r"\bгк\b|\bgk\b|gatekeeper|гейткіпер|\bгейт|телепорт",
              "warehouse": r"\bсклад(?:у|і|ом)?\b|\bвх\b|\bwh\b|warehouse",
              "merchant": r"крамар|крамниц|магазин|торговц|торгаш"}


def landmarks_near(x: float, y: float) -> list[Landmark]:
    """The landmarks of the town the place lies in, nearest first; ``[]``: it lies in none."""
    town, _, distance = nearest_market(x, y)
    if distance > TOWN_REACH:
        return []
    return sorted((m for m in LANDMARKS if m.town == town), key=lambda m: math.hypot(m.spot.x - x, m.spot.y - y))


def landmark_for(town: str, x: float, y: float) -> Landmark | None:
    """Where one at ``x, y`` meets others in ``town``: the nearest landmark there, the gatekeeper for who comes from away."""
    return next(iter(landmarks_near(x, y) if nearest_market(x, y)[0] == town else ()), None) \
        or next((m for m in LANDMARKS if m.town == town and m.kind == "gatekeeper"), None)


def beside(x: float, y: float) -> Landmark | None:
    """The landmark one at ``x, y`` stands beside."""
    return next((m for m in landmarks_near(x, y) if math.hypot(m.spot.x - x, m.spot.y - y) <= BESIDE), None)


def landmark_in(text: str, town: str = "") -> Landmark | None:
    """The landmark a line names, by the NPC or by its kind in ``town`` (the line's own town goes first)."""
    low = text.lower()
    for m in LANDMARKS:
        if re.search(rf"\b{m.npc.lower()}\b", low):
            return m
    town = next((t for t, p in TOWN_WORDS.items() if re.search(p, low)), town)
    return next((m for m in LANDMARKS if m.town == town and re.search(KIND_WORDS[m.kind], low)), None)


#: where the server lets nobody open a store (``zones/custom_no_store.xml``; x and y of two corners), those near a market.
#: 2027-01-01 it refused 296 stores in three hours, nearly all in Giran
NO_STORE = ((81446, 143530, 81635, 147720), (77080, 148525, 81780, 148720), (81435, 149530, 81640, 152920), (80930, 147680, 82940, 147875),
            (80930, 147680, 81115, 149540), (80925, 149340, 82940, 149535), (82735, 147000, 84320, 149780), (81985, 147450, 82205, 147710),
            (81865, 149530, 82030, 149680), (81205, 149520, 81510, 149830), (83743, 147964, 85810, 149247),
            (146841, 26541, 148071, 27425), (147222, 27368, 147703, 27805))


#: the server refuses a few steps beside them as well
NO_STORE_MARGIN = 40


def no_store_zone(x: float, y: float) -> bool:
    """Whether the server lets nobody open a store at (x, y)."""
    m = NO_STORE_MARGIN
    return any(x0 - m <= x <= x1 + m and y0 - m <= y <= y1 + m for x0, y0, x1, y1 in NO_STORE)


def nearest_market(x: float, y: float) -> tuple[str, Point, float]:
    """The name, the spot and the distance of the nearest market."""
    name = min(MARKETS, key=lambda n: math.hypot(MARKETS[n].x - x, MARKETS[n].y - y))
    spot = MARKETS[name]
    return name, spot, math.hypot(spot.x - x, spot.y - y)


def town_in(skeleton: str) -> str:
    """The market town a line (its skeleton) names, ``""``: none."""
    return next((town for town, p in WORDS.items() if re.search(p, skeleton)), "")

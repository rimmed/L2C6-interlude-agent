"""
The market spots of the towns (:data:`MARKETS`): where stores stand and players walk by, and the town a chat line means.
A character sells in the nearest one; two who agreed on a deal in the chat meet in the one the ad named.
"""

from __future__ import annotations

import math
import re

from ..knowledge import Point

#: Gludin: the square west of the lottery seller. The others: squares where the server puts who comes back to life in
#: the town (``mapregion/*_castle_town.xml``); stores were not tried there yet
MARKETS: dict[str, Point] = {
    "Gludin": Point(-81000, 150000, -3040),
    "Gludio": Point(-14288, 122752, -3112),
    "Dion": Point(18717, 145711, -3097),
    "Giran": Point(82480, 149087, -3464),
}
#: a market farther than this is not in reach on foot
REACH = 20000.0
#: the towns as players write them, on the skeleton of a line
WORDS = {"Gludin": r"\bh?gludin\w*|\bhludin\w*", "Gludio": r"\bgludi?o\w*|\bhludio\w*", "Dion": r"\bdion\w*",
         "Giran": r"\bgiran\w*|\bhiran\w*"}


def nearest_market(x: float, y: float) -> tuple[str, Point, float]:
    """The name, the spot and the distance of the nearest market."""
    name = min(MARKETS, key=lambda n: math.hypot(MARKETS[n].x - x, MARKETS[n].y - y))
    spot = MARKETS[name]
    return name, spot, math.hypot(spot.x - x, spot.y - y)


def town_in(skeleton: str) -> str:
    """The market town a line (its skeleton) names, ``""``: none."""
    return next((town for town, p in WORDS.items() if re.search(p, skeleton)), "")

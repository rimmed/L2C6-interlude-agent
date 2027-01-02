"""
The named hunting places: where a party of a level goes, by the names the gatekeepers give ("Ruins of Agony"), which is
what players write in the chat. A place's spot is its largest group of fitting monsters on the surface, away from
aggressive monsters far above the level.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ..density import PACK, fits, most_tough
from .tables import KbTables

#: monsters of a place from this far below the level to this far above it
BELOW, ABOVE = 3, 2
#: a spawn farther than this from every named place belongs to none
PLACE_REACH = 12000.0
#: fewer monsters than this are no place for a party
LEAST = 12
#: spawns on the surface are named for their map square ("21_21"); those of the dungeons under it are not
SURFACE = r"^[0-9]+_[0-9]+$"
#: many spawns of the fields for high levels have no name (Hot Springs, Blazing Swamp, Varka): with fewer places than
#: this for the level they count too, but none so far over or under the gatekeeper's exit: a tower, a cave
FEW, STEEP = 3, 1500.0
#: spots of a place: when no way leads to the richest one, the next is taken
SPOTS = 3
#: the richest spots of a place that are looked at: those without big packs go first
LOOKED_AT = 12
#: ... and so many more for its edge: a spot for fewer people than the richest one takes, by parties of up to EDGE_MOST
#: with so many monsters around it at least
EDGE_LOOKED_AT, EDGE_MOST, EDGE_CROWD = 40, 9, 3
#: the spots of a place for several parties at once (``spots``): the richest ones, so far from each other, so many at most
APART, MANY = 2500.0, 6
#: a place's crowd: the monsters no more than CROWD_BELOW under the level this near to its spot, on its floor. They
#: help each other and come along: the more there are, the bigger a party has to be
CROWD_REACH, CROWD_FLOOR, CROWD_BELOW = 1500.0, 300.0, 4
#: names of towns (a party meets there, it does not hunt there) and places that killed the test parties
NOT_HUNTING = r"(?i)village|town|castle|harbor|arena|orc barracks|cruma|execution ground"


def hunting_places(tables: KbTables, level: int, limit: int = 12) -> list[dict]:
    """
    ``place``, ``x``, ``y``, ``z``, ``count`` (fitting monsters), ``crowd`` (monsters around the spot),
    ``fierce`` (the aggressive ones of them, or those on the way from the gatekeeper's exit, if they are more) of the
    places for ``level``, the richest first; ``way``: those on the way alone, from ``exit`` (x, y, z) of the gatekeeper; ``pack``: how many
    monsters come at once for one that is hit, at the spot or on the way (``way_pack``: there alone); ``npcs``: npc id (a string) -> how many. 2026-12-26: a
    party of two went to a spot with one aggressive monster around it and died five times among the eight on the way
    there, 9,000 long. ``tough``: how many times the usual HP they have. ``edge``: the same of the spot for the fewest
    people, when the first one takes more of them. 2026-12-28: at levels 76-78 none of the richest spots was for a party of
    five or less, and such parties stood in a town for an hour and more. ``spots``: more of them, :data:`APART` from the
    first and from each other. 2026-12-30: all parties of a level went to the one spot and stood in each other's way.
    """
    t, s, npcs = tables.teleports, tables.spawns, tables.npcs
    named = t[t["name"].notna() & (t["type"] == "NORMAL")].groupby("name", as_index=False)[["x", "y", "z"]].mean()
    if named.empty:
        return []
    fit = npcs[(npcs["type"] == "Monster") & npcs["level"].between(level - BELOW, level + ABOVE)]
    s = s[s["npc_id"].isin(set(fit["id"])) & s["cx"].notna()]
    out, unnamed = [], s.iloc[:0]
    if "spawn_name" in s:
        surface = s["spawn_name"].astype("string").str.match(SURFACE).fillna(False).astype(bool)
        unnamed = s[s["spawn_name"].isna()]
        s = s[surface] if surface.any() else s
    if not s.empty:
        out = _places(tables, s, named, level)
    if len(out) < FEW and len(unnamed):
        known = {p["place"] for p in out}
        out += [p for p in _places(tables, unnamed, named, level, STEEP) if p["place"] not in known]
    out.sort(key=lambda p: (-p["count"], p["place"]))
    return out[:limit]


def way_to(tables: KbTables, spot: tuple[float, float, float], level: int) -> dict:
    """``exit`` of the gatekeepers' network nearest to ``spot``, ``way`` and ``way_pack`` from there as :func:`hunting_places` has them."""
    t = tables.teleports
    t = t[t["name"].notna() & (t["type"] == "NORMAL")]
    if t.empty:
        return {}
    d = np.hypot(t["x"].to_numpy(float) - spot[0], t["y"].to_numpy(float) - spot[1])
    row = t.iloc[int(d.argmin())]
    exit_ = (float(row["x"]), float(row["y"]), float(row["z"]))
    return {"exit": [int(v) for v in exit_], "way": tables.fierce_along(exit_, spot, level),
            "way_pack": tables.pack_along(exit_, spot, level)}


def _places(tables: KbTables, s: pd.DataFrame, named: pd.DataFrame, level: int, steep: float = np.inf) -> list[dict]:
    """The spawns ``s`` by the ``named`` place next to them; ``steep``: as high over or under it at most."""
    x, y = s["cx"].to_numpy(float), s["cy"].to_numpy(float)
    d = np.hypot(x[:, None] - named["x"].to_numpy(float)[None, :], y[:, None] - named["y"].to_numpy(float)[None, :])
    s = s.assign(place=named["name"].to_numpy()[d.argmin(axis=1)], off=d.min(axis=1), n=s["count"].fillna(1).astype(int))
    level_with = (s["cz"].to_numpy(float) - named["z"].to_numpy(float)[d.argmin(axis=1)])
    s = s[(s["off"] <= PLACE_REACH) & (np.abs(level_with) <= steep) & ~s["place"].str.contains(NOT_HUNTING, regex=True)]
    out = []
    exits = {r.name_: (r.x, r.y, r.z) for r in named.rename(columns={"name": "name_"}).itertuples()}
    for name, group in s.groupby("place"):
        total = int(group["n"].sum())
        if total < LEAST:
            continue
        spots = []
        for row in group.sort_values("n", ascending=False).head(EDGE_LOOKED_AT).itertuples():
            if not tables.dangerous(float(row.cx), float(row.cy), level):
                spot = (float(row.cx), float(row.cy), float(row.cz))
                way, way_pack = (f(exits[name], spot, level) for f in (tables.fierce_along, tables.pack_along))
                spots.append({"tough": round(float(tables.tough_at([spot], level)[0]), 1),
                              "x": int(row.cx), "y": int(row.cy), "z": int(row.cz),
                              "crowd": _crowd(tables, row.cx, row.cy, row.cz, level),
                              "fierce": max(tables.fierce_at([spot], level)[0], way), "way": way,
                              "pack": max(tables.packs_at([spot], level)[0], way_pack), "way_pack": way_pack})
        spots, looked = spots[:LOOKED_AT], spots
        spots = sorted(spots, key=lambda p: (max(p["pack"], PACK), max(p["tough"], most_tough(1))))[:SPOTS]
        if spots:
            edge = min((p for p in looked if p["crowd"] >= EDGE_CROWD), key=lambda p: (_least(p, level), -p["crowd"]),
                       default=spots[0])
            out.append({"place": str(name), "count": total, **spots[0], "exit": [int(v) for v in exits[name]],
                        **({"edge": edge} if _least(edge, level) < _least(spots[0], level) else {}),
                        "npcs": {str(i): int(n) for i, n in group.groupby("npc_id")["n"].sum().items()},
                        "others": spots[1:], "spots": _apart(spots[0], looked)})
    return out


def _apart(first: dict, looked: list[dict]) -> list[dict]:
    """Of the spots ``looked`` at, the richest first, those :data:`APART` from ``first`` and from each other."""
    out = [first]
    for spot in looked:
        if len(out) < MANY and all(np.hypot(spot["x"] - o["x"], spot["y"] - o["y"]) >= APART for o in out):
            out.append(spot)
    return out[1:]


def _least(spot: dict, level: int) -> int:
    """The smallest party of ``level`` that ``spot`` is one for."""
    return next((n for n in range(1, EDGE_MOST + 1) if fits(spot, n, level)), EDGE_MOST + 1)


def _crowd(tables: KbTables, x: float, y: float, z: float, level: int) -> int:
    """How many monsters of the level (or little under it, or above it) live around (x, y, z)."""
    return tables.monsters_near(x, y, z, level - CROWD_BELOW, CROWD_REACH, CROWD_FLOOR)

"""What the numbers of the game are called, and where a point of the world is. Made by :mod:`.build_reference`."""

from __future__ import annotations

import gzip
import json
import math
from pathlib import Path
from typing import Any

#: the places of the paperdoll (``Inventory.PAPERDOLL_*`` of the server)
SLOTS = {0: "under", 1: "lear", 2: "rear", 3: "neck", 4: "lfinger", 5: "rfinger", 6: "head", 7: "rhand", 8: "lhand", 9: "gloves",
         10: "chest", 11: "legs", 12: "feet", 13: "cloak", 14: "face", 15: "hair", 16: "hair2"}
RACES = {0: "Human", 1: "Elf", 2: "Dark Elf", 3: "Orc", 4: "Dwarf"}
#: what a clan member may call itself (``ClanMember.calculatePledgeClass``)
RANKS = ("Vagabond", "Vassal", "Heir", "Knight", "Elder", "Baron", "Viscount", "Count", "Marquis")
UNITS = {-1: "Академія", 0: "Основний склад", 100: "Королівська гвардія 1", 200: "Королівська гвардія 2", 1001: "Лицарський орден 1",
         1002: "Лицарський орден 2", 2001: "Лицарський орден 3", 2002: "Лицарський орден 4"}
#: farther from every known place than this nothing better can be said than the nearest town
GROUND_RADIUS, GROUND_HEIGHT = 12000, 3000


def rank(clan_level: int, leader: bool, unit: int, leads: int = 0) -> int:
    """The rank in the clan as the server counts it. ``leads``: the unit of the clan the character leads, 0 for none."""
    if clan_level < 4:
        return 0
    if clan_level == 4:
        return 3 if leader else 0
    if clan_level == 5:
        return 4 if leader else 2
    royal, knight = (100, 200), (1001, 1002, 2001, 2002)
    step = min(clan_level, 8) - 6  # level 6, 7, 8
    if unit == -1:
        return 1
    if unit in royal:
        return 2 + step
    if unit in knight:
        return 1 + step if step else 0
    if leader:
        return (5, 7, 8)[step]
    if leads in royal:
        return (4, 6, 7)[step]
    if leads in knight and step:
        return (5, 6)[step - 1]
    return (3, 4, 5)[step]


def _inside(x: int, y: int, corners: list) -> bool:
    inside, (px, py) = False, corners[-1]
    for cx, cy in corners:
        if (cy > y) != (py > y) and x < (px - cx) * (y - cy) / (py - cy) + cx:
            inside = not inside
        px, py = cx, cy
    return inside


class Names:
    def __init__(self, reference: dict[str, Any]):
        def numbered(key: str) -> dict[int, Any]:
            return {int(k): v for k, v in reference.get(key, {}).items()}

        self.items, self.skills, self.classes = numbered("items"), numbered("skills"), numbered("classes")
        self.recipes, self.dyes, self.quests = numbered("recipes"), numbered("dyes"), numbered("quests")
        #: raid bosses and the great ones: name, level
        self.bosses: dict[int, list] = numbered("bosses")
        self.experience: list[int] = reference.get("experience", [])
        self.sets: list[dict] = reference.get("sets", [])
        self.grounds: list[list] = reference.get("grounds", [])
        self.zones = [(z, min(c[0] for c in z["corners"]), max(c[0] for c in z["corners"]), min(c[1] for c in z["corners"]),
                       max(c[1] for c in z["corners"])) for z in reference.get("zones", [])]
        self.towns = [(z["name"], (x1 + x2) // 2, (y1 + y2) // 2) for z, x1, x2, y1, y2 in self.zones if z["kind"] == "town"]

    @classmethod
    def load(cls, data: Path) -> Names:
        return cls(json.loads(gzip.decompress((data / "reference.json.gz").read_bytes())))

    def item(self, number: int) -> dict:
        known = self.items.get(number, {})
        return {"item": number, "name": known.get("name", f"Предмет {number}"),
                **{k: known[k] for k in ("icon", "grade", "kind", "what", "slot", "quest", "weight") if k in known}}

    def skill(self, number: int) -> dict:
        known = self.skills.get(number, {})
        return {"skill": number, "name": known.get("name", f"Скіл {number}"),
                **{k: known[k] for k in ("icon", "passive", "levels") if k in known}}

    def good(self, kind: str, number: int) -> dict:
        """What stands on the list of a store: a thing, a recipe or a buff."""
        if kind == "craft":
            return {**self.item(self.recipes.get(number, [0])[0]), "recipe": number}
        return self.skill(number) if kind == "buffs" else self.item(number)

    def class_name(self, number: int | None) -> str:
        return "" if number is None else self.classes.get(number, {}).get("name", f"Клас {number}")

    def tier(self, number: int) -> int:
        """How many times the class was changed. (The datapack has a few wrong parents; the numbers from 88 on are the third.)"""
        if number >= 88:
            return 3
        n, known = 0, self.classes.get(number, {})
        while "parent" in known and n < 2:
            n, known = n + 1, self.classes.get(known["parent"], {})
        return n

    def level_share(self, level: int, exp: int) -> float | None:
        """How much of the level is done, 0 to 100."""
        if not 1 <= level < len(self.experience):
            return None
        low, high = self.experience[level - 1], self.experience[level]
        return round(min(max((exp - low) / (high - low), 0.0), 1.0) * 100, 2) if high > low else None

    def whole_set(self, worn: set[int]) -> bool:
        """Whether an armour set is complete (the shield is an extra)."""
        return any(all(worn & set(ids) for part, ids in s.items() if part != "shield") for s in self.sets if "chest" in s)

    def place(self, x: int, y: int, z: int) -> dict:
        """``name``, whether it is only ``near`` it, the nearest ``town``, and ``peace`` where nobody fights."""
        town, peace = "", False
        for zone, x1, x2, y1, y2 in self.zones:
            if x1 <= x <= x2 and y1 <= y <= y2 and zone["low"] - 200 <= z <= zone["high"] + 200 and _inside(x, y, zone["corners"]):
                peace = True
                town = town or zone["name"]
        nearest = min(self.towns, key=lambda t: math.hypot(t[1] - x, t[2] - y), default=("", 0, 0))[0]
        if town:
            return {"name": town, "near": False, "town": town, "peace": peace}
        close = [(math.hypot(g[1] - x, g[2] - y), g[0]) for g in self.grounds if abs(g[3] - z) <= GROUND_HEIGHT]
        best = min(close, default=None)
        if best and best[0] <= GROUND_RADIUS:
            return {"name": best[1], "near": best[0] > 2500, "town": nearest, "peace": peace}
        return {"name": nearest, "near": True, "town": nearest, "peace": peace}

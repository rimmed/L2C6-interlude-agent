"""
The table of the pets for ``l2_agent.pets``: what calls each of them, what it eats, which share of its owner's experience it
takes, what it can do and how it grows. Read from the server's datapack and kept by the knowledge service
(``l2_agent/kbservice/pets.json``).

    python -m geo.pets
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from functools import cache
from pathlib import Path

from .dungeons import DATA

OUT = Path(__file__).resolve().parents[1] / "l2_agent/kbservice/pets.json"
#: the actions that order a pet's skill (``RequestActionUse.java``): name of the skill in the template -> (action, on its owner's side)
SKILLS = {"PhysicalSpecial": (1003, False), "Buff": (1004, True), "DDMagic": (1005, False), "Heal": (1006, True)}
#: a pet grows up to this level
HIGHEST = 80
#: what a level tells: the experience it begins with, the percent of the experience its owner keeps, the food it holds, what it eats
#: in ten seconds at rest and in a fight, its numbers without gear, how fast its rider is (0: nobody rides it)
COLUMNS = ("exp", "owner_keeps", "holds", "eats", "eats_fighting", "hp", "p_atk", "p_def", "m_atk", "m_def", "ride")
SETS = ("exp", "get_exp_type", "max_meal", "consume_meal_in_normal", "consume_meal_in_battle", "org_hp", "org_pattack", "org_pdefend",
        "org_mattack", "org_mdefend")


@cache
def _tree(path: Path) -> ET.Element:
    return ET.parse(path).getroot()


def _entry(folder: str, tag: str, number: int) -> ET.Element:
    """The entry of a skill, an item or an npc: a file holds a hundred of them."""
    low = number // 100 * 100
    return next(e for e in _tree(DATA / f"stats/{folder}/{low:05d}-{low + 99:05d}.xml").iter(tag) if e.get("id") == str(number))


def _feed(item: int) -> int:
    """How much one piece of a food fills."""
    skill = _entry("items", "item", item).find("skills/skill")
    return int(_entry("skills", "skill", int(skill.get("id"))).findtext(".//feed"))


def _levels(pet: ET.Element, first: int) -> list[list[int]]:
    rows = []
    for stat in pet.iter("stat"):
        if first <= int(stat.get("level")) <= HIGHEST:
            sets = {s.get("name"): s for s in stat.iter("set")}
            ride = sets.get("speed_on_ride")
            rows.append([int(float(sets[name].get("val"))) for name in SETS] + [int(ride.get("run")) if ride is not None else 0])
    return rows


def _kind(pet: ET.Element) -> dict:
    npc_id = int(pet.get("id"))
    template = _entry("npcs", "npc", npc_id)
    sets = {s.get("name"): s.get("val") for s in pet.findall("set")}
    skills = [[int(s.get("id")), *SKILLS[s.get("name")]] for s in template.findall("parameters/skill") if s.get("name") in SKILLS]
    first = int(template.get("level"))
    levels = _levels(pet, 1)
    return {"npc_id": npc_id, "name": template.get("name"), "item": int(pet.get("itemId")), "first_level": first,
            "foods": [int(i) for i in sets["food"].split(";")], "hungry": int(sets["hungry_limit"]), "carries": int(sets["load"]),
            "skills": skills, "mends_owner": template.get("type") == "BabyPet", "rides": any(r[-1] for r in levels), "levels": levels}


def pets() -> dict:
    """Every pet an item calls (a wyvern has none)."""
    found = [p for path in sorted((DATA / "stats/pets").glob("*.xml")) for p in _tree(path).iter("pet") if int(p.get("itemId")) > 0]
    kinds = [_kind(p) for p in found]
    foods = sorted({f for k in kinds for f in k["foods"]})
    return {"columns": list(COLUMNS), "foods": [[f, _feed(f)] for f in foods], "kinds": kinds}


def main() -> None:
    table = pets()
    OUT.write_text(re.sub(r'(\{"npc_id")', r"\n\1", json.dumps(table, separators=(",", ":"))) + "\n")
    print(f"{len(table['kinds'])} pets, {OUT.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()

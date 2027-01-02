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

#: what the parts of a pet are worth by: the slot -> the stat
GEAR = {"rhand": "pAtk", "chest": "pDef"}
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


def _reuse(skill: int) -> int:
    """After how many seconds a skill can be used again."""
    return int(_entry("skills", "skill", skill).findtext("reuseDelay") or 0) // 1000


@cache
def _gear() -> dict[int, list[list[int]]]:
    """Pet -> what it can wear, [item, 1 a weapon or 0 armour, its strength]."""
    groups = {c.get("name"): [int(i.text) for i in c.iter("id")] for c in _tree(DATA / "CategoryData.xml").iter("category")}
    out: dict[int, list[list[int]]] = {}
    for path in sorted((DATA / "stats/items").glob("*.xml")):
        for item in _tree(path).iter("item"):
            sets = {s.get("name"): s.get("val") for s in item.findall("set")}
            who, slot = item.find("conditions/player"), sets.get("bodypart")
            if sets.get("for_npc") != "true" or slot not in GEAR or who is None or not who.get("categoryType"):
                continue
            strength = next(int(float(s.text)) for s in item.iter("stat") if s.get("type") == GEAR[slot])
            for pet in {p for name in who.get("categoryType").split(",") for p in groups.get(name, ())}:
                out.setdefault(pet, []).append([int(item.get("id")), int(slot == "rhand"), strength])
    return out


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
    skills = [[int(s.get("id")), *SKILLS[s.get("name")], _reuse(int(s.get("id")))] for s in template.findall("parameters/skill") if s.get("name") in SKILLS]
    first = int(template.get("level"))
    levels = _levels(pet, 1)
    return {"npc_id": npc_id, "name": template.get("name"), "item": int(pet.get("itemId")), "first_level": first,
            "foods": [int(i) for i in sets["food"].split(";")], "hungry": int(sets["hungry_limit"]), "carries": int(sets["load"]),
            "skills": skills, "gear": _gear().get(npc_id, []), "mends_owner": template.get("type") == "BabyPet", "rides": any(r[-1] for r in levels), "levels": levels}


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

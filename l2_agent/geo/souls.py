"""
The book of the soul crystals for ``l2_agent.soulcrystal``: how a crystal grows and on which monsters, which weapon takes which
crystal and what the special ability (SA) then does, who puts it in and who exchanges crystals. Read from the server's datapack
and kept by the knowledge service (``l2_agent/kbservice/souls.json``).

    python -m geo.souls
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from functools import cache
from pathlib import Path

from .dungeons import DATA

OUT = Path(__file__).resolve().parents[1] / "l2_agent/kbservice/souls.json"
#: the multisells that put an ability in: the smiths of the towns (C and B), the Blacksmith of Mammon (A, then S)
SMITHS, MAMMON, MAMMON_LISTS = "1005", 31126, ("311262510", "311262501")
#: Alexandria's crystals for the crystals of gear
TRADER, TRADER_LIST = 30098, "300984002"
ADENA = 57
#: abnormal type of a skill the ability casts -> what it is to a fight
KINDS = {"STUN": "stun", "ROOT_MAGICALLY": "root", "SILENCE": "silence", "PARALYZE": "paralyze", "SPEED_DOWN": "slow",
         "BLEEDING": "dot", "POISON": "dot"}
COLORS = ("red", "green", "blue")


@cache
def _table(folder: str, tag: str) -> dict[int, ET.Element]:
    return {int(e.get("id")): e for path in sorted((DATA / f"stats/{folder}").glob("*.xml")) for e in ET.parse(path).getroot().iter(tag)}


def _sets(item: ET.Element) -> dict[str, str]:
    return {s.get("name"): s.get("val") for s in item.findall("set")}


class _Skill:
    """A skill at one level: its tables looked up."""

    def __init__(self, skill_id: int, level: int):
        self.at, self.skill = level - 1, _table("skills", "skill")[skill_id]
        self.tables = {t.get("name"): t.text.split() for t in self.skill.iter("table")}

    def value(self, text: str | None) -> str:
        text = (text or "").strip()
        return self.tables[text][self.at] if text.startswith("#") else text

    def tag(self, name: str) -> str:
        return self.value(self.skill.findtext(name))

    def stats(self) -> list[list]:
        """What it changes as long as it is on: [stat, "add" or "mul", value, condition]; "hp60": under 60 % of the HP, "behind"."""
        out = []
        for effect in self.skill.iterfind("effects/effect"):
            for op in effect:
                if op.tag not in ("add", "mul"):
                    continue
                who = op.find("player")
                when = "" if who is None else f"hp{who.get('hp')}" if who.get("hp") else "behind"
                value = float(self.value(op.findtext("value") if who is not None else op.text))
                if value != (0.0 if op.tag == "add" else 1.0):
                    out.append([op.get("stat"), op.tag, value, when])
        return out

    def proc(self, when: str, chance: int) -> dict:
        """What it does when the weapon casts it: ``lands``: the chance to take hold, before level and resistance."""
        kind = KINDS.get(self.tag("abnormalType"), "")
        effect = self.skill.find("effects/effect")
        out = {"when": when, "chance": chance / 100, "lands": float(self.tag("activateRate") or 100) / 100, "seconds": int(self.tag("abnormalTime") or 0)}
        if kind:
            return {**out, "kind": kind, **({"power": float(self.value(effect.findtext("power")))} if kind == "dot" else {})}
        if effect is not None and effect.get("name") in ("HpDrain", "MagicalDamage"):
            return {**out, "kind": "blast", "power": float(self.tag("power"))}
        if self.tag("hpConsume"):
            return {**out, "kind": "cost", "power": float(self.tag("hpConsume"))}
        return {**out, "kind": "curse" if self.tag("isDebuff") == "true" else "blessing", "stats": self.stats()}


def _abilities(item: ET.Element) -> tuple[list, list]:
    stats, procs = [], []
    for s in item.iterfind("skills/skill"):
        if int(s.get("id")) not in _table("skills", "skill"):  # "Light" (3498): the server has no such skill, it does nothing
            continue
        skill, when = _Skill(int(s.get("id")), int(s.get("level"))), s.get("type")
        if when is None:
            stats += skill.stats()
        elif when in ("ON_CRITICAL_SKILL", "ON_MAGIC_SKILL"):
            procs.append(skill.proc("crit" if when == "ON_CRITICAL_SKILL" else "magic", int(s.get("type_chance"))))
    sets = _sets(item)
    if sets.get("reduced_soulshot"):  # "59,7": of a hundred shots 59 cost 7 instead
        chance, shots = map(int, sets["reduced_soulshot"].split(","))
        stats.append(["soulshots", "mul", round(1 - chance / 100 * (1 - shots / max(int(sets["soulshots"]), 1)), 3), ""])
    return stats, procs


def _variants(stages: dict[int, tuple[str, int]]) -> list[dict]:
    items, out = _table("items", "item"), []
    for name in (SMITHS, *MAMMON_LISTS):
        for offer in ET.parse(DATA / f"multisell/{name}.xml").getroot().iter("item"):
            costs = {int(i.get("id")): int(i.get("count")) for i in offer.iter("ingredient")}
            product = int(offer.find("production").get("id"))
            crystal = next(i for i in costs if i in stages)
            weapon = next(i for i in costs if "weapon_type" in _sets(items[i]))
            gems = next(([i, n] for i, n in costs.items() if i not in (weapon, crystal, ADENA)), [0, 0])
            (stats, procs), (plain, _) = _abilities(items[product]), _abilities(items[weapon])
            fewer = [int(_sets(items[i]).get("mp_consume") or 0) for i in (weapon, product)]
            if fewer[1] < fewer[0]:
                stats.append(["bowMp", "mul", round(fewer[1] / fewer[0], 3), ""])
            full = items[product].get("additionalName") or items[product].get("name")
            out.append({"weapon": weapon, "product": product, "crystal": crystal, "gems": gems, "adena": costs.get(ADENA, 0), "name": full.split(" - ")[-1].strip(),
                        "stats": [s for s in stats if s not in plain], "procs": procs, **({"mammon": name} if name != SMITHS else {})})
    return out


def souls() -> dict:
    root = ET.parse(DATA / "LevelUpCrystalData.xml").getroot()
    chain = {int(i.get("itemId")): (int(i.get("level")), int(i.get("leveledItemId"))) for i in root.find("crystal")}
    grown = {after for _, after in chain.values()}
    crystals = {}
    for color, first in zip(COLORS, sorted(set(chain) - grown)):
        now, crystals[color] = first, [first]
        while now in chain:
            now = chain[now][1]
            crystals[color].append(now)
    stages = {i: (color, n) for color, ids in crystals.items() for n, i in enumerate(ids)}
    monsters, bosses = {}, {}
    for npc in root.find("npc"):
        for d in npc.iter("detail"):
            if d.get("maxLevel"):
                monsters[int(npc.get("npcId"))] = [int(d.get("maxLevel")), int(d.get("chance"))]
            else:
                bosses[int(npc.get("npcId"))] = [[int(n) for n in d.get("levelList").split(",")], int(d.get("chance")), d.get("absorbType") == "FULL_PARTY"]
    npcs = _table("npcs", "npc")
    levels = {i: int(npcs[i].get("level")) for i in monsters}
    # the level a monster has to be of at least for each stage (``stage`` 1: what makes a stage 0 crystal one of stage 1)
    from_level = [sorted(levels[i] for i, (most, _) in monsters.items() if most + 1 >= stage)[0] for stage in range(1, max(m for m, _ in monsters.values()) + 2)]
    linked = {int(p.stem) for p in (DATA / "html/trainer").glob("*.htm") if p.stem.isdigit() and "weapon_sa_01" in p.read_text()}
    offers = [[int(e.find("production").get("id")), [[int(i.get("id")), int(i.get("count"))] for i in e.iter("ingredient")]]
              for e in ET.parse(DATA / f"multisell/{TRADER_LIST}.xml").getroot().iter("item") if int(e.find("production").get("id")) in stages]
    smiths = [int(n.text) for n in ET.parse(DATA / f"multisell/{SMITHS}.xml").getroot().iter("npc")]
    return {"crystals": crystals, "from_level": from_level, "smiths": [n for n in smiths if n in linked], "mammon": MAMMON,
            "trader": {"npc": TRADER, "offers": offers},
            "monsters": monsters, "bosses": bosses, "variants": _variants(stages)}


def main() -> None:
    table = souls()
    OUT.write_text(re.sub(r'(\{"weapon")', r"\n\1", json.dumps(table, separators=(",", ":"))) + "\n")
    print(f"{len(table['monsters'])} monsters, {len(table['variants'])} abilities, {OUT.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()

"""
The table of what the classes can do for ``l2_agent.tactics``: HP and MP by level and the skills a tactic is built on
(taunts, stuns, sleep, roots, blows and spells, heals, buffs, servitors), read from the datapack and written small enough
to go along with the agent (``l2_agent/tactics/facts/abilities.json``). Of the others in a party the server tells only the
class and the level, so this is what an agent knows of them.

    python -m geo.abilities
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATS = ROOT / "L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data/stats"
OUT = Path(__file__).resolve().parents[1] / "l2_agent/tactics/facts/abilities.json"
#: effect -> what a skill with it is for, the first that fits (a stun that also hits is a stun)
KINDS = (("Stun", "stun"), ("Sleep", "sleep"), ("Root", "root"), ("Paralyze", "root"), ("GetAgro", "taunt"),
         ("Summon", "servitor"), ("PhysicalDamage", "blow"), ("EnergyDamage", "blow"), ("MagicalDamage", "spell"),
         ("HpDrain", "spell"), ("Heal", "heal"))
#: skills whose effects do not tell what they are for: Provoke
ALSO = {286: "taunt"}
#: siege weapons and what lives for a moment are no servitors to hunt with; a corpse is not always at hand
NO_SERVITOR = {13, 299, 448, 301}
#: what a buff must raise to matter here
RAISES = ("pAtk", "pDef", "pAtkSpd", "mAtk", "mAtkSpd", "maxHp")
#: targets that are all enemies near the caster or its target
AROUND = {"AURA", "AREA", "FRONT_AREA", "FRONT_AURA", "BEHIND_AREA"}


def _number(text: str | None, tables: dict, level: int, default: float = 0.0) -> float:
    text = (text or "").strip()
    if text.startswith("#"):
        values = tables.get(text) or [default]
        text = values[min(level, len(values)) - 1]
    try:
        return float(text)
    except ValueError:
        return default


def _skill(e: ET.Element) -> dict | None:
    """What a tactic needs of a skill, ``None`` for one it has no use for; ``at``: per level of the skill."""
    sid, count = int(e.get("id")), int(e.get("levels", 1))
    tables = {t.get("name"): (t.text or "").split() for t in e.findall("table")}
    effects = {x.get("name"): x for x in e.iterfind("effects/effect")}
    target, passive = e.findtext("targetType", "").strip(), e.findtext("operateType", "").strip() == "P"
    num = lambda tag, level=1, default=0.0: _number(e.findtext(tag), tables, level, default)
    if passive:
        more = next((a for a in e.iter("add") if a.get("stat") == "atkCountMax"), None)
        if more is None:
            return None
        return {"kind": "sweep", "using": sorted(u.get("kind") for u in more.iter("using")), "at": [
            [int(_number(more.findtext("value"), tables, n + 1))] for n in range(count)]}
    kind = ALSO.get(sid) or next((k for name, k in KINDS if name in effects), None)
    if kind == "servitor":
        if sid in NO_SERVITOR or target == "CORPSE_MOB":
            return None
        npc = effects["Summon"].findtext("npcId")
        return {"kind": kind, "at": [[int(_number(npc, tables, n + 1))] for n in range(count)]}
    raises = {}
    if kind is None and "Buff" in effects and target in ("ONE", "PARTY", "SELF"):
        lasts = num("abnormalTime")
        if lasts < 60 or e.find("conditions/player") is not None:
            return None
        for m in effects["Buff"].findall("mul"):
            if m.get("stat") in RAISES and m.find("using") is None:
                raises[m.get("stat")] = [_number(m.text or m.findtext("value"), tables, n + 1, 1.0) for n in range(count)]
        if not any(max(v) > 1 for v in raises.values()) or any(min(v) < 0.8 for v in raises.values()):
            return None
        kind = "buff"
    if kind is None or kind == "heal" and target not in ("ONE", "PARTY", "SERVITOR") \
            or kind not in ("heal", "buff", "servitor") and target not in AROUND | {"ONE"}:
        return None
    limit = e.findtext("affectLimit", "").split("-")[0]
    around = target in AROUND
    using = [sorted(k.strip() for k in u.get("kind").split(",")) for u in e.iterfind("conditions//using") if u.get("kind")]
    if kind == "heal":
        power = lambda n: _number(effects["Heal"].findtext("power"), tables, n)
    else:
        power = lambda n: _number(e.findtext("power") or next((x.findtext("power") for x in effects.values()
                                                               if x.findtext("power")), None), tables, n)
    out = {"kind": kind, "target": target.lower(), "cast": num("hitTime") / 1000, "reuse": num("reuseDelay") / 1000,
           "magic": num("isMagic") > 0, "using": using[0] if using else [], "chance": num("activateRate"),
           "targets": (int(limit) if limit.isdigit() and int(limit) else 10) if around else 1, "slot": e.findtext("abnormalType", "").strip(),
           "lasts": num("abnormalTime"), "race": next((t.get("race") for t in e.iterfind("conditions//target") if t.get("race")), ""),
           "at": [[round(power(n)), round(num("mpConsume", n) + num("mpInitialConsume", n)), round(num("castRange", n)),
                   round(num("affectRange", n)) if around or target == "PARTY" else 0] for n in range(1, count + 1)]}
    if raises:
        out["raises"] = raises
    return out


def skills() -> dict[int, dict]:
    out = {}
    for path in sorted((STATS / "skills").glob("*.xml")):
        for e in ET.parse(path).getroot().iter("skill"):
            made = _skill(e)
            if made is not None:
                out[int(e.get("id"))] = {"name": e.get("name"), **made}
    return out


def trees() -> dict[int, tuple[int | None, dict[int, list[int]]]]:
    """Class -> (the class before it, skill -> the character's level for each level of the skill it learns there)."""
    out = {}
    for path in sorted((STATS / "players/skillTrees").glob("*Class/*.xml")):
        for tree in ET.parse(path).getroot().iter("skillTree"):
            if tree.get("classId") is None or tree.get("type") != "classSkillTree":
                continue
            learnt: dict[int, dict[int, int]] = {}
            for s in tree.iter("skill"):
                learnt.setdefault(int(s.get("skillId")), {})[int(s.get("skillLevel"))] = int(s.get("getLevel", 1))
            parent = tree.get("parentClassId")
            out[int(tree.get("classId"))] = (int(parent) if parent else None, learnt)
    return out


def _bonus(stat: str) -> dict[int, float]:
    block = re.search(rf"<{stat}>.*?</{stat}>", (STATS / "statBonus.xml").read_text(), re.S)[0]
    return {int(v): float(b) for v, b in re.findall(r'<stat value="(\d+)" bonus="([\d.]+)"', block)}


def vitals() -> dict[int, dict]:
    """Class -> its HP and MP at every level, without gear and passive skills."""
    con, men, out = _bonus("CON"), _bonus("MEN"), {}
    for path in (STATS / "players/templates").glob("*Class/*.xml"):
        root = ET.parse(path).getroot()
        base = root.find("staticData")
        hp, mp = con[int(base.findtext("baseCON"))], men[int(base.findtext("baseMEN"))]
        levels = sorted(root.iter("level"), key=lambda e: int(e.get("val")))
        out[int(root.findtext("classId"))] = {"hp": [round(float(v.findtext("hp")) * hp) for v in levels],
                                              "mp": [round(float(v.findtext("mp")) * mp) for v in levels]}
    return out


def servitors(ids: set[int]) -> dict[int, dict]:
    """The servitors: level, HP, attack, defence, attack speed."""
    text = "".join(p.read_text() for p in sorted((STATS / "npcs").glob("1[34]*.xml")))
    out = {}
    for npc in sorted(ids):
        found = re.search(rf'<npc id="{npc}" level="(\d+)".*?</npc>', text, re.S)
        if found is None:
            continue
        get = lambda pattern: float(re.search(pattern, found[0])[1])
        out[npc] = {"level": int(found[1]), "hp": round(get(r'<vitals hp="([\d.]+)"')), "patk": round(get(r'<attack physical="([\d.]+)"')),
                    "speed": round(get(r'attackSpeed="(\d+)"')), "pdef": round(get(r'<defence physical="([\d.]+)"'))}
    return out


def table() -> dict:
    known, tree, life = skills(), trees(), vitals()
    names = {int(i): n for i, n in re.findall(r'<class classId="(\d+)" name="([^"]+)"', (STATS / "players/classList.xml").read_text())}
    classes, used = {}, set()
    for cid in sorted(tree):
        have: dict[int, dict[int, int]] = {}
        at: int | None = cid
        while at is not None:
            for sid, levels in tree[at][1].items():
                for n, level in levels.items():
                    have.setdefault(sid, {}).setdefault(n, level)
            at = tree[at][0]
        have = {s: v for s, v in have.items() if s in known}
        used |= have.keys()
        classes[cid] = {"name": names[cid], **life[cid],
                        "skills": {s: [[level, n] for n, level in sorted(v.items())] for s, v in sorted(have.items())}}
    known = {s: known[s] for s in sorted(used)}
    pets = {row[0] for k in known.values() if k["kind"] == "servitor" for row in k["at"]}
    return {"classes": classes, "skills": known, "servitors": servitors(pets)}


def main() -> None:
    made = table()
    # one class, skill and servitor a line: a change of the datapack is then a readable change of the file
    groups = [f'"{g}":{{\n' + ",\n".join(f'"{k}":{json.dumps(v, separators=(",", ":"))}' for k, v in made[g].items()) + "}" for g in made]
    OUT.write_text("{" + ",\n".join(groups) + "}\n")
    print(f"{len(made['classes'])} classes, {len(made['skills'])} skills, {len(made['servitors'])} servitors, "
          f"{OUT.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()

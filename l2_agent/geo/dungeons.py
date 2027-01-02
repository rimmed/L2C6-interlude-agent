"""
The table of the catacombs and necropolises for ``l2_agent.rooms``: their spawn areas and monsters, read from the
datapack and kept by the knowledge service (``l2_agent/kbservice/dungeons.json``).

    python -m geo.dungeons

A monster's HP, attack and defence are what the server counts: the template with its STR / CON bonus, the level's
modifier and the passive skills 4408 / 4410 / 4412.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from l2_agent.kbservice.tables import KbTables
from l2_agent.signs.catalog import SignsCatalog

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data"
OUT = Path(__file__).resolve().parents[1] / "l2_agent/kbservice/dungeons.json"
#: passive skill -> the stat it multiplies
MORE = {4408: "maxHp", 4410: "pAtk", 4412: "pDef"}


def _attrs(text: str) -> dict[str, str]:
    return dict(re.findall(r'(\w+)="([^"]*)"', text))


def _multipliers() -> dict[int, list[float]]:
    text = (DATA / "stats/skills/04400-04499.xml").read_text()
    out = {}
    for skill, stat in MORE.items():
        block = re.search(rf'<skill id="{skill}" .*?</skill>', text, re.S)[0]
        table = re.search(rf'<mul stat="{stat}">(#\w+)</mul>', block)[1]
        out[skill] = [float(v) for v in re.search(rf'<table name="{table}">([^<]*)</table>', block)[1].split()]
    return out


def _bonus(stat: str) -> dict[int, float]:
    block = re.search(rf"<{stat}>.*?</{stat}>", (DATA / "stats/statBonus.xml").read_text(), re.S)[0]
    return {int(v): float(b) for v, b in re.findall(r'<stat value="(\d+)" bonus="([\d.]+)"', block)}


@lru_cache(maxsize=1)
def templates() -> dict[int, tuple[str, str]]:
    """Id -> (attributes, inside) of the monsters' templates, the chests among them; the guards named inside a boss's own have no level."""
    folder = DATA / "stats/npcs"
    text = "".join(p.read_text() for p in [folder / "18200-18299.xml", *sorted(folder.glob("2*.xml"))])
    return {int(i): (head, body) for i, head, body in re.findall(r'<npc id="(\d+)" (level=[^>]*)>(.*?)</npc>\s', text, re.S)}


def monsters(ids: set[int]) -> dict[int, dict]:
    """What the server makes of the templates."""
    more = _multipliers()
    strength, health, speed, mind = _bonus("STR"), _bonus("CON"), _bonus("DEX"), _bonus("MEN")
    known, out = templates(), {}
    for npc_id in sorted(ids):
        head, body = known[npc_id]
        level = int(_attrs(head)["level"])
        stats = _attrs(re.search(r"<stats ([^>]*)>", body)[1])
        attack = _attrs(re.search(r"<attack ([^>]*)/>", body)[1])
        ai = _attrs((re.search(r"<ai([^>]*)>", body) or ("", 'isAggressive="false"'))[1])
        have = {int(s): int(n) for s, n in re.findall(r'<skill id="(\d+)" level="(\d+)"', body)}
        k = {s: more[s][have[s] - 1] if s in have else 1.0 for s in MORE}
        by_level = (level + 89) / 100
        out[npc_id] = {
            "name": _attrs(head)["name"], "level": level,
            "hp": round(float(_attrs(re.search(r"<vitals ([^>]*)/>", body)[1])["hp"]) * health[int(stats["con"])] * k[4408]),
            "patk": round(float(attack["physical"]) * strength[int(stats["str"])] * by_level * k[4410]),
            "pdef": round(float(re.search(r'<defence physical="([\d.]+)"', body)[1]) * by_level * k[4412]),
            "mdef": round(float(re.search(r'<defence physical="[\d.]+" magical="([\d.]+)"', body)[1]) * mind[int(stats["men"])] * by_level),
            "speed": round(float(attack["attackSpeed"]) * speed[int(stats["dex"])]),
            "aggro": int(ai.get("aggroRange", 0)) if ai.get("isAggressive", "true") == "true" else 0,
            "help": int(ai.get("clanHelpRange", 0)),
        }
    return out


def dungeons() -> dict:
    places, ids = {}, set()
    gates = {d.name: d for d in SignsCatalog(KbTables()).dungeons}
    for path in sorted((DATA / "spawns/Catacombs").glob("*.xml")):
        spawns = []
        for block in re.findall(r"<spawn\b.*?</spawn>", path.read_text(), re.S):
            mobs = [_attrs(m) for m in re.findall(r"<npc ([^>]*)/>", block)]
            low, high, nodes = re.search(r'<territory minZ="(-?\d+)" maxZ="(-?\d+)">(.*?)</territory>', block, re.S).groups()
            ids |= {int(m["id"]) for m in mobs}
            spawns.append({"poly": [[int(x), int(y)] for x, y in re.findall(r'x="(-?\d+)" y="(-?\d+)"', nodes)],
                           "z": [int(low), int(high)], "npcs": [[int(m["id"]), int(m["count"])] for m in mobs],
                           "respawn": [int(mobs[0]["respawnDelay"]), int(mobs[0].get("respawnRandom", 0))]})
        gate = gates.get(path.stem)
        places[path.stem] = {"spawns": spawns, "inside": [gate.inside.x, gate.inside.y, gate.inside.z] if gate else None}
    return {"dungeons": places, "monsters": monsters(ids)}


def main() -> None:
    table = dungeons()
    text = json.dumps(table, separators=(",", ":"))
    OUT.write_text(re.sub(r'(\},|\{)("(?:Cat|Nec|\d+)[^"]*":\{)', r"\1\n\2", text) + "\n")
    print(f"{len(table['dungeons'])} dungeons, {len(table['monsters'])} monsters, {OUT.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()

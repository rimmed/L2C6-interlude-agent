"""
The table of the raid bosses for ``l2_agent.raid``: where they stand, how strong they and their guards are, what they
drop. Read from the server's SQL and datapack and kept by the knowledge service
(``l2_agent/kbservice/bosses.json``).

    python -m geo.raids

The numbers of the fight are counted as in :mod:`.dungeons`; the HP comes to the ``currentHp`` of the SQL.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .dungeons import DATA, _attrs, monsters, templates

SQL = DATA.parents[1] / "db_installer/sql/game/raidboss_spawnlist.sql"
OUT = Path(__file__).resolve().parents[1] / "l2_agent/kbservice/bosses.json"
ROW = re.compile(r"^\((\d+),(-?\d+),(-?\d+),(-?\d+),\d+,(\d+),(\d+),(\d+),", re.M)


def _drops(body: str, digits: int = 2) -> list:
    """Groups of the ``<drop>`` list: [chance of the group in percent, [[item, chance within it, least, most], ...]]."""
    out = []
    found = re.search(r"<drop>(.*?)</drop>", body, re.S)
    for chance, items in re.findall(r'<group chance="([\d.]+)">(.*?)</group>', found[1] if found else "", re.S):
        rows = [_attrs(i) for i in re.findall(r"<item ([^>]*)/>", items)]
        out.append([round(float(chance), digits),
                    [[int(r["id"]), round(float(r["chance"]), digits), int(r["min"]), int(r["max"])] for r in rows]])
    return out


def evasion(npc_id: int) -> int:
    """What the server counts: it leaves the template's own evasion out."""
    head, body = templates()[npc_id]
    return round(6 * int(_attrs(re.search(r"<stats ([^>]*)>", body)[1])["dex"]) ** 0.5 + int(_attrs(head)["level"]))


def bosses() -> dict:
    rows = ROW.findall(SQL.read_text(encoding="utf-8"))
    bodies = {int(r[0]): templates()[int(r[0])][1] for r in rows}
    guards = {b: [[int(g["id"]), int(g["count"]), int(g.get("respawnTime", 0))]
                  for m in re.findall(r"<minions[^>]*>(.*?)</minions>", body, re.S)
                  for g in map(_attrs, re.findall(r"<npc ([^>]*)/>", m))] for b, body in bodies.items()}
    kinds = monsters({*bodies, *(g[0] for gs in guards.values() for g in gs)})
    for i, k in kinds.items():
        k["evasion"] = evasion(i)
    out = {}
    for boss, x, y, z, delay, more, _ in rows:
        boss = int(boss)
        out[boss] = {"at": [int(x), int(y), int(z)], "respawn": [int(delay) - int(more), int(delay) + int(more)],
                     "guards": guards[boss], "drops": _drops(bodies[boss])}
    return {"bosses": out, "kinds": kinds}


def main() -> None:
    table = bosses()
    OUT.write_text(re.sub(r'(\},|\{)("\d+":\{)', r"\1\n\2", json.dumps(table, separators=(",", ":"))) + "\n")
    print(f"{len(table['bosses'])} raid bosses, {len(table['kinds'])} kinds, {OUT.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()

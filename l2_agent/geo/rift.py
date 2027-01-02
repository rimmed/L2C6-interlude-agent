"""
The table of the Dimensional Rift for ``l2_agent.rift``: its six tiers, their rooms and what waits there, the price of the
entry and the times of a trip. Read from the server's SQL, datapack and config and kept by the knowledge service
(``l2_agent/kbservice/rift.json``).

    python -m geo.rift

The numbers of the fight are counted as in :mod:`.dungeons`.
"""

from __future__ import annotations

import configparser
import json
import re
from pathlib import Path

from .dungeons import DATA, _attrs, monsters, templates
from .raids import _drops, evasion

SQL = DATA.parents[1] / "db_installer/sql/game/dimensional_rift.sql"
ROOMS = DATA / "DimensionalRift.xml"
NPCS = DATA / "spawns/SevenSigns/RiftNPCs.xml"
CONFIG = DATA.parent / "config/General.ini"
OUT = Path(__file__).resolve().parents[1] / "l2_agent/kbservice/rift.json"
#: the tiers in the server's order
TIERS = ("Recruit", "Soldier", "Officer", "Captain", "Commander", "Hero")
#: the first of the Rift Posts (one a tier, in the waiting room) and of the Guardians of Border (one a room)
POST, GUARDIAN = 31488, 31865
#: the chests in the rooms: they blow up when they are hit, a key opens them (``Chest.java``)
CHESTS = range(18287, 18299)
#: decimals of the chances in percent: a weapon falls from a common monster once in ten thousand
RARE = 4
#: a raid boss curses whoever is more than this many levels above it
CURSE = 8
#: the lowest level the keepers of the Rift speak of, and the highest of a character
LOWEST, HIGHEST = 30, 80
ROW = re.compile(r"^\((\d+), *(\d+), *(-?\d+), *(-?\d+), *(-?\d+), *(-?\d+), *(-?\d+), *(-?\d+), *(-?\d+), *(-?\d+), *(-?\d+), *(\d)\)", re.M)


def _spoil(body: str) -> list:
    """[item, chance in percent, least, most]"""
    found = re.search(r"<spoil>(.*?)</spoil>", body, re.S)
    rows = [_attrs(i) for i in re.findall(r"<item ([^>]*)/>", found[1] if found else "")]
    return [[int(r["id"]), round(float(r["chance"]), RARE), int(r["min"]), int(r["max"])] for r in rows]


def _waves() -> dict[tuple[int, int], list]:
    """(tier, room) -> what stands there: [npc id, how many, back after so many seconds]."""
    out = {}
    text = re.sub(r"<!--.*?-->", "", ROOMS.read_text(encoding="utf-8"), flags=re.S)
    for tier, area in re.findall(r'<area type="(\d+)">(.*?)</area>', text, re.S):
        for room, body in re.findall(r'<room id="(\d+)">(.*?)</room>', area, re.S):
            rows = [_attrs(s) for s in re.findall(r"<spawn ([^>]*)/>", body)]
            out[int(tier), int(room)] = [[int(r["mobId"]), int(r["count"]), int(r["delay"])] for r in rows]
    return out


def rift() -> dict:
    ini = configparser.ConfigParser(strict=False, interpolation=None)
    ini.read_string("[r]\n" + CONFIG.read_text(encoding="utf-8", errors="replace"))
    config = ini["r"]
    at = {int(n["id"]): [int(n["x"]), int(n["y"]), int(n["z"])]
          for n in map(_attrs, re.findall(r"<npc ([^>]*)/>", NPCS.read_text(encoding="utf-8")))}
    rows = [tuple(map(int, r)) for r in ROW.findall(SQL.read_text(encoding="utf-8"))]
    waves = _waves()
    ids = {npc for wave in waves.values() for npc, _, _ in wave}
    kinds = monsters(ids)
    bodies = {i: templates()[i][1] for i in ids}
    tiers = []
    for number, name in enumerate(TIERS, 1):
        rooms, boss = [], 0
        for tier, room, x1, x2, y1, y2, z1, z2, x, y, z, is_boss in rows:
            if tier != number:
                continue
            guardian = GUARDIAN + (number - 1) * 9 + room - 1
            gx, gy, _ = at[guardian]
            if not (x1 <= gx <= x2 and y1 <= gy <= y2):
                raise ValueError(f"the guardian {guardian} does not stand in room {number}-{room}")
            if is_boss:
                boss = waves[tier, room][0][0]
            rooms.append({"room": room, "box": [x1, x2, y1, y2, z1, z2], "at": [x, y, z], "guardian": guardian,
                          "guardian_at": at[guardian], "boss": bool(is_boss), "npcs": waves[tier, room]})
        kinds[boss]["evasion"] = evasion(boss)
        tiers.append({"tier": number, "name": name, "fragments": int(config[f"{name}Cost"]), "post": POST + number - 1,
                      "post_at": at[POST + number - 1], "boss": boss,
                      "levels": [max(LOWEST, kinds[boss]["level"]), min(HIGHEST, kinds[boss]["level"] + CURSE)], "rooms": rooms})
    _, _, x1, x2, y1, y2, z1, z2, x, y, z, _ = next(r for r in rows if r[:2] == (0, 0))
    jump = [int(config["AutoJumpsDelayMin"]), int(config["AutoJumpsDelayMax"])]
    return {"waiting": {"box": [x1, x2, y1, y2, z1, z2], "at": [x, y, z]},
            "trip": {"least_party": int(config["RiftMinPartySize"]), "rooms": int(config["MaxRiftJumps"]), "stay": jump,
                     "boss_stay": float(config["BossRoomTimeMultiply"]), "spawn_after": int(config["RiftSpawnDelay"]) / 1000},
            "tiers": tiers, "chests": sorted(ids & set(CHESTS)), "kinds": kinds, "loot": {i: {"drop": _drops(b, RARE), "spoil": _spoil(b)} for i, b in sorted(bodies.items())}}


def main() -> None:
    table = rift()
    text = json.dumps(table, separators=(",", ":"))
    OUT.write_text(re.sub(r'(\},|\{|\[)("\d+":\{|\{"tier"|\{"room")', r"\1\n\2", text) + "\n")
    print(f"{len(table['tiers'])} tiers, {sum(len(t['rooms']) for t in table['tiers'])} rooms, {len(table['kinds'])} kinds, "
          f"{OUT.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()

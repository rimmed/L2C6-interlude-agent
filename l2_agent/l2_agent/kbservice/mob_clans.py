"""
Which monsters call each other for help (:func:`load`): a monster that is hit calls those of its clan within its help range,
aggressive or not. And which come with a leader (:func:`load_minions`): the server puts them round it, they stand in no
spawn list, and whoever hits one of the group has all of it. The Parquet tables hold neither, ``mob_clans.json`` and
``minions.json`` do; both are made of the server's datapack by

    python -m l2_agent.kbservice.mob_clans L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data/stats/npcs
"""

from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

FILE = Path(__file__).with_name("mob_clans.json")
MINIONS = Path(__file__).with_name("minions.json")
#: a clan of this name helps everybody
ALL = "ALL"


def read(folder: Path | str) -> dict[int, tuple[int, frozenset[str]]]:
    """NPC id -> (help range, clans) of the datapack's monsters that have a clan."""
    out = {}
    for path in sorted(Path(folder).rglob("*.xml")):
        for npc in ET.parse(path).getroot().findall("npc"):
            ai = npc.find("ai")
            clans = frozenset(c.text.strip().upper() for c in ai.findall("clanList/clan") if c.text) if ai is not None else ()
            reach = int(ai.get("clanHelpRange") or 0) if ai is not None else 0
            if npc.get("type") == "Monster" and clans and reach:
                out[int(npc.get("id"))] = (reach, clans)
    return out


def load(path: Path = FILE) -> dict[int, tuple[int, frozenset[str]]]:
    return {int(i): (int(reach), frozenset(clans)) for i, (reach, *clans) in json.loads(path.read_text()).items()}


def read_minions(folder: Path | str) -> dict[int, dict[int, int]]:
    """
    NPC id of a leader -> its minions, npc id -> how many. Those it calls only in the fight ("SummonPrivateRate") count as
    well, but not the ones it never calls (a rate under 0).
    """
    out = {}
    for path in sorted(Path(folder).rglob("*.xml")):
        for npc in ET.parse(path).getroot().findall("npc"):
            params = npc.find("parameters")
            if npc.get("type") != "Monster" or params is None:
                continue
            rate = next((float(p.get("value")) for p in params.findall("param") if p.get("name") == "SummonPrivateRate"), 0.0)
            mine = {int(m.get("id")): int(m.get("count") or 1) for m in params.findall("minions[@name='Privates']/npc")}
            if mine and rate >= 0:
                out[int(npc.get("id"))] = mine
    return out


def load_minions(path: Path = MINIONS) -> dict[int, dict[int, int]]:
    return {int(i): {int(m): int(n) for m, n in mine.items()} for i, mine in json.loads(path.read_text()).items()}


def helps(a: frozenset[str], b: frozenset[str]) -> bool:
    """Whether monsters of the clans ``a`` and ``b`` help each other."""
    return bool(a & b) or bool(a) and bool(b) and (ALL in a or ALL in b)


def main() -> None:
    found = read(sys.argv[1])
    rows = (f"{json.dumps(str(i))}: {json.dumps([reach, *sorted(clans)])}" for i, (reach, clans) in sorted(found.items()))
    FILE.write_text("{\n" + ",\n".join(rows) + "\n}\n")
    print(f"{len(found)} monsters with a clan -> {FILE}")
    led = read_minions(sys.argv[1])
    MINIONS.write_text("{\n" + ",\n".join(f'"{i}": {json.dumps(mine)}' for i, mine in sorted(led.items())) + "\n}\n")
    print(f"{len(led)} leaders with minions -> {MINIONS}")


if __name__ == "__main__":
    main()

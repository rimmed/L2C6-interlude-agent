"""
What the merchants of the first towns take in exchange for gear of no grade (``data/multisell/003.xml``): the old piece and
some adena for the next better one. Kept by the knowledge service (``l2_agent/kbservice/exchanges.json``).

    python l2_NN/tools/multisell_xml2json.py
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data/multisell/003.xml"
OUT = ROOT / "l2_agent/l2_agent/kbservice/exchanges.json"
ADENA = 57


def table(source: Path = SOURCE) -> dict:
    """``npcs`` who do it and the ``offers`` as [piece given, adena, piece got]; an offer of another shape is left out."""
    root, offers = ET.parse(source).getroot(), []
    for entry in root.iter("item"):
        given = {int(i.get("id")): int(i.get("count")) for i in entry.findall("ingredient")}
        got = {int(p.get("id")): int(p.get("count")) for p in entry.findall("production")}
        adena = given.pop(ADENA, 0)
        if list(given.values()) == [1] and list(got.values()) == [1]:
            offers.append([*given, adena, *got])
    return {"npcs": sorted(int(n.text) for n in root.iter("npc")), "offers": offers}


def main() -> None:
    made = table()
    OUT.write_text(json.dumps(made, separators=(",", ":")).replace('"offers":[', '"offers":[\n').replace("],[", "],\n[") + "\n")
    print(f"{len(made['offers'])} exchanges at {len(made['npcs'])} merchants")


if __name__ == "__main__":
    main()

"""
Names, icons and places for the site, made once on a machine with the repository and copied to the site's ``data`` folder.

    python -m l2_site.build_reference --datapack ../L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data \\
        --client DIR --icons icons.tar.gz --out data

``--client``: a folder with ``questname-e.dat`` and ``huntingzone-e.dat`` of the game client (the steps of the quests in
Ukrainian, the names of the hunting grounds); without it the quests have names alone and a place is the nearest town.
The icons belong to the game client: they are never put into git.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import struct
import tarfile
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

# the public numbers every editor of the client's ``Lineage2Ver413`` files uses
_MODULUS = int("75b4d6de5c016544068a1acf125869f43d2e09fc55b8b1e289556daf9b8757635593446288b3653da1ce91c87bb1a5c18f16323495c55d7d72c0"
               "890a83f69bfd1fd9434eb1c02f3e4679edfa43309319070129c267c85604d87bb65bae205de3707af1d2108881abb567c3b3d069ae67c3a4c6a3"
               "aa93d26413d4c66094ae2039", 16)
_EXPONENT = 0x1D
_HEADER = "Lineage2Ver413".encode("utf-16-le")


def decode(raw: bytes) -> bytes:
    """The plain content of a client file."""
    if not raw.startswith(_HEADER):
        raise ValueError("not a Lineage2Ver413 file")
    body, out = raw[len(_HEADER):], bytearray()
    for at in range(0, len(body) - len(body) % 128, 128):
        block = pow(int.from_bytes(body[at:at + 128], "big"), _EXPONENT, _MODULUS).to_bytes(128, "big")
        size = block[3]
        if size > 124:
            break
        start = 128 - size - ((124 - size) % 4)
        out += block[start:start + size]
    return zlib.decompressobj().decompress(bytes(out[4:]))


class Reader:
    def __init__(self, data: bytes):
        self.data, self.at = data, 0

    def take(self, fmt: str) -> tuple:
        out = struct.unpack_from("<" + fmt, self.data, self.at)
        self.at += struct.calcsize("<" + fmt)
        return out

    def index(self) -> int:
        b = self.data[self.at]
        self.at += 1
        value, minus, shift = b & 0x3F, b & 0x80, 6
        more = b & 0x40
        while more:
            b = self.data[self.at]
            self.at += 1
            value |= (b & 0x7F) << shift
            shift += 7
            more = b & 0x80
        return -value if minus else value

    def text(self) -> str:
        n = self.index()
        size = n if n >= 0 else -2 * n
        raw = self.data[self.at:self.at + size]
        self.at += size
        return raw.decode("latin-1" if n >= 0 else "utf-16-le").rstrip("\0")

    def numbers(self) -> list[int]:
        return list(self.take(f"{self.index()}i"))


def quest_steps(raw: bytes) -> dict[int, dict]:
    """Quest -> its name and steps: number -> [title, text, [[item, how many], ...]]."""
    r, out = Reader(decode(raw)), {}
    for _ in range(r.take("I")[0]):
        _tag, quest, step = r.take("3I")
        name, title, text = r.text(), r.text(), r.text()
        items, counts = r.numbers(), r.numbers()
        r.at += 24
        r.text()  # where the mark on the map leads
        r.at += 28
        r.text(), r.text(), r.numbers(), r.numbers()
        r.at += 16
        q = out.setdefault(quest, {"name": name, "steps": {}})
        q["steps"][step] = [title, text.replace("\\n", "\n").strip(), [list(p) for p in zip(items, counts)]]
    return out


def grounds(raw: bytes) -> list[list]:
    """[name, x, y, z, 1 for a dungeon] of the places on the client's map."""
    r, out = Reader(decode(raw)), []
    for _ in range(r.take("I")[0]):
        _id, kind, _level, _, x, y, z = r.take("4I3f")
        r.text(), r.take("I")
        name = r.text().strip()
        if kind in (1, 2, 3, 4, 5, 6) and (x or y):
            out.append([name, int(x), int(y), int(z), int(kind == 2)])
    return out


def _sets(node: ET.Element) -> dict[str, str]:
    return {s.get("name"): s.get("val") for s in node.findall("set")}


def _icon(value: str | None) -> str:
    return value.lower().rsplit(".", 1)[-1] if value else ""


def items(datapack: Path) -> dict[int, dict]:
    out = {}
    for path in sorted((datapack / "stats/items").rglob("*.xml")):
        for node in ET.parse(path).getroot().iter("item"):
            s = _sets(node)
            out[int(node.get("id"))] = {k: v for k, v in {
                "name": node.get("name"), "icon": _icon(s.get("icon")), "grade": s.get("crystal_type", ""),
                "kind": node.get("type"), "what": (s.get("weapon_type") or s.get("armor_type") or s.get("etcitem_type") or "").lower(),
                "slot": s.get("bodypart", ""), "quest": s.get("is_questitem") == "true" or s.get("etcitem_type", "").lower() == "quest",
                "weight": int(s.get("weight", 0))}.items() if v}
    return out


def skills(datapack: Path) -> dict[int, dict]:
    """The client names a skill's picture after its number, where the datapack does not say another."""
    out = {}
    for path in sorted((datapack / "stats/skills").rglob("*.xml")):
        for node in ET.parse(path).getroot().iter("skill"):
            number, icon = int(node.get("id")), _icon(node.findtext("icon"))
            icon = "" if icon.startswith("#") else icon  # a table: one picture for each level
            out[number] = {"name": node.get("name"), "icon": icon or f"skill{number:04d}", "levels": int(node.get("levels", 1)),
                           "passive": (node.findtext("operateType") or "").startswith("P")}
    return out


def classes(datapack: Path) -> dict[int, dict]:
    return {int(c.get("classId")): {"name": c.get("name"), **({"parent": int(c.get("parentClassId"))} if c.get("parentClassId") else {})}
            for c in ET.parse(datapack / "stats/players/classList.xml").getroot().iter("class")}


def experience(datapack: Path) -> list[int]:
    """What each level begins with; index 0 is level 1."""
    rows = {int(e.get("level")): int(e.get("tolevel")) for e in ET.parse(datapack / "stats/players/experience.xml").getroot().iter("experience")}
    return [rows[n] for n in sorted(rows)]


def armor_sets(datapack: Path) -> list[dict]:
    out = []
    for path in sorted((datapack / "stats/armorsets").rglob("*.xml")):
        for node in ET.parse(path).getroot().iter("set"):
            parts = {p: [int(e.get("id")) for e in node.findall(p)] for p in ("chest", "legs", "head", "gloves", "feet", "shield")}
            out.append({p: ids for p, ids in parts.items() if ids})
    return out


def recipes(datapack: Path) -> dict[int, list[int]]:
    """Recipe -> [what it makes, the level of craft]."""
    return {int(r.get("id")): [int(r.find("production").get("id")), int(r.get("craftLevel", 1))]
            for r in ET.parse(datapack / "Recipes.xml").getroot().iter("item") if r.find("production") is not None}


def dyes(datapack: Path) -> dict[int, dict]:
    out = {}
    for h in ET.parse(datapack / "stats/hennaList.xml").getroot().iter("henna"):
        stats = h.find("stats")
        out[int(h.get("dyeId"))] = {"item": int(h.get("dyeItemId")),
                                    "stats": {k.upper(): int(v) for k, v in stats.attrib.items() if int(v)} if stats is not None else {}}
    return out


def zones(datapack: Path) -> list[dict]:
    """Towns and peaceful places: the corners and the heights."""
    kinds, out = {"TownZone": "town", "PeaceZone": "peace"}, []
    for path in sorted((datapack / "zones").rglob("*.xml")):
        for z in ET.parse(path).getroot().iter("zone"):
            kind, corners = kinds.get(z.get("type")), [(int(n.get("X")), int(n.get("Y"))) for n in z.findall("node")]
            if not kind or len(corners) < 2:
                continue
            if z.get("shape") == "Cuboid":
                (a, b), (c, d) = corners[:2]
                corners = [(a, b), (c, b), (c, d), (a, d)]
            elif z.get("shape") != "NPoly":
                continue
            out.append({"kind": kind, "name": z.get("name") if kind == "town" else "", "low": int(z.get("minZ")),
                        "high": int(z.get("maxZ")), "corners": corners})
    return out


def quest_names(datapack: Path) -> dict[int, str]:
    out = {}
    for folder in (datapack / "scripts/quests").iterdir():
        if m := re.fullmatch(r"Q(\d{5})_(\w+)", folder.name):
            out[int(m[1])] = re.sub(r"(?<=[a-z])(?=[A-Z0-9])", " ", m[2])
    return out


def build(datapack: Path, client: Path | None) -> dict:
    steps = quest_steps((client / "questname-e.dat").read_bytes()) if client else {}
    quests = {n: {"name": name, "steps": {}} for n, name in quest_names(datapack).items()} | steps
    return {"items": items(datapack), "skills": skills(datapack), "classes": classes(datapack), "experience": experience(datapack),
            "sets": armor_sets(datapack), "recipes": recipes(datapack), "dyes": dyes(datapack), "zones": zones(datapack), "bosses": bosses(datapack),
            "quests": quests, "grounds": grounds((client / "huntingzone-e.dat").read_bytes()) if client else []}


def bosses(datapack: Path) -> dict[int, list]:
    return {int(n.get("id")): [n.get("name"), int(n.get("level", 0))] for path in sorted((datapack / "stats/npcs").rglob("*.xml"))
            for n in ET.parse(path).getroot().iter("npc") if n.get("type") in ("RaidBoss", "GrandBoss") and n.get("name")}


def unpack_icons(archive: Path, out: Path) -> int:
    """Only plain ``name.png`` files are taken, whatever folder they stand in."""
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    with tarfile.open(archive) as tar:
        for member in tar:
            name = Path(member.name).name
            if member.isfile() and re.fullmatch(r"[a-z0-9_ .'()-]+\.png", name):
                (out / name).write_bytes(tar.extractfile(member).read())
                n += 1
    return n


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--datapack", type=Path, required=True)
    p.add_argument("--client", type=Path)
    p.add_argument("--icons", type=Path, help="tar.gz of the PNG files of l2_client/tools/extract_icons.py")
    p.add_argument("--out", type=Path, default=Path("data"))
    p.add_argument("--onto", type=Path, help="a reference.json.gz made earlier: what only the client knows is kept from it")
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    made = build(args.datapack, args.client)
    if args.onto:
        made |= {k: v for k, v in json.loads(gzip.decompress(args.onto.read_bytes())).items() if k in ("quests", "grounds")}
    (args.out / "reference.json.gz").write_bytes(gzip.compress(json.dumps(made, ensure_ascii=False, separators=(",", ":")).encode()))
    print({k: len(v) for k, v in made.items()})
    if args.icons:
        print("icons:", unpack_icons(args.icons, args.out / "icons"))


if __name__ == "__main__":
    main()

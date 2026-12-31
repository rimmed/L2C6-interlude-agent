"""
The monsters that heal their own: a pack with such in it falls only from them on (2026-12-28: a Tanor Silenos Chieftain
with three Shamans alive took 3700 damage on 1122 HP and stood; with them dead before it 1200 were enough).

Who heals whom and how much comes from the server's data: the healing skills of the monsters' templates, whose minions they
are, their clan. ``menders.json`` is written from the datapack by

    python -m l2_agent.tactics.menders

and is not in ``gameref.npz``: another reference is another hash, and the models refuse it. ``tests/test_menders.py`` holds
the file to the datapack.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from l2_client.tools.data import refpack

FILE = Path(__file__).with_name("menders.json")
#: what the skill heals: one of them, all of them around
ONE, ALL = ("ONE", "CLAN_MEMBER"), ("CLAN", "PARTY")
#: seconds beyond cast and reuse until the next heal, as the server's ``AttackableAI`` draws the lots: a minion heals its
#: leader the sooner the less HP that has, one of the clan is healed now and then only (estimates; three Shamans gave their
#: Chieftain 100 HP a second in the log of 2026-12-28, 98 by these numbers with the 394 HP a heal gave)
LEADER_S, KIN_S, ALL_S = 2.0, 15.0, 5.0


@dataclass(frozen=True)
class Mender:
    """A kind of monster that heals others."""

    #: HP a heal gives, seconds from one to the next without the lots, how far it reaches
    heals: int
    every: float
    reach: int
    #: it heals all of its clan at once
    all: bool
    #: the kinds it is a minion of, the kinds of its clan
    leaders: frozenset[int]
    kin: frozenset[int]

    def gives(self, npc_id: int) -> float:
        """HP a second to a wounded one of this kind."""
        if npc_id in self.leaders:
            return self.heals / (self.every + LEADER_S)
        if npc_id in self.kin:
            return self.heals / (self.every + (ALL_S if self.all else KIN_S))
        return 0.0


@lru_cache(maxsize=1)
def _table() -> Mapping[int, Mender]:
    return refpack.cached(FILE, f"{__package__}.menders:pack").table("menders", _mender)


def pack(file: Path) -> refpack.RefPackBuilder:
    """The table as the agents of a machine share it (:func:`l2_client.tools.data.refpack.cached` runs it)."""
    return refpack.RefPackBuilder().table("menders", {int(i): m for i, m in json.loads(file.read_text()).items()})


def _mender(m: dict) -> Mender:
    return Mender(m["heals"], m["every"], m["reach"], m["all"], frozenset(m["leaders"]), frozenset(m["kin"]))


def mender(npc_id: int) -> Mender | None:
    """How this kind of monster heals others, ``None``: it does not."""
    return _table().get(npc_id)


def extract(stats: Path) -> dict[str, dict]:
    """The table out of the datapack. Raid bosses and their guards are left out: nobody of us fights them."""
    from l2_client.tools.data import npc_data  # noqa: PLC0415

    skills = {}
    for f in sorted((stats / "skills").glob("*.xml")):
        for s in ET.parse(f).getroot().findall("skill"):
            if (s.findtext("targetType") or "") not in ONE + ALL:
                continue
            power = next((e.findtext("power") for e in s.iterfind("effects/effect") if e.get("name") == "Heal"), None)
            if power is None:
                continue
            tables = {t.get("name"): t.text.split() for t in s.findall("table")}
            every = (float(s.findtext("hitTime") or 0) + float(s.findtext("reuseDelay") or 0)) / 1000
            skills[int(s.get("id"))] = (tables.get(power, [power]), every, int(s.findtext("castRange") or s.findtext("affectRange") or 600),
                                        s.findtext("targetType") in ALL)
    found, leaders, clans = {}, {}, {}
    for f in sorted((stats / "npcs").rglob("*.xml")):
        for n in ET.parse(f).getroot().findall("npc"):
            npc_id = int(n.get("id"))
            mine = {c.text for c in n.iterfind("ai/clanList/clan")}
            for c in mine:
                clans.setdefault(c, set()).add(npc_id)
            for m in n.iterfind("parameters/minions/npc"):
                leaders.setdefault(int(m.get("id")), set()).add(npc_id)
            if n.get("type") in ("Pet", "BabyPet", "Servitor", "TamedBeast", "RaidBoss", "GrandBoss") or npc_id in npc_data.RAID_GUARDS:
                continue
            known = [(skills[k], int(s.get("level"))) for s in n.iterfind("skillList/skill") if (k := int(s.get("id"))) in skills]
            if known:
                found[npc_id] = (max(known, key=lambda k: float(k[0][0][min(k[1], len(k[0][0])) - 1])), mine)
    out = {}
    for npc_id, (((powers, every, reach, everybody), level), mine) in sorted(found.items()):
        kin = set().union(*(clans[c] for c in mine)) if mine else set()
        if not kin and npc_id not in leaders:
            continue  # it heals itself at most
        out[str(npc_id)] = {"heals": round(float(powers[min(level, len(powers)) - 1])), "every": every, "reach": reach,
                            "all": everybody, "leaders": sorted(leaders.get(npc_id, ())), "kin": sorted(kin)}
    return out


def main() -> None:
    from l2_client.tools.data import gameref  # noqa: PLC0415

    table = extract(gameref.DATAPACK_STATS)
    FILE.write_text("{\n" + ",\n".join(f'"{i}": {json.dumps(m)}' for i, m in table.items()) + "\n}\n")
    print(f"{len(table)} kinds of monsters heal others: {FILE}")


if __name__ == "__main__":
    main()

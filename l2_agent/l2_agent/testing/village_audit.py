"""
What each NPC of the five starting villages and of the towns should be able to do, checked against the datapack without the server,
and the task list for the live test (``village_test``).

The NPCs are those of the villages' spawn files. For each one the audit reads the dialogs the server would show (the
NPC type's html folder, ``<id>.htm`` and ``<id>-N.htm``) and follows their links:

* ``Buy N`` / ``Wear N``: buylist N exists, lets this NPC sell (``isNpcAllowed``), its items exist and cost something;
* ``multisell N`` / ``exc_multisell N``: the multisell file exists and lets this NPC use it (or every NPC, ``-1``);
* ``Chat N``: the page ``<id>-N.htm`` exists; ``Link path``: the server shows it (``Link.VALID_LINKS``) and it exists;
* ``Quest Q``: the quest script exists and is registered in ``QuestMasterHandler``.

A merchant with buylists of its own that no dialog links to, an NPC that shows the "I have nothing to say" page, and
quests that start at a village NPC but are not registered are reported too. Each finding is a row of ``--issues``;
the tasks (talk / shop / sell / warehouse / teleport / buff / quest per NPC) go to ``--tasks``::

    python -m l2_agent.testing.village_audit --issues village_issues.csv --tasks village_tasks.csv
"""

from __future__ import annotations

import argparse
import csv
import re
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, fields
from pathlib import Path

import pandas as pd

from ..kbservice.tables import KbTables

DATAPACK = Path(__file__).resolve().parents[3] / "L2J_Mobius" / "L2J_Mobius_CT_0_Interlude" / "dist" / "game" / "data"

#: village or town -> (its spawn file, the race of its testers as in CharacterCreate); a starting village is tested
#: by its own race, a town by humans (quests of other races are refused there, which the report shows)
VILLAGES = {
    "Talking Island": ("TalkingIsland/TalkingIslandNPCs.xml", 0),
    "Elven Village": ("ElvenTerritory/ElvenVillageNPCs.xml", 1),
    "Dark Elf Village": ("DarkElfTerritory/DarkElfVillageNPCs.xml", 2),
    "Orc Village": ("OrcTerritory/OrcVillageNPCs.xml", 3),
    "Dwarven Village": ("DwarvenTerritory/DwarvenVillageNPCs.xml", 4),
}
TOWNS = {
    "Gludin": ("Gludin/GludinVillageNPCs.xml", 0),
    "Gludio": ("Gludio/GludioNPCs.xml", 0),
    "Dion": ("Dion/DionNPCs.xml", 0),
    "Floran": ("Dion/FloranVillageNPCs.xml", 0),
    "Giran": ("Giran/GiranNPCs.xml", 0),
    "Heine": ("Innadril/HeineNPCs.xml", 0),
    "Oren": ("Oren/OrenNPCs.xml", 0),
    "Ivory Tower": ("Oren/IvoryTowerNPCs.xml", 0),
    "Hunters Village": ("Hunters/HuntersNPCs.xml", 0),
    "Aden": ("Aden/AdenNPCs.xml", 0),
    "Goddard": ("Goddard/GoddardNPCs.xml", 0),
    "Rune": ("Rune/RuneNPCs.xml", 0),
    "Schuttgart": ("Schuttgart/SchuttgartNPCs.xml", 0),
}
PLACES = {**VILLAGES, **TOWNS}

#: NPC type -> the html folder of its dialogs (``Npc.getHtmlPath`` and its overrides)
HTML_FOLDER = {"Merchant": "merchant", "Warehouse": "warehouse", "Trainer": "trainer", "Teleporter": "teleporter",
               "Fisherman": "fisherman", "Adventurer": "adventurer_guildsman", "VillageMaster": "villagemaster",
               "VillageMasterFighter": "villagemaster", "VillageMasterPriest": "villagemaster",
               "VillageMasterMystic": "villagemaster", "VillageMasterDElf": "villagemaster",
               "VillageMasterOrc": "villagemaster", "VillageMasterDwarf": "villagemaster", "PetManager": "petmanager"}
#: NPCs left out: they fight or only stand there
#: CharacterCreate race -> the Race enum name the quests check
RACE_ENUM = {0: "HUMAN", 1: "ELF", 2: "DARK_ELF", 3: "ORC", 4: "DWARF"}
#: NPCs left out: they fight, only stand there, or serve only a clan that owns their hall or castle
SKIPPED_TYPES = {"Guard", "OlympiadManager", "BroadcastingTower", "FriendlyMob", "Monster", "ClanHallManager",
                 "ClanHallDoorman", "CastleDoorman", "CastleChamberlain", "CastleWarehouse", "CastleMagician",
                 "CastleBlacksmith", "CastleTeleporter", "SiegeNpc", "Doorman"}
#: NPCs whose pages are not named by their id (the handler picks them): only the live test checks them
OWN_PAGES = {"Auctioneer", "SignsPriest", "DawnPriest", "DuskPriest", "FestivalGuide", "FestivalMonster",
             "ObservationTower", "RaceManager"}

BYPASS = re.compile(r'action="bypass (?:-h )?npc_%objectId%_([^"]*)"', re.I)
QUEST_BYPASS = re.compile(r'action="bypass (?:-h )?(?:npc_%objectId%_)?Quest ([A-Za-z0-9_]+)', re.I)


@dataclass
class Issue:
    village: str
    npc_id: int
    npc_name: str
    problem: str
    detail: str


@dataclass
class Task:
    """One thing the live test does at an NPC. ``arg``: the list, the quest id or the page; ``level``: the
    character's level for it (a quest's minimum)."""

    village: str
    race: int
    npc_id: int
    npc_name: str
    kind: str  # talk | shop | sell | warehouse | teleport | buff | quest
    arg: str = ""
    level: int = 1
    x: int = 0
    y: int = 0
    z: int = 0


class VillageAudit:
    """The checks of the datapack for the NPCs of the starting villages, and the live test's task list."""

    def __init__(self, knowledge: KbTables, datapack: Path = DATAPACK, places: dict | None = None):
        self.k = knowledge
        self.places = PLACES if places is None else places
        self.data = Path(datapack)
        self.issues: list[Issue] = []
        self.tasks: list[Task] = []
        self._multisell = self._read_multisells()
        self._registered = set(re.findall(r"import quests\.(\w+)\.", (self.data / "scripts/quests/QuestMasterHandler.java").read_text()))
        self._valid_links = set(re.findall(r'VALID_LINKS\.add\("([^"]+)"\)',
                                           (self.data / "scripts/handlers/bypass/npc/Link.java").read_text()))

    # ------------------------------------------------------------------
    # Datapack
    # ------------------------------------------------------------------

    def _read_multisells(self) -> dict[int, set[int]]:
        """Multisell id -> the NPCs allowed to use it (-1: all; empty: none but GMs)."""
        out = {}
        for path in (self.data / "multisell").glob("*.xml"):
            if path.stem.isdigit():
                root = ET.parse(path).getroot()
                out[int(path.stem)] = {int(n.text) for n in root.iter("npc") if n.text and n.text.strip().lstrip("-").isdigit()}
        return out

    def _pages(self, npc_id: int, npc_type: str) -> dict[str, str]:
        """
        The dialogs the server shows for the NPC (file name -> html): its own folder first, then default; and the
        pages of scripts named after it (``<id>-friend.html`` of an alliance merchant).
        """
        out = self._script_pages(npc_id)
        for folder in (HTML_FOLDER.get(npc_type, "default"), "default"):
            for path in sorted((self.data / "html" / folder).glob(f"{npc_id}*.htm")):
                if re.fullmatch(rf"{npc_id}(-\w+)?\.htm", path.name) and path.name not in out:
                    out[path.name] = path.read_text(errors="ignore")
            if set(out) - set(self._script_pages(npc_id)):
                break
        return out

    def _script_pages(self, npc_id: int) -> dict[str, str]:
        if not hasattr(self, "_script_html"):
            self._script_html: dict[int, dict[str, str]] = {}
            for path in (self.data / "scripts").rglob("*.htm*"):
                if path.parent.name == "quests" or "quests" in path.parts:
                    continue  # the quests' pages are checked as quests
                m = re.match(r"(\d{5})\b", path.name)
                if m:
                    self._script_html.setdefault(int(m[1]), {})[path.name] = path.read_text(errors="ignore")
        return dict(self._script_html.get(npc_id, {}))

    def _scripted(self, npc_id: int) -> bool:
        """An AI or custom script names the NPC (it may answer the first talk itself)."""
        if not hasattr(self, "_script_text"):
            self._script_text = "\n".join(p.read_text(errors="ignore") for d in ("ai", "custom", "village_master", "quests")
                                          for p in (self.data / "scripts" / d).rglob("*.java"))
        return re.search(rf"\b{npc_id}\b", self._script_text) is not None

    # ------------------------------------------------------------------
    # Audit
    # ------------------------------------------------------------------

    def run(self) -> None:
        spawns = self.k._read("spawns")
        for village, (spawn_file, race) in self.places.items():
            rows = spawns[spawns["file"] == spawn_file]
            seen: set[int] = set()
            for r in rows.itertuples():
                if r.npc_id in seen:
                    continue
                seen.add(r.npc_id)
                self._npc(village, race, int(r.npc_id), r)
            self._quests(village, race, seen)

    def _issue(self, village: str, npc_id: int, problem: str, detail: str = "") -> None:
        self.issues.append(Issue(village, npc_id, self.k.npc_name(npc_id), problem, detail))

    def _task(self, village: str, race: int, npc_id: int, kind: str, spot, arg: str = "", level: int = 1) -> None:
        x, y, z = (0, 0, 0) if spot is None or pd.isna(spot.x) else (int(spot.x), int(spot.y), int(spot.z))
        self.tasks.append(Task(village, race, npc_id, self.k.npc_name(npc_id), kind, arg, level, x, y, z))

    def _npc(self, village: str, race: int, npc_id: int, spot) -> None:
        if npc_id not in self.k.npcs.index:
            self._issue(village, npc_id, "no_template", "spawned but has no NPC template")
            return
        npc = self.k.npcs.loc[npc_id]
        kind, name = str(npc["type"]), str(npc["name"])
        if kind in SKIPPED_TYPES:
            return
        pages = self._pages(npc_id, kind)
        if not pages and kind not in OWN_PAGES and not self._scripted(npc_id):
            self._issue(village, npc_id, "no_dialog", f"{kind}: no html in {HTML_FOLDER.get(kind, 'default')}/ or default/, no script")
        self._task(village, race, npc_id, "talk", spot)
        linked_buy: set[int] = set()
        sells = warehouse = teleports = buffs = False
        for file, html in pages.items():
            for bypass in BYPASS.findall(html):
                cmd, _, arg = bypass.strip().partition(" ")
                low = cmd.lower()
                if low in ("buy", "wear"):
                    linked_buy |= self._buy(village, npc_id, file, arg) if low == "buy" else set()
                elif low == "sell":
                    sells = True
                elif low in ("multisell", "exc_multisell"):
                    self._multisell_link(village, npc_id, file, arg)
                elif low == "chat":
                    page = f"{npc_id}.htm" if arg.strip() in ("", "0") else f"{npc_id}-{arg.strip()}.htm"
                    if page not in pages and page + "l" not in pages:
                        self._issue(village, npc_id, "missing_page", f"{file}: Chat {arg} -> {page}")
                elif low == "link":
                    if arg.strip() not in self._valid_links and not arg.strip().startswith("teleporter/"):
                        self._issue(village, npc_id, "link_not_allowed", f"{file}: Link {arg} (not in Link.VALID_LINKS)")
                    elif not (self.data / "html" / arg.strip()).is_file():
                        self._issue(village, npc_id, "missing_page", f"{file}: Link {arg}")
                elif low in ("depositp", "withdrawp"):
                    warehouse = True
                elif low in ("showteleports", "teleport") or low.startswith("goto"):
                    teleports = True
                elif low == "supportmagic":
                    buffs = True
            for quest in QUEST_BYPASS.findall(html):
                if quest not in self._registered:
                    self._issue(village, npc_id, "quest_not_registered", f"{file}: Quest {quest}")
        # a Manor Manager sells its seeds through the manor menu, not a Buy link
        own_lists = set() if name == "Manor Manager" else {int(x) for x in self.k.buylists_of(npc_id)["list_id"]}
        for list_id in sorted(own_lists - linked_buy):
            self._issue(village, npc_id, "buylist_not_linked", f"list {list_id} names this NPC but no dialog opens it")
        for list_id in sorted(linked_buy):
            self._task(village, race, npc_id, "shop", spot, str(list_id))
        if sells:
            self._task(village, race, npc_id, "sell", spot)
        if warehouse:
            self._task(village, race, npc_id, "warehouse", spot)
        if teleports or kind == "Teleporter":
            self._task(village, race, npc_id, "teleport", spot)
        if buffs or name == "Newbie Guide":
            self._task(village, race, npc_id, "buff", spot, level=6)

    def _buy(self, village: str, npc_id: int, file: str, arg: str) -> set[int]:
        if not arg.strip().isdigit():
            self._issue(village, npc_id, "bad_bypass", f"{file}: Buy {arg!r}")
            return set()
        list_id = int(arg)
        rows = self.k.buylists[self.k.buylists["list_id"] == list_id]
        if rows.empty:
            self._issue(village, npc_id, "missing_buylist", f"{file}: Buy {list_id} — no buylists/{list_id:07d}.xml")
            return set()
        if npc_id not in set(rows.iloc[0]["npc_ids"]):
            self._issue(village, npc_id, "buylist_npc_not_allowed", f"{file}: Buy {list_id} — the list does not name this NPC")
        for item_id, price in zip(rows["item_id"], rows["price"]):
            if int(item_id) not in self.k.items.index:
                self._issue(village, npc_id, "buylist_unknown_item", f"list {list_id}: item {item_id}")
            elif (pd.isna(price) or price <= 0) and self.k.item_price(int(item_id)) <= 0:
                self._issue(village, npc_id, "buylist_free_item", f"list {list_id}: {self.k.item_name(int(item_id))} ({item_id}) costs 0")
        return {list_id}

    def _multisell_link(self, village: str, npc_id: int, file: str, arg: str) -> None:
        if not arg.strip().isdigit():
            self._issue(village, npc_id, "bad_bypass", f"{file}: multisell {arg!r}")
            return
        list_id = int(arg)
        if list_id not in self._multisell:
            self._issue(village, npc_id, "missing_multisell", f"{file}: multisell {list_id}")
        elif -1 not in self._multisell[list_id] and npc_id not in self._multisell[list_id]:
            self._issue(village, npc_id, "multisell_npc_not_allowed", f"{file}: multisell {list_id} does not name this NPC")

    def _quests(self, village: str, race: int, npc_ids: set[int]) -> None:
        """A task per quest that starts at a village NPC, at its minimum level; unregistered scripts are issues."""
        quests = self.k.quests
        starting = quests[quests["start_npcs"].apply(lambda ids: bool(npc_ids & {int(i) for i in ids}))]
        for q in starting.itertuples():
            start = next(int(i) for i in q.start_npcs if int(i) in npc_ids)
            if q.script not in self._registered:
                self._issue(village, start, "quest_not_registered", f"{q.script} is not in QuestMasterHandler")
                continue
            races = {str(r).upper() for r in q.races}
            if races and RACE_ENUM[race] not in races:
                continue  # another race's quest: its start NPC only says no
            level = 1 if pd.isna(q.min_level) else int(q.min_level)
            self._task(village, race, start, "quest", None, str(int(q.id)), level)


def write(path: str, rows: list) -> None:
    if not rows:
        Path(path).write_text("")
        return
    with open(path, "w", newline="") as f:
        out = csv.DictWriter(f, fieldnames=[x.name for x in fields(rows[0])])
        out.writeheader()
        out.writerows(asdict(r) for r in rows)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--issues", default="village_issues.csv")
    p.add_argument("--tasks", default="village_tasks.csv")
    p.add_argument("--data", default=None, help="directory of the l2jc6_*.parquet tables (default: the repository root)")
    p.add_argument("--datapack", default=str(DATAPACK))
    p.add_argument("--only", nargs="*", help="villages / towns (default: all of them)")
    args = p.parse_args(argv)
    places = {n: PLACES[n] for n in args.only} if args.only else PLACES
    audit = VillageAudit(KbTables(args.data) if args.data else KbTables(), Path(args.datapack), places)
    audit.run()
    write(args.issues, audit.issues)
    write(args.tasks, audit.tasks)
    by_problem = pd.Series([i.problem for i in audit.issues]).value_counts() if audit.issues else {}
    print(f"{len(audit.issues)} issues", dict(by_problem))
    print(f"{len(audit.tasks)} tasks", dict(pd.Series([t.kind for t in audit.tasks]).value_counts()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

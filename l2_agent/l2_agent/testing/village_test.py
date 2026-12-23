"""
The live check of the NPCs of the starting villages and the towns, from the task list of ``village_audit``: per
village a fighter and a mystic of its race (the dwarves have no mystic), per town a human fighter and mystic, walk to each NPC as players and

* ``talk``: open its first dialog;
* ``shop``: open the buylist and buy one of its cheapest goods;
* ``sell``: sell what was bought back to a merchant (the adena must grow);
* ``warehouse``: deposit one bought item and take it out again;
* ``teleport``: open the teleport list (no teleport);
* ``buff``: get the Newbie Guide's buffs (level 8);
* ``quest``: take the quest at its minimum level, see it in the quest list, give it up.

The fighter does every task, the mystic only the quests and the buffs (the quests for mystics, the mystic buffs). A
quest a character is refused (race, class) only fails when no character of the village could take it. The tasks go
by level: the character is logged out, raised in the database (level and its experience) and logged in again.

Each result is a row of ``--out`` (village, account, kind, npc, arg, level, result, detail, seconds)::

    python -m l2_agent.testing.village_test prepare          # create the testers, adena, put them in their villages
    python -m l2_agent.testing.village_test run --tasks village_tasks.csv --out village_results.csv
    python -m l2_agent.testing.village_test run --only vtor01f ...   # some of them (vt<place>01<f|m>, see TESTERS)

The testers play as ordinary players (access level 0): a GM may use every multisell and would hide a broken one.
"""

from __future__ import annotations

import argparse
import csv
import logging
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from ..combat import Fighter
from ..config import STATE_DIR, CharacterConfig
from ..dialog import Talker, html_text
from ..errands import NEWBIE_BUFF_SKILLS
from ..geomap import GeoMap
from ..hunting import Hunter
from ..knowledge import DATA_DIR
from ..navigation import Navigator
from ..nicks import nick
from ..quests import QuestRunner
from ..session import Session, SessionConfig
from ..trade import ADENA, Trader
from ..travel import Traveller
from . import server
from .gm import MASTER, command
from .village_audit import DATAPACK, PLACES

MODEL = "checkpoints/agent/combat_policy.onnx"
ADENA_GIVEN = 3_000_000
#: account -> (village or town, race, starting class); the names say the place and f(ighter) / m(ystic). A town is
#: tested by humans.
_PLACES = {"ti": "Talking Island", "el": "Elven Village", "de": "Dark Elf Village", "or": "Orc Village",
           "dw": "Dwarven Village", "gn": "Gludin", "gl": "Gludio", "di": "Dion", "fl": "Floran", "gi": "Giran",
           "he": "Heine", "on": "Oren", "iv": "Ivory Tower", "hv": "Hunters Village", "ad": "Aden", "go": "Goddard",
           "ru": "Rune", "sc": "Schuttgart"}
_CLASSES = {0: (0, 10), 1: (18, 25), 2: (31, 38), 3: (44, 49), 4: (53, None)}
TESTERS = {f"vt{key}01{kind}": (place, PLACES[place][1], cls)
           for key, place in _PLACES.items()
           for kind, cls in zip("fm", _CLASSES[PLACES[place][1]]) if cls is not None}
MYSTIC_KINDS = {"quest", "buff"}
BUFF_LEVEL = 8
HEADER = ["village", "account", "kind", "npc_id", "npc_name", "arg", "level", "result", "detail", "seconds"]

log = logging.getLogger(__name__)


def experience(datapack: Path = DATAPACK) -> dict[int, int]:
    """Level -> the experience it starts at (``stats/players/experience.xml``)."""
    root = ET.parse(datapack / "stats" / "players" / "experience.xml").getroot()
    return {int(e.get("level")): int(e.get("tolevel")) for e in root.iter("experience")}


def start_spot(tasks: pd.DataFrame, place: str) -> tuple[int, int, int]:
    """Next to the place's gatekeeper (else its first NPC with a fixed spawn), where players arrive."""
    here = tasks[(tasks["village"] == place) & (tasks["x"] != 0)]
    gate = here[here["kind"] == "teleport"]
    row = (gate if len(gate) else here).iloc[0]
    return int(row["x"]) + 60, int(row["y"]), int(row["z"])


@dataclass
class Result:
    ok: str  # ok | fail | refused
    detail: str = ""


class VillageTester:
    """One test character going through the tasks of its village."""

    def __init__(self, account: str, geomap: GeoMap | None):
        self.account = account
        self.place, self.race, self.class_id = TESTERS[account]
        self.name = nick(account)
        self.geomap = geomap
        self.session: Session | None = None
        #: item id -> merchant it was bought from (the goods to sell and to store)
        self.bought: dict[int, int] = {}

    # ------------------------------------------------------------------
    # Login and level
    # ------------------------------------------------------------------

    def log_in(self) -> None:
        create = dict(name=self.name, race=self.race, female=False, class_id=self.class_id, hair_style=1, hair_color=1, face=0)
        s = Session(SessionConfig(account=self.account, password=self.account + "pw", model=MODEL, create=create))
        s.connect()
        s.idle(2.0)
        nav = Navigator(s, geomap=self.geomap)
        talker, fighter = Talker(s), Fighter(s, nav)
        traveller = Traveller(s, nav, talker, fighter)
        self.session, self.talker, self.traveller = s, talker, traveller
        self.trader = Trader(s, traveller, talker)
        self.quests = QuestRunner(s, traveller, talker, Hunter(s, traveller, fighter, CharacterConfig()))

    def log_out(self) -> None:
        if self.session is not None:
            self.session.close()
            self.session = None
            time.sleep(4.0)  # the server saves the character on its way out

    def set_level(self, level: int, exp: dict[int, int]) -> None:
        """Log out, raise the character in the database (never lower it) and log in again."""
        self.log_out()
        server.sql(f"UPDATE characters SET level={level}, exp={exp[level]} WHERE char_name='{self.name}' "
                   f"AND online=0 AND level<{level}")
        self.log_in()

    # ------------------------------------------------------------------
    # Tasks
    # ------------------------------------------------------------------

    def do(self, task: dict) -> Result:
        return getattr(self, task["kind"])(int(task["npc_id"]), str(task["arg"]))

    def talk(self, npc_id: int, _arg: str) -> Result:
        dialog = self.traveller.visit(npc_id, timeout=300)
        if dialog is None:
            return Result("fail", "no dialog")
        text = html_text(dialog.html)
        if "nothing to say" in text.lower():
            return Result("fail", "npcdefault: " + text[:120])
        return Result("ok", text[:120])

    def shop(self, npc_id: int, arg: str) -> Result:
        s, list_id = self.session, int(arg)
        shop = self.trader.open_list(npc_id, list_id)
        if shop is None:
            return Result("fail", "the list did not open")
        if not shop["items"]:
            return Result("fail", "the list is empty")
        known = s.knowledge.tables.buylists[s.knowledge.tables.buylists["list_id"] == list_id]
        detail = f"{len(shop['items'])} goods (datapack {len(known)})"
        for item in sorted(shop["items"], key=lambda i: i["price"]):
            if item["item_id"] in self.bought or item["price"] > s.adena:
                continue
            got = self.trader.buy(npc_id, {item["item_id"]: 1}, list_id=list_id)
            if got.get(item["item_id"]):
                self.bought[item["item_id"]] = npc_id
                return Result("ok", f"{detail}; bought {s.knowledge.item_name(item['item_id'])} for {item['price']}")
            return Result("fail", f"{detail}; buying {s.knowledge.item_name(item['item_id'])} failed: {self._messages()}")
        return Result("ok", f"{detail}; all already bought elsewhere")

    def sell(self, npc_id: int, _arg: str) -> Result:
        s = self.session
        goods = [i for i in self.bought if s.item_count(i) and s.knowledge.tables.items.at[i, "is_sellable"] is not False]
        shop = self.trader._open(npc_id, r"_Sell\b|\bsell\b", "sell_list")
        if shop is None:
            return Result("fail", "the sell list did not open")
        # the server's list, not the client's inventory: that may still show an item sold before
        listed = {int(i["item_id"]) for i in shop["items"] if i["price"] > 0}
        goods = [i for i in goods if i in listed]
        if not goods:
            return Result("ok", "nothing bought to sell (list only)")
        keep = {int(i["item_id"]) for i in s.char.items} - {goods[0]}
        earned = self.trader.sell(npc_id, keep)
        return Result("ok", f"sold {s.knowledge.item_name(goods[0])} for {earned}") if earned > 0 \
            else Result("fail", f"no adena for {s.knowledge.item_name(goods[0])}: {self._messages()}")

    def warehouse(self, npc_id: int, _arg: str) -> Result:
        s = self.session
        goods = [i for i in self.bought if s.item_count(i) and s.knowledge.tables.items.at[i, "is_depositable"] is not False]
        if not goods:
            return Result("fail", "nothing to store")
        # all of them: the client's inventory may still show a sold item, the deposit list of the server does not
        stored = self.trader.deposit(npc_id, set(goods))
        if not stored:
            return Result("fail", f"deposit failed: {self._messages()}")
        if not self.trader.withdraw(npc_id, {stored[0]}):
            return Result("fail", f"withdraw failed: {self._messages()}")
        return Result("ok", f"{s.knowledge.item_name(stored[0])} stored and taken back")

    def teleport(self, npc_id: int, _arg: str) -> Result:
        dialog = self.traveller.visit(npc_id, timeout=300)
        for _ in range(2):
            if dialog is None:
                return Result("fail", "no dialog")
            places = [lk for lk in dialog.links if re.search(r"goto|teleport_request|_teleport\b", lk.command, re.I)]
            if places:
                return Result("ok", f"{len(places)} destinations: " + ", ".join(lk.text for lk in places[:4]))
            link = self.talker.choose(dialog, r"showTeleports", r"teleport")
            dialog = self.talker.follow(link) if link else None
        return Result("fail", "no destinations shown")

    def buff(self, npc_id: int, _arg: str) -> Result:
        s = self.session
        dialog = self.traveller.visit(npc_id, timeout=300)
        for _ in range(3):
            link = self.talker.choose(dialog, r"_SupportMagic$", r"SupportMagic")
            if link is None:
                break
            asked = time.time()
            dialog = self.talker.follow(link, expect=lambda: self._buffed() or (s.dialog is not None and s.dialog.received >= asked)) or dialog
            if self._buffed():
                break
        s.wait_until(self._buffed, 3.0)
        got = sorted(b["skill_id"] for b in s.char.buffs if b["skill_id"] in NEWBIE_BUFF_SKILLS)
        return Result("ok", f"buffs {got}") if got else Result("fail", "no buffs; " + (html_text(dialog.html)[:120] if dialog else "no dialog"))

    def quest(self, npc_id: int, arg: str) -> Result:
        quest_id = int(arg)
        runner = self.quests
        facts = runner.book.facts(quest_id)
        runner.refresh()
        if runner.started(quest_id):
            self.talker.abort_quest(quest_id)
        dialog = runner.advance(npc_id, facts)
        runner.refresh()
        text = html_text(dialog.html)[:160] if dialog is not None else "no dialog"
        if runner.started(quest_id):
            self.talker.abort_quest(quest_id)
            return Result("ok", f"started: {text}")
        return Result("refused", text)

    def _buffed(self) -> bool:
        return any(b["skill_id"] in NEWBIE_BUFF_SKILLS for b in self.session.char.buffs)

    def _messages(self) -> list:
        return [m for _, m in self.session.system_messages[-3:]]


def plan(tasks: pd.DataFrame, account: str) -> pd.DataFrame:
    """The tasks of ``account`` in the order it does them: by level, the shops before the sales and the warehouse."""
    place, _race, class_id = TESTERS[account]
    mine = tasks[tasks["village"] == place].copy()
    if class_id not in (0, 18, 31, 44, 53):
        mine = mine[mine["kind"].isin(MYSTIC_KINDS)]
    mine.loc[mine["kind"] == "buff", "level"] = BUFF_LEVEL
    order = {"talk": 0, "teleport": 1, "shop": 2, "sell": 3, "warehouse": 4, "buff": 5, "quest": 6}
    mine["order"] = mine["kind"].map(order)
    return mine.sort_values(["level", "order"])


def run_one(account: str, tasks_csv: str, out_csv: str) -> int:
    logging.basicConfig(level=logging.WARNING, format=f"%(asctime)s {account} %(levelname)s %(message)s", datefmt="%H:%M:%S")
    tasks = plan(pd.read_csv(tasks_csv, dtype={"arg": str}).fillna({"arg": ""}), account)
    exp = experience()
    tester = VillageTester(account, GeoMap() if (DATA_DIR / "l2jc6_geodata.parquet").exists() else None)
    tester.log_in()
    level = tester.session.char.level
    new = not Path(out_csv).exists() or Path(out_csv).stat().st_size == 0  # a killed tester may leave it empty
    if not new:  # a restarted tester goes on after the tasks it already wrote
        done = pd.read_csv(out_csv, dtype={"arg": str}).fillna({"arg": ""})
        seen = set(zip(done["kind"], done["npc_id"].astype(int), done["arg"].astype(str)))
        tasks = tasks[[(k, int(n), str(a)) not in seen for k, n, a in zip(tasks["kind"], tasks["npc_id"], tasks["arg"])]]
    with open(out_csv, "a", newline="") as f:
        out = csv.writer(f)
        if new:
            out.writerow(HEADER)
            f.flush()
        try:
            for t in tasks.to_dict("records"):
                if int(t["level"]) > level:
                    level = int(t["level"])
                    tester.set_level(level, exp)
                began = time.time()
                try:
                    r = tester.do(t)
                except Exception as e:  # one broken task must not end the village
                    log.exception("task %s", t)
                    r = Result("fail", f"error: {e!r}"[:200])
                    tester.log_out()
                    tester.log_in()
                row = [t["village"], account, t["kind"], t["npc_id"], t["npc_name"], t["arg"], level, r.ok,
                       r.detail.replace("\n", " "), round(time.time() - began, 1)]
                out.writerow(row)
                f.flush()
                print(*row, sep=" | ", flush=True)
        finally:
            tester.log_out()
    return 0


def prepare(accounts: list[str], tasks_csv: str) -> None:
    """Create the testers (level 1), give them adena as a GM for a moment, put them next to their place's gatekeeper."""
    tasks = pd.read_csv(tasks_csv)
    for account in accounts:
        tester = VillageTester(account, None)
        tester.log_in()
        tester.log_out()
        assert server.set_access(tester.name, MASTER), tester.name
        tester.log_in()
        command(tester.session, f"create_item {ADENA} {ADENA_GIVEN}", 2.0)
        print(account, tester.name, "adena", tester.session.adena, flush=True)
        tester.log_out()
        x, y, z = start_spot(tasks, tester.place)
        assert server.set_position(tester.name, x, y, z, access_level=0), tester.name


def run(accounts: list[str], tasks_csv: str, out_dir: Path, parallel: int) -> None:
    """
    One process per tester, at most ``parallel`` at a time (each takes 0.4-0.7 GB); each writes its own result file
    ``<out_dir>/<account>.csv``.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    (STATE_DIR / "village.pid").write_text(str(os.getpid()))
    procs, waiting = {}, list(accounts)
    try:
        while waiting or any(p.poll() is None for p in procs.values()):
            if waiting and sum(p.poll() is None for p in procs.values()) < parallel:
                account = waiting.pop(0)
                log_file = open(out_dir / f"{account}.log", "a")
                procs[account] = subprocess.Popen(
                    [sys.executable, "-u", "-W", "ignore", "-m", "l2_agent.testing.village_test", "one", "--account",
                     account, "--tasks", tasks_csv, "--out", str(out_dir / f"{account}.csv")],
                    stdout=log_file, stderr=subprocess.STDOUT)
            time.sleep(5.0)
        print({a: p.returncode for a, p in procs.items()})
    except KeyboardInterrupt:
        for p in procs.values():
            p.terminate()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("prepare", "run", "one"))
    parser.add_argument("--only", nargs="*", default=None, help="accounts (default: all testers)")
    parser.add_argument("--account", help="for 'one'")
    parser.add_argument("--tasks", default="village_tasks.csv")
    parser.add_argument("--parallel", type=int, default=10, help="testers at a time ('run')")
    parser.add_argument("--out", default=str(STATE_DIR / "village"), help="result directory ('run') or file ('one')")
    args = parser.parse_args()
    accounts = args.only or list(TESTERS)
    if args.what == "prepare":
        prepare(accounts, args.tasks)
    elif args.what == "run":
        run(accounts, args.tasks, Path(args.out), args.parallel)
    else:
        raise SystemExit(run_one(args.account, args.tasks, args.out))

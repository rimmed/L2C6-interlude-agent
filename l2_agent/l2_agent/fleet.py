"""
A fleet of autonomous agents, each its own process (``python -m l2_agent``) with its own account and character (with
``--alts N`` each has N more characters on accounts of their own and changes between them):
``--count`` agents of each race of ``--races`` in its starting village, half fighters, half mystics (dwarves are all
fighters), started a few seconds apart in turn over the races and restarted when one crashes; one that reached its
goal level exits and stays out. ``--status`` prints the fleet's report from the agents' status files.

Usage (from ``l2_agent/``)::

    python -m l2_agent.fleet --count 16                 # accounts aifleet01..16 (humans), logs in checkpoints/agent/fleet/
    python -m l2_agent.fleet --races human,elf,darkelf,orc,dwarf --count 50 --prefix ai   # aihu01.., aiel01.., ...
    python -m l2_agent.fleet --status --prefix ai       # level, step, adena, deaths, last update of each agent
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time

from .config import STATE_DIR
from .nicks import nick

FLEET_DIR = STATE_DIR / "fleet"
CLASSES = {0: "Fighter", 10: "Mystic", 18: "Elven Fighter", 25: "Elven Mystic", 31: "Dark Fighter", 38: "Dark Mystic",
           44: "Orc Fighter", 49: "Orc Mystic", 53: "Dwarf Fighter"}
#: race -> (fighter class, mystic class or None, account code, name part)
RACE_CLASSES = {"human": (0, 10, "hu", "Hum"), "elf": (18, 25, "el", "Elf"), "darkelf": (31, 38, "de", "DElf"),
                "orc": (44, 49, "or", "Orc"), "dwarf": (53, None, "dw", "Dwf")}


def accounts(count: int, prefix: str, races: list[str] | None = None) -> list[tuple[str, str, int]]:
    """
    (account, character name, class id) of the fleet: odd indexes fighters, even ones mystics. Without ``races`` the
    Talking Island fleet of before (aifleet01 AiFighter01, aifleet02 AiMystic02 ...); with them ``count`` agents of
    each race, in turn over the races (aihu01 AiHumF01, aiel01 AiElfF01, ... aihu02 AiHumM02 ...).
    """
    if not races:
        out = []
        for i in range(1, count + 1):
            class_id = 0 if i % 2 else 10
            out.append((f"{prefix}{i:02d}", f"Ai{CLASSES[class_id]}{i:02d}", class_id))
        return out
    out = []
    for i in range(1, count + 1):
        for race in races:
            fighter, mystic, code, part = RACE_CLASSES[race]
            class_id = fighter if i % 2 or mystic is None else mystic
            out.append((f"{prefix}{code}{i:02d}", f"Ai{part}{'F' if class_id == fighter else 'M'}{i:02d}", class_id))
    return out


def alts(account: str, class_id: int, count: int) -> list[str]:
    """The ``--character`` arguments of an agent's further characters: accounts <account>b, c, ... of other classes."""
    others = [c for c in CLASSES if c != class_id]
    start = others.index(next((c for c in others if c > class_id), others[0]))
    out = []
    for i in range(count):
        name = f"{account}{chr(ord('b') + i)}"
        out += ["--character", f"{name},{name}pw,{nick(name)},{others[(start + i) % len(others)]}"]
    return out


class Forked:
    """An agent forked from the fleet process, with the part of ``subprocess.Popen`` the fleet uses."""

    def __init__(self, pid: int):
        self.pid = pid
        self.returncode: int | None = None

    def poll(self) -> int | None:
        if self.returncode is None:
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                self.returncode = -os.WTERMSIG(status) if os.WIFSIGNALED(status) else os.WEXITSTATUS(status)
        return self.returncode

    def terminate(self) -> None:
        if self.returncode is None:
            os.kill(self.pid, signal.SIGTERM)


def preload() -> None:
    """
    What every agent reads at its start, read once in the fleet process: the agents forked from it share these pages
    (about 300 MB an agent otherwise). The model and the geodata file each agent opens itself.
    """
    from l2_client.tools.data import item_data, npc_data, skill_data

    from . import agent  # noqa: F401 - the agent's modules
    from .knowledge import Knowledge
    from .session import DATAPACK

    npc_data.load_npc_names(str(DATAPACK / "npcs"))
    item_data.load_item_data(str(DATAPACK / "items"))
    skill_data.load_skill_data(str(DATAPACK / "skills"))
    Knowledge.shared().preload()


def start(account: str, name: str, class_id: int, extra: list[str], fork: bool = False) -> subprocess.Popen | Forked:
    FLEET_DIR.mkdir(parents=True, exist_ok=True)
    argv = ["--account", account, "--password", account + "pw", "--name", name, "--class-id", str(class_id), *extra]
    if fork:
        sys.stdout.flush()
        pid = os.fork()
        if pid:
            return Forked(pid)
        code = 1
        try:  # the agent: its log as stdout / stderr, the default signals, its own main
            fd = os.open(FLEET_DIR / f"{account}.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
            os.dup2(fd, 1)
            os.dup2(fd, 2)
            os.close(fd)
            signal.signal(signal.SIGINT, signal.SIG_DFL)
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
            from .__main__ import main as agent_main

            code = agent_main(argv)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
        except BaseException:
            import traceback

            traceback.print_exc()
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(code or 0)
    log = open(FLEET_DIR / f"{account}.log", "a")
    return subprocess.Popen([sys.executable, "-m", "l2_agent", *argv], stdout=log, stderr=subprocess.STDOUT)


def run(args) -> int:
    fleet = accounts(args.count, args.prefix, [r for r in args.races.split(",") if r] if args.races else None)
    if args.nicks:
        fleet = [(account, nick(account), class_id) for account, _, class_id in fleet]
    extra = {account: [*args.extra, *alts(account, class_id, args.alts)] for account, _, class_id in fleet}
    procs: dict[str, subprocess.Popen | Forked] = {}
    restarts: dict[str, int] = {}
    if args.fork:
        preload()

    def stop(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)  # a kill of the fleet stops its agents too (forked ones would be orphans)
    try:
        for account, name, class_id in fleet:
            procs[account] = start(account, name, class_id, extra[account], args.fork)
            print(f"started {account} {name} ({CLASSES[class_id]})", flush=True)
            time.sleep(args.stagger)
        while procs:
            time.sleep(10)
            for account, name, class_id in fleet:
                proc = procs.get(account)
                if proc is None or proc.poll() is None:
                    continue
                status = _status(account)
                if proc.returncode == 0 and status and status.get("level", 0) >= args.goal:
                    print(f"{account} reached level {status['level']}: done", flush=True)
                    del procs[account]
                    continue
                if proc.returncode == -signal.SIGTERM:  # stopped on purpose (to load new code): straight back
                    print(f"{account} stopped: restart", flush=True)
                    procs[account] = start(account, name, class_id, extra[account], args.fork)
                    continue
                restarts[account] = restarts.get(account, 0) + 1
                if restarts[account] > args.max_restarts:
                    print(f"{account} exited {proc.returncode} too often: left out", flush=True)
                    del procs[account]
                    continue
                print(f"{account} exited {proc.returncode}: restart {restarts[account]}", flush=True)
                time.sleep(args.restart_delay)
                procs[account] = start(account, name, class_id, extra[account], args.fork)
    except KeyboardInterrupt:
        for proc in procs.values():
            proc.terminate()
    return 0


def _status(account: str) -> dict | None:
    path = STATE_DIR / "status" / f"{account}.json"
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def report(prefix: str) -> int:
    now = time.time()
    rows = []
    for path in sorted((STATE_DIR / "status").glob(f"{prefix}*.json")):
        st = json.loads(path.read_text())
        hours = (now - st.get("started", now)) / 3600
        rows.append((st["account"], st.get("name", ""), CLASSES.get(st.get("class_id"), st.get("class_id")),
                     st.get("level"), st.get("area"), "/".join(str(x) for x in st.get("step", [])), st.get("result", ""),
                     st.get("adena"), st.get("deaths"), len(st.get("done_quests", [])), st.get("skills"),
                     f"{hours:.1f}h", f"{now - st.get('time', now):.0f}s"))
    head = ("account", "name", "class", "lvl", "area", "step", "result", "adena", "deaths", "quests", "skills",
            "playing", "updated")
    widths = [max(len(str(r[i])) for r in [head, *rows]) for i in range(len(head))]
    for r in [head, *rows]:
        print("  ".join(str(v).ljust(w) for v, w in zip(r, widths)))
    if rows:
        levels = [r[3] or 0 for r in rows]
        print(f"\n{len(rows)} agents, levels {min(levels)}-{max(levels)}, mean {sum(levels) / len(levels):.1f}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--count", type=int, default=16, help="agents (of each race with --races)")
    p.add_argument("--races", default="", help="comma separated: human,elf,darkelf,orc,dwarf (default: the old "
                                               "Talking Island fleet)")
    p.add_argument("--prefix", default="aifleet")
    p.add_argument("--nicks", action="store_true", help="names like players choose them instead of AiHumF01")
    p.add_argument("--alts", type=int, default=0, help="further characters of each agent")
    p.add_argument("--goal", type=int, default=20)
    p.add_argument("--stagger", type=float, default=5.0, help="seconds between the starts")
    p.add_argument("--restart-delay", type=float, default=20.0)
    p.add_argument("--max-restarts", type=int, default=20)
    p.add_argument("--status", action="store_true", help="print the fleet's report and exit")
    p.add_argument("--no-fork", dest="fork", action="store_false",
                   help="start each agent as its own python (default: forked from the fleet, sharing its data)")
    p.add_argument("extra", nargs="*", help="more arguments for each agent (after --)")
    args = p.parse_args(argv)
    return report(args.prefix) if args.status else run(args)


if __name__ == "__main__":
    raise SystemExit(main())

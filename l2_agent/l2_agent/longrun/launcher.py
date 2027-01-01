"""The processes of a run: an agent each, one society for all of them, and what the machine has left."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from ..config import STATE_DIR


@dataclass(frozen=True)
class Player:
    """
    One agent of the run: its account in our files and the agent's name, which is its persona's too. Without a password
    the agent has made its account and its character by itself, or does so at its first login (:mod:`l2_agent.newcomer`).
    """

    account: str
    name: str
    password: str = ""

    @classmethod
    def read(cls, rows: list[dict]) -> list["Player"]:
        """
        From a list like the load test's ``plan.json`` (more fields are welcome). A row with a ``name`` is a character
        that exists; one with the ``account`` alone is an agent that sees to it all by itself.
        """
        return [cls(r["account"], r["name"], r.get("password") or r["account"] + "pw") if r.get("name")
                else cls(r["account"], r["account"]) for r in rows]

    def args(self) -> list[str]:
        """Of ``python -m l2_agent``."""
        login = ["--account", self.account, "--password", self.password] if self.password else []
        return [*login, "--agent", self.name]


@dataclass(frozen=True)
class Machine:
    """What is left of the machine, and what the run's processes take (MB)."""

    available_mb: int
    disk_mb: int
    load1: float
    rss_mb: int = 0
    total_mb: int = 0
    #: the idle share of the processor since the last look
    cpu_idle: float = 1.0


class Launcher:
    """Starts the processes in the current folder, a log file each under ``<STATE_DIR>/logs``."""

    def __init__(self, society_args: list[str], agent_args: list[str] | None = None, logs: Path | None = None):
        self.society_args = society_args
        self.agent_args = agent_args or []
        self.logs = logs or STATE_DIR / "logs"
        self._cpu = _cpu_times()

    def agent(self, player: Player) -> subprocess.Popen:
        return self._start(player.account, ["l2_agent", *player.args(), "--mind", *self.agent_args])

    def society(self, players: list[Player]) -> subprocess.Popen:
        return self._start("society", ["l2_agent.society", "run", *(p.account for p in players), *self.society_args])

    def tidy(self) -> subprocess.Popen:
        """Puts the logs of the days before away (:mod:`l2_agent.store.logkeeper`)."""
        return self._start("tidy", ["l2_agent.store", "tidy"])

    def _start(self, name: str, module: list[str]) -> subprocess.Popen:
        self.logs.mkdir(parents=True, exist_ok=True)
        with open(self.logs / f"{name}.log", "ab") as log:
            # a session of its own: Ctrl-C in the terminal is for the supervisor, which lets the agents log out
            # -OO: without the docstrings, about 2 MB of every process
            return subprocess.Popen([sys.executable, "-OO", "-W", "ignore", "-m", *module], stdout=log,
                                    stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)

    def machine(self, pids: list[int]) -> Machine:
        memory = {line.split(":")[0]: int(line.split()[1]) // 1024
                  for line in Path("/proc/meminfo").read_text().splitlines() if line.startswith("Mem")}
        before, self._cpu = self._cpu, _cpu_times()
        idle, whole = (b - a for a, b in zip(before, self._cpu))
        return Machine(memory.get("MemAvailable", 0), shutil.disk_usage(".").free // 2**20, os.getloadavg()[0],
                       sum(map(_rss, pids)), memory.get("MemTotal", 0), idle / whole if whole > 0 else 1.0)

    @staticmethod
    def stop_left(players: list[Player], wait_s: float = 20.0) -> list[int]:
        """
        Ends what a supervisor that died has left in this folder: its agents (a second login would throw them out
        anyway) and its society. Only processes of this folder and of these accounts.
        """
        here, accounts, left = os.getcwd(), {p.account for p in players}, []
        for d in Path("/proc").iterdir():
            if not d.name.isdigit() or int(d.name) == os.getpid():
                continue
            try:
                args = (d / "cmdline").read_bytes().decode(errors="replace").split("\0")
                if os.readlink(d / "cwd") != here:
                    continue
            except OSError:
                continue
            if "l2_agent.society" in args and accounts & set(args) or _account(args) in accounts:
                left.append(int(d.name))
        for how in (signal.SIGTERM, signal.SIGKILL):
            for pid in left:
                try:
                    os.kill(pid, how)
                except ProcessLookupError:
                    pass
            until = time.time() + wait_s
            while time.time() < until and any(Path(f"/proc/{pid}").exists() for pid in left):
                time.sleep(0.5)
        return left


def _account(args: list[str]) -> str:
    """Whose process it is by its command line, "": not an agent's."""
    # who made its account by itself has only an --agent
    flag = "--account" if "--account" in args else "--agent" if "l2_agent" in args else ""
    return args[args.index(flag) + 1] if flag in args[:-1] else ""


def _cpu_times() -> tuple[int, int]:
    """(idle, all) ticks of the processor so far."""
    try:
        t = [int(x) for x in Path("/proc/stat").read_text().split("\n", 1)[0].split()[1:9]]
    except (OSError, ValueError):
        return 0, 0
    return t[3] + t[4], sum(t)


def _rss(pid: int) -> int:
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS"):
                return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 0

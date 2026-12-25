"""The processes of a run: an agent each, one society for all of them, and what the machine has left."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from ..config import STATE_DIR


@dataclass(frozen=True)
class Player:
    """One agent of the run: its account and its character's name (its persona's too)."""

    account: str
    name: str
    password: str = ""

    @classmethod
    def read(cls, rows: list[dict]) -> list["Player"]:
        """From a list like the load test's ``plan.json`` (more fields are welcome)."""
        return [cls(r["account"], r["name"], r.get("password") or r["account"] + "pw") for r in rows]


@dataclass(frozen=True)
class Machine:
    """What is left of the machine, and what the run's processes take (MB)."""

    available_mb: int
    disk_mb: int
    load1: float
    rss_mb: int = 0


class Launcher:
    """Starts the processes in the current folder, a log file each under ``<STATE_DIR>/logs``."""

    def __init__(self, society_args: list[str], agent_args: list[str] | None = None, logs: Path | None = None):
        self.society_args = society_args
        self.agent_args = agent_args or []
        self.logs = logs or STATE_DIR / "logs"

    def agent(self, player: Player) -> subprocess.Popen:
        return self._start(player.account, ["l2_agent", "--account", player.account, "--password", player.password,
                                            "--agent", player.name, "--mind", *self.agent_args])

    def society(self, players: list[Player]) -> subprocess.Popen:
        return self._start("society", ["l2_agent.society", "run", *(p.account for p in players), *self.society_args])

    def _start(self, name: str, module: list[str]) -> subprocess.Popen:
        self.logs.mkdir(parents=True, exist_ok=True)
        with open(self.logs / f"{name}.log", "ab") as log:
            # a session of its own: Ctrl-C in the terminal is for the supervisor, which lets the agents log out
            return subprocess.Popen([sys.executable, "-W", "ignore", "-m", *module], stdout=log,
                                    stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)

    @staticmethod
    def machine(pids: list[int]) -> Machine:
        available = next((int(line.split()[1]) // 1024 for line in Path("/proc/meminfo").read_text().splitlines()
                          if line.startswith("MemAvailable")), 0)
        return Machine(available, shutil.disk_usage(".").free // 2**20, os.getloadavg()[0], sum(map(_rss, pids)))


def _rss(pid: int) -> int:
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS"):
                return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 0

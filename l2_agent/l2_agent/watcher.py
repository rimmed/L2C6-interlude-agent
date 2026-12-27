"""
Watches running agents and checks that what they do takes effect, from their action journals (:mod:`journal`). When
an action keeps failing it stops the agents and writes an incident: the action, the packets around it and the
system messages, so the missing or wrong packet can be found and fixed before the agents go on.

Usage (from ``l2_agent/``)::

    python -m l2_agent.watcher --prefix hum --pid-file checkpoints/agent/hum.pid   # stops that fleet on an incident
    python -m l2_agent.watcher --prefix hum --observe                              # only reports
    python -m l2_agent.watcher --prefix hum --summary                              # how each action went so far

Exit codes: 0 the agents ended by themselves, 3 an incident (its file is printed).
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import signal
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import STATE_DIR

JOURNAL_DIR = STATE_DIR / "journal"
INCIDENTS = STATE_DIR / "incidents"
#: signatures already looked at that need no stop, one per line (``#`` comments)
KNOWN = STATE_DIR / "watcher_known.txt"

#: kind -> failures in a row of the same thing by one character that stop the agents
IN_A_ROW = {"link": 3, "buy": 2, "sell": 2, "deposit": 2, "withdraw": 2, "learn": 2, "teleport": 2, "equip": 2,
            "revive": 2, "talk": 2, "quest": 2, "class": 1, "item": 2, "recipe": 2, "recipe_forget": 2, "crystallize": 2, "craft": 2, "walk": 4, "hunt": 3, "step": 4}
#: ... or this many characters with the same failure
CHARACTERS = 3
#: a character without a line in its journal for this long, or without new experience for that long
SILENT_S, NO_EXP_S = 900.0, 5400.0
#: deaths within the window that count as a death loop
DEATHS, DEATH_WINDOW_S = 6, 1800.0
#: the same step, all over within this time, so often in a row: it goes round in circles, whatever the steps say
ROUNDS, ROUND_S = 8, 20.0


def key_of(line: dict) -> str:
    """What the action was about, so that repeats of the same thing are counted together."""
    kind = line["kind"]
    if kind == "link":
        command = line.get("command", "")
        parts = command.split("_", 2)
        return f"{line.get('npc')}:{parts[2] if command.startswith('npc_') and len(parts) > 2 else command}"
    if kind == "walk":
        x, y = line["to"][:2]
        return f"{round(x / 500) * 500},{round(y / 500) * 500}"
    if kind == "hunt":
        return ",".join(map(str, line.get("monsters", []))) or "any"
    if kind == "step":
        return "/".join(map(str, line.get("step", [])[:2]))
    if kind == "buy":
        return f"{line.get('npc')}:{','.join(line.get('items', {}))}"
    return str(line.get("npc", line.get("item", line.get("quest", ""))))


@dataclass
class Incident:
    signature: str
    reason: str
    lines: list[dict]


@dataclass
class Character:
    """What the watcher remembers of one character."""

    offset: int = 0
    last: float = 0.0
    finished: bool = False
    exp: int = -1
    exp_at: float = 0.0
    rounds: tuple[str, int] = ("", 0)
    in_a_row: collections.Counter = field(default_factory=collections.Counter)
    deaths: collections.deque = field(default_factory=lambda: collections.deque(maxlen=DEATHS))


class Watcher:
    """Reads the journals and decides when something is broken."""

    def __init__(self, prefix: str, journal_dir: Path = JOURNAL_DIR, known: Path = KNOWN, from_start: bool = False):
        self.prefix, self.dir, self.known_path, self.from_start = prefix, journal_dir, known, from_start
        self.characters: dict[str, Character] = {}
        #: (kind, status) -> count
        self.stats: collections.Counter = collections.Counter()
        self.reasons: collections.Counter = collections.Counter()
        self.failed: dict[str, dict[str, dict]] = collections.defaultdict(dict)
        self.unknown: dict[str, dict] = {}
        self.started = time.time()

    def known(self) -> set[str]:
        if not self.known_path.exists():
            return set()
        return {ln.split("#")[0].strip() for ln in self.known_path.read_text().splitlines()} - {""}

    def poll(self) -> list[Incident]:
        """Read what is new in the journals; the incidents it shows."""
        found = []
        for path in sorted(p for pre in self.prefix.split(",") for p in self.dir.glob(f"{pre}*.jsonl")):
            char = self.characters.get(path.stem)
            if char is None:
                char = self.characters[path.stem] = Character(offset=0 if self.from_start else path.stat().st_size)
                char.finished = not self.from_start and _finished(path)  # before the watcher came
            with open(path, "rb") as f:
                f.seek(char.offset)
                for raw in f:
                    if not raw.endswith(b"\n"):
                        break  # still being written
                    char.offset += len(raw)
                    try:
                        found += self.take(path.stem, char, json.loads(raw))
                    except (ValueError, KeyError):
                        continue
        known = self.known()
        return [i for i in found if i.signature not in known]

    def take(self, account: str, char: Character, line: dict) -> list[Incident]:
        kind, status, at = line["kind"], line["status"], line["time"]
        char.last = at
        char.finished = kind == "finished"
        if kind == "unknown_packet":
            self.unknown.setdefault(line["opcode"], line)
            return []
        self.stats[kind, status] += 1
        if status != "ok":
            self.reasons[f"{kind} {status}: {line.get('reason', '')}"] += 1
        out = []
        if kind == "step" and line.get("exp", 0) != char.exp:
            char.exp, char.exp_at = line.get("exp", 0), at
        if kind == "step" and char.exp_at and at - char.exp_at > NO_EXP_S:
            out.append(Incident(f"no-exp:{key_of(line)}", f"{account}: no experience for {(at - char.exp_at) / 60:.0f} min", [line]))
            char.exp_at = at
        if kind == "step":
            key = key_of(line)
            again = char.rounds[1] + 1 if char.rounds[0] == key else 1
            char.rounds = (key, again if line.get("seconds", 0.0) < ROUND_S else 0)
            if char.rounds[1] == ROUNDS:
                out.append(Incident(f"circle:{key}", f"{account}: {ROUNDS} times at once after each other", [line]))
        if kind == "revive":
            char.deaths.append(at)
            if len(char.deaths) == DEATHS and at - char.deaths[0] < DEATH_WINDOW_S:
                out.append(Incident(f"deaths:{account}", f"{account}: {DEATHS} deaths in {(at - char.deaths[0]) / 60:.0f} min",
                                    [line]))
                char.deaths.clear()
        if kind == "walk" and "talk" in line.get("within", []):
            return out  # the talk judges it
        signature = f"{kind}:{key_of(line)}"
        if status == "ok":
            char.in_a_row.pop(signature, None)
            self.failed.get(signature, {}).pop(account, None)
        elif status == "failed" and kind in IN_A_ROW:
            char.in_a_row[signature] += 1
            self.failed[signature][account] = line
            if char.in_a_row[signature] >= IN_A_ROW[kind]:
                out.append(Incident(signature, f"{account}: {char.in_a_row[signature]} times in a row: {line.get('reason')}",
                                    [line]))
                char.in_a_row[signature] = 0
            elif len(self.failed[signature]) >= CHARACTERS:
                out.append(Incident(signature, f"{len(self.failed[signature])} characters: {line.get('reason')}",
                                    list(self.failed[signature].values())))
                self.failed[signature].clear()
        return out

    def silent(self) -> list[str]:
        now = time.time()
        return [a for a, c in self.characters.items() if not c.finished and now - max(c.last, self.started) > SILENT_S]

    def summary(self) -> str:
        kinds = sorted({k for k, _ in self.stats})
        lines = [f"{'action':<12}{'ok':>7}{'refused':>9}{'interrupted':>13}{'failed':>8}"]
        lines += [f"{k:<12}{self.stats[k, 'ok']:>7}{self.stats[k, 'refused']:>9}{self.stats[k, 'interrupted']:>13}"
                  f"{self.stats[k, 'failed']:>8}" for k in kinds]
        lines += ["", *(f"{n:>5}  {r}" for r, n in self.reasons.most_common(15))]
        if self.unknown:
            lines += ["", "packets without a handler: " + ", ".join(sorted(self.unknown))]
        return "\n".join(lines)


def _finished(path: Path) -> bool:
    """Whether the last line of a journal says that its character reached the goal."""
    with open(path, "rb") as f:
        f.seek(max(path.stat().st_size - 65536, 0))
        lines = f.read().splitlines()
    try:
        return bool(lines) and json.loads(lines[-1]).get("kind") == "finished"
    except ValueError:
        return False


def report(incident: Incident, summary: str) -> Path:
    INCIDENTS.mkdir(parents=True, exist_ok=True)
    name = "".join(c if c.isalnum() else "_" for c in incident.signature)[:60]
    path = INCIDENTS / f"{time.strftime('%Y%m%d_%H%M%S')}_{name}.json"
    path.write_text(json.dumps({"signature": incident.signature, "reason": incident.reason, "lines": incident.lines,
                                "summary": summary.splitlines()}, indent=1))
    return path


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return False


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--prefix", required=True, help="account prefixes, comma separated")
    p.add_argument("--pid-file", type=Path, help="the fleet's PID: its SIGTERM stops all agents on an incident")
    p.add_argument("--observe", action="store_true", help="report incidents, never stop the agents")
    p.add_argument("--summary", action="store_true", help="print how the actions of the journals went and exit")
    p.add_argument("--every", type=float, default=5.0)
    args = p.parse_args(argv)
    watcher = Watcher(args.prefix, from_start=args.summary)
    if args.summary:
        for incident in watcher.poll():
            print("INCIDENT", incident.signature, "-", incident.reason)
        print(watcher.summary())
        return 0
    pid = int(args.pid_file.read_text()) if args.pid_file else None
    warned: set[str] = set()
    while True:
        incidents = watcher.poll()
        for account in watcher.silent():
            if account not in warned:
                warned.add(account)
                incidents.append(Incident(f"silent:{account}", f"{account}: nothing in its journal for {SILENT_S / 60:.0f} min", []))
        for incident in incidents:
            path = report(incident, watcher.summary())
            print(f"INCIDENT {incident.signature} - {incident.reason}\n  {path}", flush=True)
        if incidents and not args.observe:
            if pid and _alive(pid):
                os.kill(pid, signal.SIGTERM)
                print(f"stopped the agents (fleet {pid})", flush=True)
            print(watcher.summary())
            return 3
        if pid and not _alive(pid):
            print("the agents ended\n" + watcher.summary())
            return 0
        time.sleep(args.every)


if __name__ == "__main__":
    raise SystemExit(main())

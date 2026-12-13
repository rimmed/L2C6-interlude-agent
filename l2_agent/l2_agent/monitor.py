"""
What the fleet of the starting villages shows: per race, the levels and deaths, the steps that keep failing and the
agents that stopped moving, from the agents' status and state files and their logs.

Usage (from ``l2_agent/``)::

    python -m l2_agent.monitor                 # one report of the starting villages' fleet (aihu.., aiel.., ...)
    python -m l2_agent.monitor --every 900     # a report every 15 minutes, appended to --out
"""

from __future__ import annotations

import argparse
import collections
import json
import math
import re
import time
from pathlib import Path

from .fleet import CLASSES, FLEET_DIR, STATE_DIR
from .regions import RACE_NAMES, race_of

#: an agent whose position has not changed for this long is reported as stuck
STUCK_S = 600.0
_LOG_PROBLEMS = re.compile(r" (W|E) l2_agent\.\w+: (.*)$")
_TIME = re.compile(r"\d\d:\d\d:\d\d ")


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _norm(message: str) -> str:
    """A log warning without its numbers and coordinates: alike ones are counted together."""
    return re.sub(r"-?\d+(\.\d+)?", "#", message)[:110]


def report(prefix: str, moves: dict, since: float) -> str:
    now = time.time()
    lines = [time.strftime("== %Y-%m-%d %H:%M:%S", time.localtime(now))]
    races: dict[str, list] = collections.defaultdict(list)
    for path in sorted(p for pre in prefix.split(",") for p in (STATE_DIR / "status").glob(f"{pre}*.json")):
        st = _load(path)
        if not st:
            continue
        st["state"] = _load(STATE_DIR / f"state_{st['account']}.json")
        races[RACE_NAMES[race_of(st.get("class_id", 0))]].append(st)
    stuck_all = []
    for race, sts in sorted(races.items()):
        levels = [st.get("level", 0) for st in sts]
        deaths = sum(st.get("deaths", 0) for st in sts)
        stale = [st for st in sts if now - st.get("time", now) > 300]
        steps = collections.Counter(st.get("step", ["?"])[0] for st in sts)
        areas = collections.Counter(st.get("area", "?") for st in sts)
        failed, refused = collections.Counter(), collections.Counter()
        for st in sts:  # agents per failed step (a quest the start dialog refused is counted apart)
            keys = {re.sub(r"/\d+$", "", key) if not key.startswith("quest/") else key: n
                    for key, n in st["state"].get("failed", {}).items()}
            for key, n in keys.items():
                (refused if n >= 99 else failed)[key] += 1
        quests = collections.Counter(q for st in sts for q in st.get("done_quests", []))
        tutorial = sum(1 for st in sts if st["state"].get("tutorial_done"))
        lines.append(f"\n[{race}] {len(sts)} agents, level {min(levels)}-{max(levels)} mean {sum(levels) / len(levels):.1f}, "
                     f"deaths {deaths}, tutorial done {tutorial}, no status update for 5 min: {len(stale)}")
        lines.append("  doing: " + ", ".join(f"{k} {v}" for k, v in steps.most_common())
                     + " | areas: " + ", ".join(f"{k} {v}" for k, v in areas.most_common()))
        if failed:
            lines.append("  failed (agents): " + ", ".join(f"{k} {v}" for k, v in failed.most_common(12)))
        if refused:
            lines.append("  quests refused (agents): " + ", ".join(f"{k} {v}" for k, v in refused.most_common(12)))
        if quests:
            lines.append("  quests done: " + ", ".join(f"{k} x{v}" for k, v in sorted(quests.items())))
        for st in sts:
            pos = tuple(st.get("position", (0, 0, 0)))[:2]
            last = moves.get(st["account"])
            if last is None or math.dist(last[0], pos) > 150:
                moves[st["account"]] = (pos, now)
            elif now - last[1] > STUCK_S:
                stuck_all.append(f"{st['account']} {st.get('name')} ({CLASSES.get(st.get('class_id'), '?')}, level "
                                 f"{st.get('level')}) at {pos} for {(now - last[1]) / 60:.0f} min, step "
                                 f"{'/'.join(map(str, st.get('step', [])))} {st.get('result', '')}")
    if stuck_all:
        lines.append(f"\nnot moving for {STUCK_S / 60:.0f}+ min: {len(stuck_all)}")
        lines += ["  " + s for s in stuck_all[:30]]
    # warnings and errors of the logs since the last report, alike ones together
    problems: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for log in (p for pre in prefix.split(",") for p in FLEET_DIR.glob(f"{pre}*.log")):
        race = RACE_NAMES[race_of(_class_of(log.stem))]
        for line in _recent_lines(log, since):
            m = _LOG_PROBLEMS.search(line)
            if m:
                problems[race][_norm(m.group(2))] += 1
            elif line.startswith("Traceback"):
                problems[race]["Traceback (crash)"] += 1
    if problems:
        lines.append("\nwarnings since the last report:")
        for race, c in sorted(problems.items()):
            lines.append(f"  [{race}] " + " | ".join(f"{k} x{v}" for k, v in c.most_common(8)))
    return "\n".join(lines)


def _class_of(account: str) -> int:
    st = _load(STATE_DIR / "status" / f"{account}.json")
    return st.get("class_id", 0)


def _recent_lines(log: Path, since: float) -> list[str]:
    """
    The lines of an agent's log written after ``since``. A line has only its time of day: read from the end (the
    file's last change) backwards, a later time than the line after it means the day before. A line without a time
    (a traceback) belongs to the line before it.
    """
    try:
        later = log.stat().st_mtime
        lines = log.read_text(errors="replace").splitlines()
    except OSError:
        return []
    out: list[str] = []
    untimed: list[str] = []
    for line in reversed(lines):
        if not _TIME.match(line):
            untimed.append(line)
            continue
        day = time.strftime("%Y-%m-%d ", time.localtime(later))
        t = time.mktime(time.strptime(day + line[:8], "%Y-%m-%d %H:%M:%S"))
        if t > later + 60:
            t -= 86400
        if t < since:
            break
        out += [*untimed, line]
        untimed = []
        later = t
    return out[::-1]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--prefix", default="aihu,aiel,aide,aior,aidw", help="account prefixes, comma separated")
    p.add_argument("--every", type=float, default=0.0, help="seconds between reports (0 = one report)")
    p.add_argument("--out", default=str(STATE_DIR / "monitor.log"))
    args = p.parse_args(argv)
    moves: dict = {}
    since = time.time() - 3600
    while True:
        text = report(args.prefix, moves, since)
        since = time.time()
        print(text, flush=True)
        if args.every <= 0:
            return 0
        with open(args.out, "a") as f:
            f.write(text + "\n")
        time.sleep(args.every)


if __name__ == "__main__":
    raise SystemExit(main())

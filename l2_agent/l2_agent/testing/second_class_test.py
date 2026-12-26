"""
The second class change tried by one character per second class (accounts ``pt2c002`` .. ``pt2c057``: the number is the
second class). Each has its first class, level 40 and its gear already; here they play and are looked at::

    python -m l2_agent.testing.second_class_test run --hours 6            # all that did not change their class yet
    python -m l2_agent.testing.second_class_test run --hours 1 2 24 57    # only these second classes
    python -m l2_agent.testing.second_class_test report                   # where each stands, from their reports

``run`` asks the language model when a quest does not get on (``--no-llm``: not). Its PID is in
``checkpoints/agent/second_class/run.pid``; SIGTERM ends the characters and then itself.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time

from ..config import STATE_DIR
from ..second_career import SECOND_PROFESSIONS

FOLDER = STATE_DIR / "second_class"
#: between two logins, and a process that ended is started again so often at most
LOGIN_EVERY_S, STARTS = 4.0, 5


def account(class_id: int) -> str:
    return f"pt2c{class_id:03d}"


def data(class_id: int) -> dict:
    path = FOLDER / f"{account(class_id)}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def start(class_id: int, minutes: float, llm: bool) -> subprocess.Popen:
    name = account(class_id)
    with open(FOLDER / f"{name}.log", "a", encoding="utf-8") as log:
        return subprocess.Popen(
            [sys.executable, "-u", "-W", "ignore", "-m", "l2_agent", "--account", name, "--password", name + "pw",
             "--second-class", str(class_id), "--minutes", f"{minutes:.1f}", *(["--quest-llm"] if llm else [])],
            stdout=log, stderr=subprocess.STDOUT)


def run(class_ids: list[int], hours: float, llm: bool) -> None:
    FOLDER.mkdir(parents=True, exist_ok=True)
    (FOLDER / "run.pid").write_text(str(os.getpid()))
    until = time.time() + hours * 3600.0
    procs: dict[int, subprocess.Popen] = {}
    starts = dict.fromkeys(class_ids, 0)

    def stop(*_) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        while time.time() < until:
            for class_id in class_ids:
                left = (until - time.time()) / 60.0
                ended = class_id not in procs or procs[class_id].poll() is not None
                if ended and not data(class_id).get("changed") and starts[class_id] < STARTS and left > 1.0:
                    if class_id in procs:
                        print(f"{account(class_id)} ended ({procs[class_id].returncode}): again", flush=True)
                    procs[class_id] = start(class_id, left, llm)
                    starts[class_id] += 1
                    time.sleep(LOGIN_EVERY_S)
            if all(p.poll() is not None for p in procs.values()):
                break
            time.sleep(5.0)
    except KeyboardInterrupt:
        pass
    for p in procs.values():
        if p.poll() is None:
            p.send_signal(signal.SIGINT)  # as Ctrl+C: it leaves the game in order
    for p in procs.values():
        try:
            p.wait(30.0)
        except subprocess.TimeoutExpired:
            p.terminate()
    report(class_ids)


def report(class_ids: list[int]) -> None:
    for class_id in class_ids:
        d = data(class_id)
        head = "changed" if d.get("changed") else "-" if d else "not started"
        print(f"{SECOND_PROFESSIONS[class_id].name:20} {account(class_id)} {head}")
        for quest_id, q in d.get("quests", {}).items():
            last = q["stages"][-1] if q["stages"] else {"cond": None, "step": ""}
            minutes = ((q["ended"] or time.time()) - q["started"]) / 60.0
            state = "done" if q["done"] else f"cond {last['cond']}: {last['step']} ({last.get('tries', 0)} tries)"
            print(f"    {quest_id} {q['name']:28} {minutes:5.0f} min, {q['deaths']} deaths, {len(q['advice'])} advice, {state}"
                  + (f"; set aside: {q['stopped']}" if q["stopped"] else ""))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=("run", "report"))
    p.add_argument("class_ids", nargs="*", type=int, metavar="CLASS_ID", help="Second classes (default: all 31)")
    p.add_argument("--hours", type=float, default=6.0)
    p.add_argument("--no-llm", action="store_true", help="Do not ask the language model")
    args = p.parse_args()
    unknown = [c for c in args.class_ids if c not in SECOND_PROFESSIONS]
    if unknown:
        p.error(f"no second class: {unknown}")
    class_ids = args.class_ids or list(SECOND_PROFESSIONS)
    if args.what == "run":
        run(class_ids, args.hours, not args.no_llm)
    else:
        report(class_ids)


if __name__ == "__main__":
    main()

"""
A long run of many agents (from the run's folder, whose ``checkpoints/agent`` holds its state)::

    python -m l2_agent.longrun run plan.json --online 100 --hours 10 [--limit 30] [--session-scale 1] -- --llm --plan
    python -m l2_agent.longrun report [folder]

``plan.json`` lists the agents: ``account`` and ``name`` of a character that exists, as the load test's does, or an
``account`` alone for an agent that makes its account and its character by itself (:mod:`l2_agent.newcomer`). More of
them than ``--online`` lets who has gone to bed be followed by another. What stands after ``--`` goes to the society.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

from ..config import STATE_DIR
from ..kbservice.client import KbClient, KbUnavailable
from .launcher import Launcher, Player
from .play import PlayReport
from .ramp import Ramp
from .report import RunReport
from .supervisor import REST_H, RunSupervisor

RUNS_DIR = STATE_DIR / "longrun"
#: with --count-from: a run that never grows so far ends this many hours later than --hours
GROW_H = 3.0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m l2_agent.longrun", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("plan", type=Path)
    r.add_argument("--online", type=int, required=True, help="agents in the game at once")
    r.add_argument("--hours", type=float, required=True)
    r.add_argument("--limit", type=int, default=0, help="only the first so many of the plan")
    r.add_argument("--rest", type=float, default=REST_H, help="hours an agent rests after a session")
    r.add_argument("--session-scale", type=float, default=1.0,
                   help="length of the sessions against the stamina of 2-10 h (short test runs)")
    r.add_argument("--ramp", default="", help="begin with fewer: 100,150,200 (--online is the most)")
    r.add_argument("--ramp-minutes", type=float, default=15.0, help="how long a step is watched before the next")
    r.add_argument("--keep-memory", type=float, default=0.25, help="share of the memory a step must leave free")
    r.add_argument("--keep-cpu", type=float, default=0.30, help="share of the processor a step must leave free")
    r.add_argument("--spare-mb", type=int, default=0, help="memory to leave for others who come later")
    r.add_argument("--count-from", type=int, default=0, help="the hours begin when so many are in the game")
    r.add_argument("--folder", type=Path, default=None,
                   help="the run's folder; one that is there already is taken up again until its time is over")
    r.add_argument("--no-parties", action="store_true")
    r.add_argument("--no-market", action="store_true")
    r.add_argument("--aims", action="store_true", help="what each player wants of the game steers it (l2_agent.aims)")
    r.add_argument("--craft-service", action="store_true", help="crafters work for others in a craft store (l2_agent.craft.service)")
    r.add_argument("--raids", action="store_true", help="the agents gather parties for raid bosses")
    r.add_argument("--rifts", action="store_true", help="the agents gather parties for the Dimensional Rift")
    r.add_argument("--pets", action="store_true", help="the agents take their pets along")
    r.add_argument("--soul", action="store_true", help="the agents grow soul crystals and put them into their weapons")
    r.add_argument("--recs", action="store_true", help="the agents give recommendations (l2_agent.society.recommend)")
    r.add_argument("--clans", action="store_true", help="the agents talk about clans (ads, requests, invitations)")
    r.add_argument("--roads", action=argparse.BooleanOptionalAction, default=None,
                   help="the agents walk along the roads, each to its own taste; on unless --no-roads")
    sub.add_parser("report").add_argument("folder", type=Path, nargs="?")
    own, society = split(sys.argv[1:] if argv is None else argv)
    args = p.parse_args(own)
    if args.cmd == "report":
        folder = args.folder or max(RUNS_DIR.iterdir(), key=lambda f: f.name)
        print(write_report(folder))
        return 0
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname).1s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    players = Player.read(json.loads(args.plan.read_text(encoding="utf-8")))
    players = players[:args.limit] if args.limit else players
    try:
        KbClient(name="longrun").call("stats")
    except KbUnavailable as exc:
        p.error(f"the knowledge service does not answer ({exc}): python -m l2_agent.kbservice serve")
    if args.roads is not None:
        os.environ["L2_ROADS"] = str(int(args.roads))  # config.CharacterConfig.roads
    if args.craft_service:
        os.environ["L2_CRAFT_SERVICE"] = "1"  # config.CharacterConfig.craft_service
    if args.raids:
        os.environ["L2_RAIDS"] = "1"  # config.CharacterConfig.raids
    if args.rifts:
        os.environ["L2_RIFTS"] = "1"  # config.CharacterConfig.rifts
    if args.pets:
        os.environ["L2_PETS"] = "1"  # config.CharacterConfig.pets
    if args.soul:
        os.environ["L2_SOUL"] = "1"  # config.CharacterConfig.soul
    if args.clans:
        os.environ["L2_CLANS"] = "1"  # the agents it starts take part in clans (config.CharacterConfig.clans)
    if args.aims:
        os.environ["L2_AIMS"] = "1"  # config.CharacterConfig.aims
    flags = [*([] if args.no_parties else ["--parties"]), *([] if args.no_market else ["--market-chat"]),
             *(["--clans"] if args.clans else []), *(["--recs"] if args.recs else []),
             "--sessions", str(args.session_scale), *society]
    folder = args.folder or RUNS_DIR / time.strftime("%Y%m%d-%H%M%S")
    launcher, begun = Launcher(flags), begin_of(folder)
    until, count_from = (begun or time.time()) + args.hours * 3600.0, 0
    if args.count_from:
        counted = counting(folder) if begun else 0.0
        until, count_from = (counted, 0) if counted else (until + GROW_H * 3600.0, args.count_from)
    ramp = Ramp([*(n for n in map(int, args.ramp.split(",")) if n < args.online), args.online],
                args.ramp_minutes * 60.0, args.keep_memory, args.keep_cpu, args.spare_mb) if args.ramp else None
    if begun:
        if ramp is not None:  # it had come so far already
            ramp.at = max((i for i, n in enumerate(ramp.steps) if n <= reached(folder)), default=0)
        logging.info("Taken up again; left from before and stopped: %s", launcher.stop_left(players))
    if time.time() < until:
        RunSupervisor(players, args.online, launcher, folder, rest_h=args.rest, ramp=ramp).run(
            until, count_from=count_from, hours=args.hours)
    print(write_report(folder))
    return 0


def split(argv: list[str]) -> tuple[list[str], list[str]]:
    """
    The run's arguments and the society's, which stand after ``--`` (argparse gives an optional list its share before
    the options, so ``plan.json --online 100 -- --llm`` left the society's flags over).
    """
    at = argv.index("--") if "--" in argv else len(argv)
    return argv[:at], argv[at + 1:]


def begin_of(folder: Path) -> float:
    """When the run of this folder began, 0: it holds none."""
    try:
        with open(folder / "run.jsonl", encoding="utf-8") as f:
            return float(json.loads(f.readline())["time"])
    except (OSError, ValueError, KeyError):
        return 0.0


def counting(folder: Path) -> float:
    """When the hours of the run of this folder are over, 0: they have not begun."""
    with open(folder / "run.jsonl", encoding="utf-8") as f:
        return next((float(json.loads(line)["until"]) for line in f if '"counting"' in line), 0.0)


def reached(folder: Path) -> int:
    """How many the run of this folder let into the game at last."""
    last = 0
    with open(folder / "run.jsonl", encoding="utf-8") as f:
        for line in f:
            if '"sample"' in line:
                try:
                    last = int(json.loads(line).get("target") or 0) or last
                except ValueError:
                    pass
    return last


def write_report(folder: Path) -> str:
    text = RunReport.read(folder).text() + "\n" + PlayReport.read(folder).write(folder)
    (folder / "report.md").write_text(text, encoding="utf-8")
    return text

"""
``python -m l2_agent.society``:

* ``run ACCOUNT [ACCOUNT ...] [--manual] [--lfp]`` - the social life of these agents until stopped (run it in tmux);
  ``--manual``: lines for an agent (questions, small talk) wait for an answer of a person or a Claude session first;
  ``--lfp``: an agent without a party says "LFP" in the shout now and then; ``--market-chat``: its own WTS / WTB in
  the trade chat now and then (answers to the players' WTS / WTB and the haggling are always on);
* ``pending AGENT`` - the lines waiting for a manual answer;
* ``answer AGENT ID TEXT`` - answer one ("" says nothing);
* ``people AGENT`` - whom the agent knows: attitude, facts, last line;
* ``route TEXT`` - how a line is understood (for trying the rules).
"""

from __future__ import annotations

import argparse
import json
import logging
import time

from ..mind.port import append_line
from .memory import SOCIAL_DIR, SocialState
from .router import classify, skeleton


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m l2_agent.society", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("accounts", nargs="+")
    r.add_argument("--manual", action="store_true")
    r.add_argument("--lfp", action="store_true")
    r.add_argument("--market-chat", action="store_true")
    sub.add_parser("pending").add_argument("agent")
    a = sub.add_parser("answer")
    a.add_argument("agent")
    a.add_argument("id")
    a.add_argument("text")
    sub.add_parser("people").add_argument("agent")
    sub.add_parser("route").add_argument("text")
    args = p.parse_args(argv)

    if args.cmd == "run":
        from .society import Society  # noqa: PLC0415 (the others need no persona or port)

        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname).1s %(name)s: %(message)s",
                            datefmt="%H:%M:%S")
        Society(args.accounts, manual=args.manual, lfp=args.lfp, market_chat=args.market_chat).run()
        return 0
    if args.cmd == "pending":
        path = SOCIAL_DIR / f"{args.agent}.pending.jsonl"
        done = SOCIAL_DIR / f"{args.agent}.answers.jsonl"
        answered = {json.loads(x).get("id") for x in done.read_text().splitlines()} if done.exists() else set()
        for raw in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
            q = json.loads(raw)
            if q["id"] not in answered and time.time() - q["time"] < 120:
                print(f"{q['id']} [{time.strftime('%H:%M:%S', time.localtime(q['time']))}] {q['channel']} "
                      f"{q['speaker']}: {q['text']}  ({q['kind']})")
        return 0
    if args.cmd == "answer":
        append_line(SOCIAL_DIR / f"{args.agent}.answers.jsonl", {"id": args.id, "text": args.text, "time": time.time()})
        return 0
    if args.cmd == "people":
        state = SocialState(args.agent)
        for name, person in sorted(state.people.items(), key=lambda kv: -kv[1].attitude):
            last = person.lines[-1]["text"] if person.lines else ""
            print(f"{name:16} {person.attitude:+.2f}  {'; '.join(person.facts)}  {last}")
        return 0
    if args.cmd == "route":
        print(skeleton(args.text), classify(args.text))
        return 0
    return 1

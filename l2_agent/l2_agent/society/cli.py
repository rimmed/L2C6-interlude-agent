"""
``python -m l2_agent.society``:

* ``run ACCOUNT [ACCOUNT ...] [--manual] [--lfp]`` - the social life of these agents until stopped (run it in tmux);
  ``--manual``: lines for an agent (questions, small talk) wait for an answer of a person or a Claude session first;
  ``--lfp``: an agent without a party says "LFP" in the shout now and then;
  ``--parties``: its agents find parties by themselves (ads, whispers, "всі готові?") and play alone in between;
  ``--llm``: those lines go to the language model (:mod:`l2_agent.llm`, ``<STATE_DIR>/llm.json``; ``--llm-url``,
  ``--llm-model`` over it), its talk in ``dataset/llm/``; when it fails or is late the templates speak;
  ``--tools``: the model may look things up in the game's reference (:mod:`l2_agent.kb`) for questions in the chat
  and on the plan tick ("where to hunt", "who drops it");
  ``--plan``: the model also steers each agent with the mind's commands, on events and every ``--plan-every``
  seconds (900, +-30 %; skipped after an event, at once on a new level); when it fails the utility AI plays on;
  ``--market-chat``: its own WTS / WTB in the trade chat now and then (answers to the players' WTS / WTB
  and the haggling are always on);
  ``--recs``: its agents recommend players for what they did and answer "рекніть плз" (:mod:`.recommend`);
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
    r.add_argument("--parties", action="store_true", help="its agents find parties and play in them")
    r.add_argument("--llm", action="store_true")
    r.add_argument("--llm-url", default="")
    r.add_argument("--llm-model", default="")
    r.add_argument("--plan", action="store_true")
    r.add_argument("--tools", action="store_true")
    r.add_argument("--plan-every", type=float, default=900.0)
    r.add_argument("--own-talk", action="store_true", help="its agents talk with each other (a test of the model)")
    r.add_argument("--market-chat", action="store_true")
    r.add_argument("--clans", action="store_true", help="its agents talk about clans: ads, requests, invitations")
    r.add_argument("--recs", action="store_true", help="its agents give recommendations (the blue name)")
    r.add_argument("--sessions", type=float, default=0.0, metavar="SCALE",
                   help="its agents end their sessions by themselves, after SCALE times their stamina (2-10 h)")
    r.add_argument("--no-buff-hints", action="store_true", help="never name a buff the support has left out")
    sub.add_parser("pending").add_argument("agent")
    a = sub.add_parser("answer")
    a.add_argument("agent")
    a.add_argument("id")
    a.add_argument("text")
    sub.add_parser("people").add_argument("agent")
    sub.add_parser("route").add_argument("text")
    args = p.parse_args(argv)

    if args.cmd == "run":
        from .society import PARTY_TIES, SESSION_BUSINESS, Society  # noqa: PLC0415 (the others need no persona or port)

        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname).1s %(name)s: %(message)s",
                            datefmt="%H:%M:%S")
        scheduler = llm_log = planner = tools = None
        if args.llm or args.plan:
            scheduler, llm_log = _llm(args.llm_url, args.llm_model)
        if args.tools and scheduler is not None:
            from ..llm.tools import make_tools  # noqa: PLC0415

            tools = make_tools()
            tools.warm()
        if args.plan:
            from ..llm.schema import PLAY_KINDS  # noqa: PLC0415
            from .planner import LLMPlanner  # noqa: PLC0415

            own = (PARTY_TIES if args.parties else set()) | (SESSION_BUSINESS if args.sessions else set())
            planner = LLMPlanner(scheduler, llm_log, every_s=args.plan_every, tools=tools,
                                 kinds=tuple(k for k in PLAY_KINDS if k not in own))
        Society(args.accounts, manual=args.manual, lfp=args.lfp, llm=scheduler if args.llm else None, llm_log=llm_log,
                planner=planner, tools=tools, own_talk=args.own_talk, market_chat=args.market_chat,
                buff_hints=not args.no_buff_hints, parties=args.parties, sessions=args.sessions,
                clans=args.clans, recs=args.recs).run()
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


def _llm(url: str, model: str):
    """The scheduler and the log of the language model, from ``llm.json`` and the flags."""
    from ..llm.config import LLMConfig  # noqa: PLC0415
    from ..llm.log import LLMLog  # noqa: PLC0415
    from ..llm.scheduler import LLMScheduler  # noqa: PLC0415

    config = LLMConfig.load()
    config.url = url or config.url
    config.model = model or config.model
    scheduler = LLMScheduler(config)
    version = scheduler.client.version()
    logging.getLogger(__name__).info("LLM %s at %s (%s %s)", config.model, config.url, config.engine, version or "unreachable")
    return scheduler, LLMLog(model=config.model)

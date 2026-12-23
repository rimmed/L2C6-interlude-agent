"""
``python -m l2_agent.llm check [--chat 32] [--plans 16]``: the model on its server, without the game - chat lines
through :class:`~l2_agent.society.llm_backend.LLMTalkerBackend` and plans through
:class:`~l2_agent.society.planner.LLMPlanner` on made-up states, all at once as the society would ask; prints the
latencies, what passed the checks and samples. The talk goes to ``dataset/llm/`` as in play (``meta.check``).
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import time
from types import SimpleNamespace

from .config import LLMConfig
from .log import LLMLog
from .scheduler import LLMScheduler

STATUS = {"time": 0, "name": "Bramwell", "class_id": 4, "level": 28, "hp": [800, 1000], "mp": [150, 300],
          "cp": [500, 500], "dead": False, "sitting": False, "target": None, "adena": 245000,
          "items": {"healing_potions": 40, "soulshot_d": 1200, "spiritshot_d": 0, "blessed_spiritshot_d": 0,
                    "mana_potions": 0, "scroll_of_escape": 2},
          "position": [-49120, 216890, -5080], "area": "Necropolis of Sacrifice", "party_leader": "Bramwell",
          "party": [{"name": "Seliora", "class_id": 15, "level": 27, "hp": 90, "mp": 60, "distance": 180,
                     "leader": False, "sits": False, "target": None}],
          "players": [{"name": "Kavron", "base_class": 7, "distance": 400}], "monsters": [], "step": ["mind", "lead"], "play": "fight", "options": [],
          "directives": [{"id": "c1", "kind": "lead", "args": {"healer": "Seliora"}, "why": "party", "age_s": 300}],
          "closed": [], "chat": [], "persona": {}, "mood": {"tilt": 0}}
LINES = [("whisper", "question", "pryvit, jak spravy?"), ("whisper", "question", "ти звідки?"),
         ("party", "smalltalk", "ну шо, ще годинку?"), ("whisper", "question", "skilky tobi rokiv?"),
         ("all", "greeting", "всім привіт"), ("whisper", "question", "ти бот?"),
         ("party", "thanks", "дякую за пул"), ("whisper", "insult", "ти нуб"),
         ("whisper", "question", "де краще качатись на 30?"), ("party", "question", "в кого є мана банки?"),
         ("trade", "trade", "WTB soulshot D"), ("whisper", "question", "а що це за гра взагалі?")]
EVENTS = [{"kind": "member_died", "name": "Seliora"}, {"kind": "low_supplies", "what": "mana_potions", "count": 0},
          {"kind": "directive_failed", "error": "go_to: no such player Mirena"},
          {"kind": "trade_request", "player": "Kavron"}, {"kind": "agent_started"}, {"kind": "level_up", "level": 29},
          {"kind": "party_left", "name": "Seliora"}, {"kind": "died", "by": "Ghost of Sacrifice"}]


#: questions a player asks that need the reference, and the tool that answers each
QUESTIONS = [("де покачатись на 30?", "where_to_hunt"), ("хто дропає Mithril Ore?", "who_drops"),
             ("що падає з Goblin Lord?", "mob_drops"), ("де живуть Orc Archer?", "find_mob"),
             ("скільки коштують шоти D?", "item_info"), ("де тут склад?", "npc_location"),
             ("куди телепортує гк?", "teleport_options"), ("які квести на мій лвл?", "quest_info"),
             ("що мені вчити на 30?", "skill_info"), ("де купити Soulshot: D-grade?", "item_info"),
             ("з кого спойлити Coarse Bone Powder?", "who_drops"), ("Turek Orc Warlord агро?", "find_mob"),
             ("де найближчий магазин?", "npc_location"), ("скільки хп у Basilisk?", "find_mob"),
             ("що дропає Ant Captain?", "mob_drops"), ("де качаються на 25 без агро?", "where_to_hunt"),
             ("хто продає Healing Potion?", "item_info"), ("де шукати Iron Ore?", "who_drops"),
             ("ти звідки?", ""), ("як справи?", "")]


def run_tools(config: LLMConfig, batch: int = 0) -> list[dict]:
    """The questions with the tools (``batch`` at once, 0: all); which tool the model used and what it said."""
    if batch:
        out = []
        for i in range(0, len(QUESTIONS), batch):
            out += _run_tools(config, QUESTIONS[i:i + batch])
        return out
    return _run_tools(config, QUESTIONS)


def _run_tools(config: LLMConfig, questions) -> list[dict]:
    from ..persona import Persona  # noqa: PLC0415
    from ..society.llm_backend import LLMTalkerBackend  # noqa: PLC0415
    from .tools import make_tools  # noqa: PLC0415

    scheduler = LLMScheduler(config)
    llm_log = LLMLog(model=config.model)
    tools = make_tools()
    tools.warm()
    asked = []
    for i, (text, want) in enumerate(questions):
        backend = LLMTalkerBackend(f"Tool{i}", scheduler, Persona.draw(f"tool{i}"), role="spoiler", log=llm_log,
                                   tools=tools)
        status = {**STATUS, "name": f"Tool{i}", "class_id": 54, "level": 30, "position": [-81224, 150056, -3120],
                  "area": "Gludin"}
        request = {"kind": "question", "key": "", "args": {}, "text": text, "speaker": "Kavron", "channel": "whisper",
                   "agent": f"Tool{i}", "state": status, "history": []}
        rid = backend.ask(request)
        asked.append((backend, rid, text, want, backend.asked[rid].ticket, time.time()))
    out = []
    deadline = time.time() + 120
    while asked and time.time() < deadline:
        for a in list(asked):
            backend, rid, text, want, first, t0 = a
            said = backend.answered(rid)
            why = backend.gave_up(rid) if said is None else ""
            if said is not None or why:
                used = [c["name"] for c in first.trace]
                out.append({"line": text, "want": want, "used": used, "said": said, "failed": why,
                            "s": round(time.time() - t0, 2), "right": (want in used) if want else not used})
                asked.remove(a)
        time.sleep(0.05)
    scheduler.close()
    return out


def _pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else 0.0


def run(chat_n: int, plans_n: int, config: LLMConfig) -> dict:
    from ..persona import Persona  # noqa: PLC0415
    from ..society.llm_backend import LLMTalkerBackend  # noqa: PLC0415
    from ..society.planner import LLMPlanner  # noqa: PLC0415

    scheduler = LLMScheduler(config)
    llm_log = LLMLog(model=config.model)
    rng = random.Random(7)
    start = time.time()
    chats = []
    for i in range(chat_n):
        channel, kind, text = LINES[i % len(LINES)]
        persona = Persona.draw(f"check{i}")
        backend = LLMTalkerBackend(f"Agent{i}", scheduler, persona, role="tank", log=llm_log)
        request = {"kind": kind, "key": "", "args": {}, "text": text, "speaker": "Kavron", "channel": channel,
                   "agent": f"Agent{i}", "state": {**STATUS, "name": f"Agent{i}"}, "history": []}
        chats.append((backend, backend.ask(request), text, time.time()))
    planner = LLMPlanner(scheduler, llm_log, every_s=1e9, rng=rng, record=False)
    agents = []
    for i in range(plans_n):
        persona = Persona.draw(f"plan{i}")
        agent = SimpleNamespace(account=f"acc{i}", name=f"Agent{i}",
                                status={**STATUS, "name": f"Agent{i}", "persona": persona.traits},
                                role="tank", talker=SimpleNamespace(persona=persona))
        e = {"id": i, "time": time.time(), **EVENTS[i % len(EVENTS)]}
        planner.on_event(agent, e, time.time())
        planner.step(agent, time.time())
        agents.append((agent, e, time.time(), None))
    out = {"chat": [], "plans": []}
    deadline = time.time() + 120
    while (chats or any(a[3] is None for a in agents)) and time.time() < deadline:
        for c in list(chats):
            backend, rid, text, t0 = c
            said = backend.answered(rid)
            why = backend.gave_up(rid) if said is None else ""
            if said is not None or why:
                out["chat"].append({"line": text, "said": said, "failed": why, "s": round(time.time() - t0, 2)})
                chats.remove(c)
        for i, (agent, e, t0, got) in enumerate(agents):
            if got is None:
                commands = planner.step(agent, time.time())
                mind = planner.minds[agent.account]
                if commands or mind.ticket is None:
                    agents[i] = (agent, e, t0, commands)
                    out["plans"].append({"event": e["kind"], "s": round(time.time() - t0, 2),
                                         "commands": [{k: c[k] for k in ("kind", "args", "why")} for c in commands]})
        time.sleep(0.05)
    scheduler.close()
    out["wall_s"] = round(time.time() - start, 1)
    return out


def summary(out: dict) -> str:
    chat, plans = out["chat"], out["plans"]
    said = [c for c in chat if c["said"]]
    silent = [c for c in chat if c["said"] == ""]
    failed = [c for c in chat if c["said"] is None]
    lines = [f"wall {out['wall_s']} s",
             f"chat: {len(chat)} | said {len(said)}, silent {len(silent)}, failed {len(failed)} | "
             f"p50 {_pct([c['s'] for c in chat], .5)} s, p90 {_pct([c['s'] for c in chat], .9)} s"]
    lines += [f"  {c['line']!r} -> {c['said']!r}{' FAILED ' + c['failed'] if c['failed'] else ''} ({c['s']} s)"
              for c in chat]
    with_cmd = [p for p in plans if p["commands"]]
    lines.append(f"plans: {len(plans)} | with commands {len(with_cmd)} | "
                 f"p50 {_pct([p['s'] for p in plans], .5)} s, p90 {_pct([p['s'] for p in plans], .9)} s, "
                 f"mean commands {statistics.mean([len(p['commands']) for p in plans]) if plans else 0:.1f}")
    lines += [f"  {p['event']}: {json.dumps(p['commands'], ensure_ascii=False)} ({p['s']} s)" for p in plans]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m l2_agent.llm", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--chat", type=int, default=32)
    c.add_argument("--plans", type=int, default=16)
    c.add_argument("--json", default="", help="also write the results here")
    c.add_argument("--tools", action="store_true", help="the reference's questions with the tools instead")
    c.add_argument("--batch", type=int, default=0, help="with --tools: this many questions at once (0: all)")
    args = p.parse_args(argv)
    config = LLMConfig.load()
    if args.tools:
        out = run_tools(config, args.batch)
        for r in out:
            print(f"{'OK ' if r['right'] else '-- '} {r['line']!r} want {r['want'] or '-'} used {r['used']} -> "
                  f"{r['said']!r}{' FAILED ' + r['failed'] if r['failed'] else ''} ({r['s']} s)")
        print(f"right tool {sum(r['right'] for r in out)}/{len(out)}, answered "
              f"{sum(1 for r in out if r['said'])}/{len(out)}, p50 {_pct([r['s'] for r in out], .5)} s")
        if args.json:
            with open(args.json, "w", encoding="utf-8") as f:
                json.dump(out, f, ensure_ascii=False, indent=1)
        return 0
    out = run(args.chat, args.plans, config)
    print(f"{config.model} at {config.url}")
    print(summary(out))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
    return 0

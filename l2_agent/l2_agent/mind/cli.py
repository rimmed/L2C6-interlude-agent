"""
The mind's command line (run from ``l2_agent/``, where the agent runs)::

    python -m l2_agent.mind <account> status
    python -m l2_agent.mind <account> wait [--timeout 60]
    python -m l2_agent.mind <account> do '{"kind": "party_play", "args": {"leader": "Seliora"}}' --why "..."
    python -m l2_agent.mind <account> say party "pryvit" --why "..."
    python -m l2_agent.mind <account> do '{"kind": "tune", "args": {"mp_free": 0.7}}' --why "..."
    python -m l2_agent.mind <account> history [-n 30]
    python -m l2_agent.mind <account> watch [--timeout 3600]
    python -m l2_agent.mind <account> report [--date 2026-12-19]

``watch`` blocks until something needs the mind (a player speaks, an invitation, a trade, a party member low or
dead, few supplies, a failed directive, the agent stopped) and prints what came: run it in the background and wake
the mind with its end (see ``README.md``); ``report`` sums a day up. ``status`` prints the agent's state in short; ``wait`` blocks until new events come (or the timeout) and prints them
with a line of state; ``do`` sends a command (see :mod:`directives`) and prints the agent's answer; ``say`` is
``do`` with ``{"kind": "say"}`` (Cyrillic goes out with г for ґ, see ``chat_cyrillic``); ``tune`` changes the
running agent's numbers (:mod:`tuning`, also ``mind/<account>/tuning.json``) without a restart. Every look and decision goes to the data set (:mod:`recorder`).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path

from .port import append_line, mind_dir
from .recorder import MindRecorder

CLASS_NAMES = {0: "Fighter", 1: "Warrior", 4: "Knight", 7: "Rogue", 10: "Mystic", 11: "Wizard", 15: "Cleric",
               16: "Bishop", 17: "Prophet", 18: "Elf Fighter", 25: "Elf Mystic", 29: "Oracle", 31: "DE Fighter",
               38: "DE Mystic", 42: "Shillien Oracle", 44: "Orc Fighter", 49: "Orc Mystic", 53: "Dwarf"}
ACK_WAIT_S = 5.0


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def _pct(pair) -> str:
    cur, top = pair
    return f"{cur}/{top} ({round(100 * cur / top) if top else 0}%)"


def render(status: dict | None, short: bool = False) -> str:
    """The status file as text for a reader."""
    if not status:
        return "no status yet (is the agent running with --mind?)"
    age = time.time() - status["time"]
    head = (f"{status['name']} {CLASS_NAMES.get(status['class_id'], status['class_id'])} L{status['level']}"
            f"  HP {_pct(status['hp'])} MP {_pct(status['mp'])} CP {_pct(status['cp'])}"
            f"{'  DEAD' if status['dead'] else ''}{'  sits' if status['sitting'] else ''}"
            f"  target {status['target'] or '-'}  [{age:.0f}s ago]")
    party = "; ".join(f"{m['name']}{'*' if m['leader'] else ''} {CLASS_NAMES.get(m['class_id'], m['class_id'])} "
                      f"L{m['level']} hp{m['hp']}% mp{m['mp']}% d{m['distance']}{' sits' if m['sits'] else ''}"
                      f" tgt {m['target'] or '-'}" for m in status["party"]) or "no party"
    mode = status["directives"][0] if status["directives"] else {}
    if short:
        return f"{head}\nparty: {party}\nmode: {mode.get('kind')} {mode.get('args')} | {status['play']}"
    i = status["items"]
    lines = [
        head,
        f"adena {status['adena']}  potions {i['healing_potions']}  shots {i.get('shots', '?')}  SS D {i['soulshot_d']}  SpS D {i['spiritshot_d']}"
        f"  BSpS D {i['blessed_spiritshot_d']}  mana {i['mana_potions']}  SoE {i['scroll_of_escape']}",
        f"at {status['position']} ({status['area']})",
        f"party (leader {status['party_leader'] or '-'}): {party}",
    ]
    if (status.get("supplies") or {}).get("lacks"):
        lines.append("short for the hunt: " + ", ".join(
            f"{lack['what']} {lack['have']}/{lack['need']}" for lack in status["supplies"]["lacks"]))
    if status.get("companions"):
        lines.append("own windows (your other characters at the same keyboard, not people: never talk to them, they "
                     "are no party; party chat is only for other players in your party): " + ", ".join(
                         f"{c['name']} {CLASS_NAMES.get(c['class_id'], c['class_id'])} {c['role']} {c['state'] or '-'}"
                         f" d{c['distance'] if c['distance'] is not None else '?'}" for c in status["companions"]))
    if status.get("invited_by"):
        lines.append(f"INVITATION from {status['invited_by']} (accept_invite / decline_invite)")
    if status.get("trade"):
        t = status["trade"]
        lines.append(f"TRADE with {t['partner']}: mine {t['own']} theirs {t['other']} ok {t['own_ok']}/{t['other_ok']}")
    lines.append("players: " + (", ".join(f"{p['name']} ({CLASS_NAMES.get(p['base_class'], p['base_class'])}) "
                                         f"d{p['distance']}" for p in status["players"]) or "-"))
    lines.append("monsters: " + (", ".join(f"{m['name']} L{m['level']} d{m['distance']}"
                                          f"{' ATTACKS ME' if m['attacks_me'] else ''}" for m in status["monsters"]) or "-"))
    if status.get("rooms"):
        r = status["rooms"]
        lines.append(f"rooms ({r['dungeon']}, in room {r['room'] or '-'}, {r['doing']}; choose_room takes one of these): "
                     + ("; ".join(f"{c['room']} L{c['level']} d{c['way']} {c['forecast']}" for c in r["rooms"]) or "none"))
    lines.append(f"step: {status['step']}  play: {status['play']}")
    lines.append("options: " + ", ".join(f"{'/'.join(map(str, s))} {v}" for s, v in status["options"]))
    lines.append("directives:")
    lines += [f"  {d['id']} {d['kind']} {d['args']} - {d['why']} ({d['age_s']}s)" for d in status["directives"]]
    if status["closed"]:
        lines.append("finished: " + ", ".join(f"{d['kind']}={d['state']}" for d in status["closed"]))
    lines.append("chat:")
    lines += [f"  [{time.strftime('%H:%M:%S', time.localtime(c['t']))}] {c['ch']} {'(me) ' if c['own'] else ''}"
              f"{c['name']}: {c['text']}" for c in status["chat"]]
    lines.append("persona: " + " ".join(f"{k} {v}" for k, v in status["persona"].items()))
    lines.append("mood: " + " ".join(f"{k} {v}" for k, v in status["mood"].items()))
    return "\n".join(lines)


#: what wakes the mind in ``watch``: whatever a player at the keyboard would answer or act on
WAKE = {"party_invite", "trade_request", "member_low_hp", "member_died", "died", "low_supplies", "party_left",
        "directive_failed", "self_supply", "agent_started", "agent_stopped", "level_up", "clan_invite", "ally_invite",
        "clan_joined", "clan_left"}


def needs_mind(e: dict) -> bool:
    if e["kind"] == "chat":
        return not e.get("own") and e.get("channel") in ("party", "whisper", "all", "shout", "trade", "clan", "alliance")
    if e["kind"] == "invite_answer":
        return not e.get("accepted")
    return e["kind"] in WAKE


def render_event(e: dict) -> str:
    t = time.strftime("%H:%M:%S", time.localtime(e.get("time", 0)))
    rest = {k: v for k, v in e.items() if k not in ("id", "time", "kind")}
    if e["kind"] == "chat":
        return f"[{t}] chat {e['channel']} {'(me) ' if e.get('own') else ''}{e['name']}: {e['text']}"
    return f"[{t}] {e['kind']} " + json.dumps(rest, ensure_ascii=False)


class Cursor:
    """Where this reader stopped in ``events.jsonl``."""

    def __init__(self, folder: Path, reader: str):
        self.events = folder / "events.jsonl"
        self.path = folder / f"cursor.{reader}"

    def read(self) -> list[dict]:
        if not self.events.exists():
            return []
        offset = int(self.path.read_text()) if self.path.exists() else 0
        size = self.events.stat().st_size
        if size < offset:
            offset = 0
        with open(self.events, "rb") as f:
            f.seek(offset)
            data = f.read()
        end = data.rfind(b"\n")
        if end < 0:
            return []
        self.path.write_text(str(offset + end + 1))
        return [json.loads(raw) for raw in data[:end].decode("utf-8", "replace").splitlines() if raw.strip()]


def send(folder: Path, command: dict) -> dict | None:
    """Append a command and wait for the agent's ack; the ack or ``None``."""
    command.setdefault("id", f"c{int(time.time())}-{uuid.uuid4().hex[:6]}")
    events = folder / "events.jsonl"
    start = events.stat().st_size if events.exists() else 0
    append_line(folder / "commands.jsonl", command)
    deadline = time.time() + ACK_WAIT_S
    while time.time() < deadline:
        time.sleep(0.2)
        if not events.exists():
            continue
        with open(events, "rb") as f:
            f.seek(start)
            for raw in f.read().decode("utf-8", "replace").splitlines():
                try:
                    e = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if e.get("kind") == "ack" and e.get("command_id") == command["id"]:
                    return e
    return None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m l2_agent.mind", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("account")
    p.add_argument("--reader", default="mind", help="name of this reader's place in events.jsonl")
    p.add_argument("--backend", default="", help="who decides (data set), default $L2_MIND_BACKEND")
    p.add_argument("--model", default="", help="which model decides (data set), default $L2_MIND_MODEL")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    w = sub.add_parser("wait")
    w.add_argument("--timeout", type=float, default=60.0)
    d = sub.add_parser("do")
    d.add_argument("command", help="JSON: {kind, args, why, ttl}; kind \"tune\" sets tuning numbers")
    d.add_argument("--why", default="")
    s = sub.add_parser("say")
    s.add_argument("channel")
    s.add_argument("text", nargs="+")
    s.add_argument("--to", default="")
    s.add_argument("--why", default="")
    wt = sub.add_parser("watch", help="block until something needs the mind (a player speaks, an invitation, ...)")
    wt.add_argument("--timeout", type=float, default=3600.0)
    r = sub.add_parser("report", help="a summary of a day of play")
    r.add_argument("--date", default=time.strftime("%Y-%m-%d"))
    h = sub.add_parser("history")
    h.add_argument("-n", type=int, default=30)
    args = p.parse_args(argv)
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")

    folder = mind_dir(args.account)
    if not folder.exists():
        print(f"no {folder}: start the agent with --mind (from l2_agent/)", file=sys.stderr)
        return 2
    recorder = MindRecorder(args.account, backend=args.backend, model=args.model)
    status_path = folder / "status.json"
    agent = _read_json(folder / "agent.json") or {}
    if not agent.get("pid") or not _alive(agent["pid"]):
        print("(the agent is not running)", file=sys.stderr)

    if args.cmd == "status":
        status = _read_json(status_path)
        print(render(status))
        recorder.observation("status", status)
    elif args.cmd == "wait":
        cursor = Cursor(folder, args.reader)
        deadline = time.time() + args.timeout
        events = cursor.read()
        while not [e for e in events if e["kind"] not in ("ack",)] and time.time() < deadline:
            time.sleep(0.5)
            events += cursor.read()
        status = _read_json(status_path)
        for e in events:
            print(render_event(e))
        if not events:
            print("(nothing new)")
        print("--")
        print(render(status, short=True))
        recorder.observation("wait", status, events)
    elif args.cmd == "watch":
        cursor = Cursor(folder, args.reader)
        deadline = time.time() + args.timeout
        events: list[dict] = []
        while time.time() < deadline:
            events += cursor.read()
            if any(needs_mind(e) for e in events):
                break
            agent = _read_json(folder / "agent.json") or {}
            if not agent.get("pid") or not _alive(agent["pid"]):
                print("(the agent is not running)")
                break
            time.sleep(1.0)
        status = _read_json(status_path)
        for e in events:
            if e["kind"] != "heartbeat":
                print(render_event(e))
        print("--")
        print(render(status, short=True) if status else "(no status)")
        recorder.observation("watch", status, events)
    elif args.cmd == "report":
        from .report import render as render_report
        from .report import summary

        print(render_report(summary(args.account, args.date)))
    elif args.cmd in ("do", "say"):
        if args.cmd == "do":
            try:
                command = json.loads(args.command)
            except json.JSONDecodeError as exc:
                print(f"not JSON: {exc}", file=sys.stderr)
                return 2
            if args.why:
                command["why"] = args.why
        else:
            command = {"kind": "say", "args": {"channel": args.channel, "text": " ".join(args.text),
                                               **({"to": args.to} if args.to else {})}, "why": args.why or "talk"}
        ack = send(folder, command)
        recorder.decision(command, ack)
        print(json.dumps(ack, ensure_ascii=False) if ack else "no answer from the agent (is it running?)")
        return 0 if ack and ack.get("ok") else 1
    elif args.cmd == "history":
        events = folder / "events.jsonl"
        lines = events.read_text(encoding="utf-8").splitlines()[-args.n:] if events.exists() else []
        for raw in lines:
            print(render_event(json.loads(raw)))
    return 0


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ProcessLookupError):
        return False

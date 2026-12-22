"""
A test voice: a character that stands still, takes party invitations and trades (and confirms them), and says what is
appended to a file, so a test can talk to the agents in the party chat as a player would.

    python -m l2_agent.testing.voice --account ptyts01 --password ptyts01pw --lines /tmp/voice.txt [--gm-setup]

A line of the file: ``party|text``, ``all|text``, ``shout|text``, ``trade|text`` or ``whisper:Name|text``;
``admin|command`` sends a ``//command`` (needs GM access); ``add|item_id count`` puts that into the open trade window
(and confirms again); ``autook|0`` / ``autook|1``: whether it presses OK when the other side puts something in (on). What the voice hears goes to the standard output, one JSON object per line.
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from pathlib import Path

from l2_client import packets

from ..session import Session, SessionConfig

CHANNELS = {"all": packets.CHAT_ALL, "shout": packets.CHAT_SHOUT, "party": packets.CHAT_PARTY,
            "trade": packets.CHAT_TRADE, "whisper": packets.CHAT_WHISPER}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m l2_agent.testing.voice", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--account", required=True)
    p.add_argument("--password", required=True)
    p.add_argument("--lines", required=True, type=Path)
    p.add_argument("--server-ip", default="192.168.1.200")
    p.add_argument("--minutes", type=float, default=60.0)
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname).1s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    s = Session(SessionConfig(server_ip=args.server_ip, account=args.account, password=args.password,
                              model="checkpoints/agent/combat_policy.onnx"))
    s.connect()
    args.lines.touch()
    offset = args.lines.stat().st_size
    last = s.chat[-1] if s.chat else None  # the chat is a bounded deque: the newest line read so far
    trade_seen = None
    autook = True
    end = time.time() + args.minutes * 60.0
    try:
        while time.time() < end:
            s.pump(0.2)
            lines = list(s.chat)
            new = lines[next((i + 1 for i in range(len(lines) - 1, -1, -1) if lines[i] is last), 0):]
            for line in new:
                print(json.dumps({"time": round(line["time"], 1), "channel": line["channel"], "name": line["name"],
                                  "text": line["text"]}, ensure_ascii=False), flush=True)
            last = lines[-1] if lines else last
            if s.party_invite:
                s.send(packets.build_answer_join_party(True))
                print(json.dumps({"event": "joined", "from": s.party_invite.get("name")}), flush=True)
                s.party_invite = None
            if getattr(s, "trade_request", None):
                s.send(packets.build_answer_trade_request(True))
                print(json.dumps({"event": "trade_accepted"}), flush=True)
                s.trade_request = None
            trade = getattr(s, "trade", None)
            state = (tuple(map(str, getattr(trade, "other", ()) or ())) if trade else None)
            if autook and trade is not None and state != trade_seen and getattr(trade, "other", None):
                s.send(packets.build_trade_done(True))
                print(json.dumps({"event": "trade_confirmed", "other": [str(x) for x in trade.other]}), flush=True)
            trade_seen = state
            size = args.lines.stat().st_size
            if size > offset:
                with open(args.lines, encoding="utf-8") as f:
                    f.seek(offset)
                    new = f.read()
                offset = size
                for raw in new.splitlines():
                    if "|" not in raw:
                        continue
                    where, text = raw.split("|", 1)
                    if where == "admin":
                        s.send(packets.build_bypass_build_cmd(text))
                    elif where == "autook":
                        autook = text.strip() == "1"
                    elif where == "add":
                        item_id, count = (int(x) for x in text.split())
                        stack = next((i for i in s.items_of(item_id) if not i.get("equipped")), None)
                        if stack is not None and s.trade is not None:
                            s.send(packets.build_add_trade_item(stack["object_id"], count))
                            trade_seen = None  # an own change takes back the OK: press it again
                    else:
                        channel, _, to = where.partition(":")
                        s.send(packets.build_say2(text, CHANNELS.get(channel, packets.CHAT_PARTY), to))
                    print(json.dumps({"event": "said", "where": where, "text": text}, ensure_ascii=False), flush=True)
    finally:
        s.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


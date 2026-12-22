"""
How the prices between the agents move: the stores they opened (asks, bids), the deals, by item and over time, set
against the merchant's reference price. It reads the agents' market journals (``checkpoints/agent/market/*.jsonl``) and,
with ``--server``, the server's ``STORE`` lines; for the person watching the market only - no agent reads it.

    python -m l2_agent.testing.market_watch [--since-min 120] [--server] [--agents Hlibar Krutko Shvydan Borvik]
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
from collections import defaultdict

from ..knowledge import DATA_DIR
from ..market.journal import MARKET_DIR

STORE_DEAL = re.compile(r"^(\S+ \S+) (\S+) STORE deal (bought|sold) (.+?)\[(\d+)\] x(\d+) @(\d+) with (\S+)")


def journal_rows(agents: list[str] | None, since: float) -> list[dict]:
    rows = []
    for path in sorted(MARKET_DIR.glob("*.jsonl")):
        if agents and path.stem not in agents:
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("time", 0) >= since:
                rows.append(row)
    return sorted(rows, key=lambda r: r["time"])


def server_deals(host: str = "192.168.1.200") -> list[dict]:
    out = subprocess.run(["ssh", host, "grep -h 'STORE deal' ~/server/game/log/playeraction*.log | sort"], capture_output=True,
                         text=True, timeout=60).stdout
    deals = []
    for line in out.splitlines():
        m = STORE_DEAL.match(line)
        if m and m.group(3) == "sold":
            deals.append({"when": m.group(1), "seller": m.group(2), "item_id": int(m.group(5)),
                          "count": int(m.group(6)), "price": int(m.group(7)), "buyer": m.group(8)})
    return deals


def table(rows: list[dict]) -> dict[int, dict[str, list]]:
    """Item id -> {"ask": [(time, agent, price)], "bid": [...], "deal": [...]}"""
    out: dict[int, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        kind, agent = r.get("kind"), r.get("agent")
        if kind == "store_open":  # (an offline store opens one too: offline_leave repeats it)
            side = "ask" if r.get("store") == "sell" else "bid"
            for item in r.get("items") or []:
                out[int(item["item_id"])][side].append((r["time"], agent, int(item["price"])))
        elif kind == "store_deal":
            out[int(r["item_id"])]["deal"].append((r["time"], agent, int(r.get("price") or 0)))
        elif kind == "deal" and r.get("status") == "done":
            give, take = r.get("give") or {}, r.get("take") or {}
            adena = int(take.get("57", 0) or give.get("57", 0))
            goods = {int(k): v for k, v in (give if "57" in take else take).items() if k != "57"}
            pieces = sum(goods.values())
            for item_id in goods:
                if pieces:
                    out[item_id]["deal"].append((r["time"], agent, adena // pieces))
        elif kind == "offline_back":
            for d in r.get("deals") or []:
                out[int(d["item_id"])]["deal"].append((r["time"], agent, int(d["price"])))
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m l2_agent.testing.market_watch", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--since-min", type=float, default=180.0)
    p.add_argument("--agents", nargs="*")
    p.add_argument("--server", action="store_true", help="also the server's STORE deal lines")
    args = p.parse_args(argv)
    import pandas as pd  # noqa: PLC0415

    items = pd.read_parquet(DATA_DIR / "l2jc6_items.parquet").set_index("id")
    rows = journal_rows(args.agents, time.time() - args.since_min * 60.0)
    t = table(rows)
    for item_id in sorted(t):
        ref = int(items.at[item_id, "price"]) if item_id in items.index else 0
        name = items.at[item_id, "name"] if item_id in items.index else item_id
        print(f"\n{name} [{item_id}]  reference {ref}, merchant pays {ref // 2}")
        for side in ("ask", "bid", "deal"):
            seen = t[item_id].get(side) or []
            if not seen:
                continue
            line = ", ".join(f"{time.strftime('%H:%M', time.localtime(at))} {agent} {price}" for at, agent, price in seen)
            prices = [p for _, _, p in seen]
            print(f"  {side:4} n={len(prices)} first {prices[0]} last {prices[-1]} "
                  f"min {min(prices)} max {max(prices)} ({min(prices) / max(ref, 1):.2f}-{max(prices) / max(ref, 1):.2f}"
                  f" of ref): {line}")
    if args.server:
        print("\nserver deals (sold):")
        for d in server_deals():
            print(f"  {d['when']} {d['seller']} -> {d['buyer']}: {d['item_id']} x{d['count']} @{d['price']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

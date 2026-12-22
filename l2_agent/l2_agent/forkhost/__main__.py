"""
Command line of the fork host (from ``l2_agent/``, the agents' working directory)::

    python -m l2_agent.forkhost serve                         # preload (about a minute), then wait for requests
    python -m l2_agent.forkhost spawn -- --account A --password P --agent NAME --mind   # an agent, log logs/A.log
    python -m l2_agent.forkhost list                          # agents, pids, memory (RSS / PSS / USS MB)
    python -m l2_agent.forkhost stop A [B ...] | --all
    python -m l2_agent.forkhost shutdown                      # stop every agent, then the host
"""

from __future__ import annotations

# before anything imports pyarrow (a child of the host inherits the pool)
from .preload import use_system_arrow_pool

use_system_arrow_pool()

import argparse  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

from .client import ForkHostClient, ForkHostError  # noqa: E402
from .host import SOCKET, ForkHost  # noqa: E402
from .preload import DEFAULT_MODEL, Preloader  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m l2_agent.forkhost", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--socket", type=Path, default=SOCKET)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    s.add_argument("--no-geodata", action="store_true")
    sp = sub.add_parser("spawn")
    sp.add_argument("--log", type=Path, help="default: checkpoints/agent/logs/<account>.log")
    sp.add_argument("agent_argv", nargs=argparse.REMAINDER, help="the agent's arguments, after --")
    st = sub.add_parser("stop")
    st.add_argument("accounts", nargs="*")
    st.add_argument("--all", action="store_true")
    sub.add_parser("list")
    sub.add_parser("shutdown")
    args = p.parse_args(argv)

    if args.cmd == "serve":
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname).1s %(name)s: %(message)s",
                            datefmt="%H:%M:%S")
        host = ForkHost(args.socket, Preloader(args.model, geodata=not args.no_geodata))
        return host.serve()
    client = ForkHostClient(args.socket)
    try:
        if args.cmd == "spawn":
            agent_argv = args.agent_argv[1:] if args.agent_argv[:1] == ["--"] else args.agent_argv
            print(json.dumps(client.spawn(agent_argv, args.log)))
        elif args.cmd == "stop":
            print(json.dumps(client.stop_all() if args.all else [a for acc in args.accounts for a in client.stop(acc)]))
        elif args.cmd == "list":
            for c in client.list():
                mem = f"rss {c.get('rss_mb', '-')} pss {c.get('pss_mb', '-')} uss {c.get('uss_mb', '-')} MB"
                state = "alive" if c["alive"] else f"exited {c['returncode']}"
                print(f"{c['account']:12} pid {c['pid']:7} {state:10} {c['uptime_s']:8.0f}s  {mem}  {c['log']}")
        elif args.cmd == "shutdown":
            client.shutdown()
    except ForkHostError as exc:
        print(f"fork host: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

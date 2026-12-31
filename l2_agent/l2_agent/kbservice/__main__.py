"""
``python -m l2_agent.kbservice serve [--unix PATH] [--tcp HOST:PORT]``: run the knowledge service.
``python -m l2_agent.kbservice stats|ping [--addr unix:///... | tcp://host:port]``: ask a running one.
"""

from __future__ import annotations

import os

# pyarrow's default pool (mimalloc) keeps ~120 MB of the Parquet reads after the tables are built; the system
# allocator gives them back (measured: the service's USS 302 -> 181 MB). Set before pyarrow is imported.
os.environ.setdefault("ARROW_DEFAULT_MEMORY_POOL", "system")

import argparse  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import signal  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402

from .client import DEFAULT_SOCKET, KbClient  # noqa: E402


def _serve(args) -> None:
    from .localref import LocalRef  # noqa: PLC0415
    from .server import KbServer  # noqa: PLC0415
    from .store import KbStore  # noqa: PLC0415

    started = time.perf_counter()
    store = KbStore()
    if not args.lazy:
        store.preload()
        store.gatekeepers()
        store.signs_dungeons()
        store.find_all_places()
        store.cost_prices()
    tcp = None
    if args.tcp:
        host, port = args.tcp.rsplit(":", 1)
        tcp = (host, int(port))
    server = KbServer(store, unix=None if args.unix == "-" else args.unix, tcp=tcp)
    if not args.lazy:
        LocalRef.keep(store.localref())  # the file this machine's agents read
    server.start()
    logging.info("Knowledge service %s ready in %.1f s", store.version, time.perf_counter() - started)
    done = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: done.set())
    done.wait()
    server.stop()
    logging.info("Stopped: %s", json.dumps(server.stats()))


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m l2_agent.kbservice")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the service")
    s.add_argument("--unix", default=str(DEFAULT_SOCKET), help="the Unix socket ('-': none)")
    s.add_argument("--tcp", default=None, help="HOST:PORT to listen on for agents on other machines")
    s.add_argument("--lazy", action="store_true", help="read the tables on first use, not before listening")
    for name in ("stats", "ping"):
        q = sub.add_parser(name)
        q.add_argument("--addr", default=None, help="unix:///path or tcp://host:port (default: L2_KB or the socket)")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.cmd == "serve":
        _serve(args)
        return
    client = KbClient(args.addr, name="cli")
    if args.cmd == "stats":
        print(json.dumps(client.call("stats"), indent=1))
    else:
        n, started = 200, time.perf_counter()
        for i in range(n):
            client.cache.clear()
            client.call("npc_name", npc_id=20000 + i % 50)
        print(f"{client.addr}: {1000 * (time.perf_counter() - started) / n:.3f} ms a call (cached in the service)")


if __name__ == "__main__":
    main()

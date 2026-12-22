"""
Where an agent's memory grows: ``tracemalloc`` snapshots at set times of a run, and their difference.

``L2_TRACEMALLOC=<dir>`` (``L2_TRACEMALLOC_AT=120,1800,3600`` seconds, ``L2_TRACEMALLOC_FRAMES=8``) makes
``python -m l2_agent`` write ``<dir>/<pid>_<seconds>.snap``. Python's own allocations only (not numpy's or ONNX's
arenas), and the tracing costs some CPU and memory: for a measuring run, not the play.

``python -m l2_agent.memtrace diff A.snap B.snap [--top 30] [--by lineno|traceback|filename]`` prints what grew.
"""

from __future__ import annotations

import argparse
import logging
import os
import threading
import time
import tracemalloc
from pathlib import Path

log = logging.getLogger(__name__)


def start_from_env() -> None:
    """Start tracing and the snapshots when ``L2_TRACEMALLOC`` asks for them."""
    folder = os.environ.get("L2_TRACEMALLOC")
    if not folder:
        return
    out = Path(folder)
    out.mkdir(parents=True, exist_ok=True)
    tracemalloc.start(int(os.environ.get("L2_TRACEMALLOC_FRAMES", "8")))
    at = sorted(int(s) for s in os.environ.get("L2_TRACEMALLOC_AT", "120,1800,3600").split(","))
    started = time.monotonic()

    def run() -> None:
        for second in at:
            time.sleep(max(0.0, started + second - time.monotonic()))
            path = out / f"{os.getpid()}_{second}.snap"
            tracemalloc.take_snapshot().dump(str(path))
            current, peak = tracemalloc.get_traced_memory()
            log.info("tracemalloc snapshot %s: %.1f MB traced (peak %.1f MB)", path, current / 2**20, peak / 2**20)

    threading.Thread(target=run, name="memtrace", daemon=True).start()
    log.info("tracemalloc on: snapshots at %s s into %s", at, out)


def diff(a: str, b: str, top: int = 30, by: str = "lineno") -> None:
    ignore = [tracemalloc.Filter(False, tracemalloc.__file__), tracemalloc.Filter(False, "<frozen importlib._bootstrap>"),
              tracemalloc.Filter(False, "<frozen importlib._bootstrap_external>"), tracemalloc.Filter(False, "<unknown>")]
    first = tracemalloc.Snapshot.load(a).filter_traces(ignore)
    second = tracemalloc.Snapshot.load(b).filter_traces(ignore)
    total_a = sum(s.size for s in first.statistics("filename"))
    total_b = sum(s.size for s in second.statistics("filename"))
    print(f"traced: {total_a / 2**20:.1f} MB -> {total_b / 2**20:.1f} MB ({(total_b - total_a) / 2**20:+.1f} MB)")
    for stat in second.compare_to(first, by)[:top]:
        where = stat.traceback.format(limit=4 if by == "traceback" else 1)
        print(f"{stat.size_diff / 2**20:+8.2f} MB {stat.count_diff:+8d} blocks  now {stat.size / 2**20:7.2f} MB  "
              + " | ".join(line.strip() for line in where if line.strip()))


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m l2_agent.memtrace")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("diff")
    d.add_argument("a")
    d.add_argument("b")
    d.add_argument("--top", type=int, default=30)
    d.add_argument("--by", default="lineno", choices=("lineno", "traceback", "filename"))
    args = p.parse_args(argv)
    diff(args.a, args.b, args.top, args.by)


if __name__ == "__main__":
    main()

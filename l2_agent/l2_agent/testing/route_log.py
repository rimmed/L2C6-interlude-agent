"""
Runs an agent (``python -m l2_agent ...``) and writes every path search it asks for (start, goal, monsters to keep
away from) as a JSON line to a file, for ``astar_parity routes``: the live routes, compared offline.

    python -m l2_agent.testing.route_log routes.jsonl --account ... --agent ...
"""

from __future__ import annotations

import json
import os
import runpy
import sys
import threading


def main() -> None:
    path, args = sys.argv[1], sys.argv[2:]
    from l2_agent import geomap

    lock = threading.Lock()
    original = geomap.GeoMap.find_path

    def find_path(self, start, goal, danger=()):
        rec = {"start": [start.x, start.y, start.z], "goal": [goal.x, goal.y, goal.z],
               "danger": [list(map(float, d)) for d in danger], "pid": os.getpid()}
        with lock, open(path, "a") as f:
            f.write(json.dumps(rec) + "\n")
        return original(self, start, goal, danger)

    geomap.GeoMap.find_path = find_path
    sys.argv = ["l2_agent", *args]
    runpy.run_module("l2_agent", run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()

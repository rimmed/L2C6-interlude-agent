"""
The agent process loads no table or database library and no compiler (numba): they live in the knowledge service (``l2_agent.kbservice``)
and the offline tools. Checked in a fresh interpreter, with everything an agent imports while it plays.

Run from ``l2_agent/``: ``python -m unittest tests.test_imports``.
"""

import json
import subprocess
import sys
import unittest
from pathlib import Path

#: never in an agent (the A* is plain C through ctypes: no numba, llvmlite or scipy either)
FORBIDDEN = ("pandas", "pyarrow", "duckdb", "sklearn", "matplotlib", "torch", "numba", "llvmlite", "scipy", "skia", "pymysql")
#: what an agent imports at the start and while it plays (lazily)
AGENT_MODULES = ("l2_agent.__main__", "l2_agent.mind", "l2_agent.mind.mind", "l2_agent.kbservice.client",
                 "l2_agent.kbservice.localref", "l2_agent.memtrace", "l2_agent.geomap",
                 "l2_agent.pathfinder", "l2_agent.rooms.keeper", "l2_agent.aims.watch")

PROBE = """
import json, sys
for name in {modules!r}:
    __import__(name)
from l2_agent.knowledge import Knowledge
Knowledge("unix:///nonexistent/kb.sock").ref  # the service's absence must not pull in the tables
print(json.dumps(sorted({{m.split(".")[0] for m in sys.modules}})))
"""


class ImportGuard(unittest.TestCase):
    """pandas, pyarrow, DuckDB, numba and the like stay out of the agent process."""

    def test_no_table_libraries_in_the_agent(self):
        out = subprocess.run([sys.executable, "-c", PROBE.format(modules=AGENT_MODULES)], capture_output=True,
                             text=True, cwd=Path(__file__).resolve().parents[1], timeout=120, check=True)
        loaded = set(json.loads(out.stdout.strip().splitlines()[-1]))
        self.assertEqual(sorted(loaded & set(FORBIDDEN)), [], "an agent module imports a table library")


if __name__ == "__main__":
    unittest.main()

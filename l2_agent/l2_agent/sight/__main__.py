"""
``python -m l2_agent.sight [--host 0.0.0.0] [--port 8070] [--state DIR ...]``: the page that shows what an agent sees.
``--state`` is an agent's state directory (default ``checkpoints/agent``); several copies of the code have one each.
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from ..config import STATE_DIR
from ..geomap import GeoMap
from .ground import Ground
from .server import SightServer

log = logging.getLogger("l2_agent.sight")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default="0.0.0.0", help="the address to listen on (no password: a home network only)")
    p.add_argument("--port", type=int, default=8070)
    p.add_argument("--state", type=Path, action="append", help="a state directory, may be given several times")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname).1s %(name)s: %(message)s")
    try:
        ground = Ground(GeoMap())
    except (OSError, RuntimeError) as exc:
        log.warning("No geodata, the page goes without the relief: %s", exc)
        ground = None
    server = SightServer(args.state or [STATE_DIR], ground)
    http = server.serve(args.host, args.port)
    log.info("http://%s:%d", args.host, args.port)
    try:
        http.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()
        http.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

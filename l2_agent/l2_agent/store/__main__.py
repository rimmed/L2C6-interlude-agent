"""``python -m l2_agent.store tidy [--state DIR] [--keep DAYS]``: put the logs of the days before away, once."""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path

from ..config import STATE_DIR
from .logkeeper import KEEP_DAYS, LogKeeper


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m l2_agent.store")
    sub = p.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("tidy", help="compress the logs of the days before, delete the old ones")
    t.add_argument("--state", type=Path, default=STATE_DIR, help="the folder of the agents' state")
    t.add_argument("--keep", type=int, default=KEEP_DAYS, help="days the compressed logs are kept")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    os.nice(19)  # the agents come first
    done = LogKeeper(args.state, args.keep).tidy()
    if done is None:
        logging.info("Another keeper is at work")
    else:
        logging.info("%d put away, %d compressed (%d -> %d MB), %d days deleted", done.moved, done.packed,
                     done.before >> 20, done.after >> 20, done.deleted)


if __name__ == "__main__":
    main()

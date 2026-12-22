"""The start of a forked agent: its own log, session, signals and random state, then the agent's ``main``."""

from __future__ import annotations

import logging
import os
import random
import signal
import sys
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import NoReturn


class ChildBoot:
    """Runs in the forked process; :meth:`run` never returns (``os._exit``, so the host's cleanup never runs twice)."""

    def __init__(self, account: str, argv: list[str], log_path: Path | str,
                 main: Callable[[list[str]], int | None] | None = None):
        self.account = account
        self.argv = list(argv)
        self.log_path = Path(log_path)
        self.main = main

    def run(self) -> NoReturn:
        code = 1
        try:
            os.setsid()  # a Ctrl-C in the host's terminal is not the agents' business: the host stops them
            self._redirect()
            for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGCHLD):
                signal.signal(sig, signal.SIG_DFL)
            self._name()
            self._reseed()
            logging.root.handlers.clear()  # the agent's main configures its own (onto the new stderr)
            main = self.main
            if main is None:
                from ..__main__ import main
            code = main(self.argv) or 0
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
        except BaseException:  # noqa: BLE001 - reported in the agent's log
            traceback.print_exc()
        finally:
            try:
                sys.stdout.flush()
                sys.stderr.flush()
            finally:
                os._exit(code)

    def _redirect(self) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        null = os.open(os.devnull, os.O_RDONLY)
        os.dup2(null, 0)
        os.dup2(fd, 1)
        os.dup2(fd, 2)
        os.close(fd)
        os.close(null)

    def _name(self) -> None:
        """``ps -o comm`` shows ``l2a:<account>`` (the command line stays the host's)."""
        try:
            Path("/proc/self/comm").write_text(f"l2a:{self.account}"[:15])
        except OSError:
            pass

    @staticmethod
    def _reseed() -> None:
        """A fork copies the random state: without this every agent would draw the same numbers."""
        random.seed()
        np = sys.modules.get("numpy")
        if np is not None:
            np.random.seed()

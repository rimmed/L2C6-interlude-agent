"""
Which character a log line is about: one agent process plays several windows (``l2_agent.pilot``), so every line
says whose it is. The window that is being served sets the account (:func:`playing`); the format names it as
``%(account)s``.
"""

from __future__ import annotations

import contextvars
import logging
from contextlib import contextmanager

_account: contextvars.ContextVar[str] = contextvars.ContextVar("l2_account", default="")

FORMAT = "%(asctime)s %(levelname).1s [%(account)s] %(name)s: %(message)s"


@contextmanager
def playing(account: str):
    """The lines logged inside are about ``account``."""
    token = _account.set(account)
    try:
        yield
    finally:
        _account.reset(token)


def set_default(account: str) -> None:
    """The account of the lines logged outside every :func:`playing` (the main window of the process)."""
    _account.set(account)


def current() -> str:
    return _account.get()


class AccountFilter(logging.Filter):
    """Puts the account of the moment into each record (``record.account``)."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.account = _account.get() or "-"
        return True


def install() -> None:
    """The filter on every handler of the root logger, so the format may name ``%(account)s``."""
    for handler in logging.getLogger().handlers:
        if not any(isinstance(f, AccountFilter) for f in handler.filters):
            handler.addFilter(AccountFilter())

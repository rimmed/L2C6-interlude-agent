"""
The bestiary without the knowledge service, for the offline tools and the tests: the same answers out of the same files.
Whatever else is asked gets the answer of a service that is down.
"""

from __future__ import annotations

import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from ..kbservice.bestiary import Bestiary
from ..kbservice.client import KbUnavailable
from ..knowledge import Knowledge


class Books:
    """Stands in for :class:`..kbservice.client.KbClient`."""

    available, version = False, "books"

    def __init__(self):
        self.bestiary = Bestiary()

    def call(self, method: str, **args) -> Any:
        answer = getattr(self.bestiary, method, None)
        if answer is None:
            raise KbUnavailable(f"{method}: only the bestiary is here")
        return answer(**args)


def open_books() -> None:
    """Makes the process read them itself."""
    Knowledge._shared = Knowledge(client=Books())


@contextmanager
def books() -> Iterator[None]:
    """The same for a while."""
    before = Knowledge._shared
    open_books()
    try:
        yield
    finally:
        Knowledge._shared = before


def books_for_module() -> None:
    """For a test module's ``setUpModule``: the books while its tests run."""
    unittest.enterModuleContext(books())

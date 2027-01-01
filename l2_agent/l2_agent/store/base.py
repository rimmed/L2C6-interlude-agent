"""The interface of a store, and a handle on one piece of data in it."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class StoreUnavailable(RuntimeError):
    """
    The store does not answer. Neither an ``OSError`` nor a ``ValueError``, which the readers take for damaged data and
    begin anew on: a player whose memory is out of reach must wait, not start a new life.
    """


class Store(ABC):
    """
    Pieces of data (what ``json`` can hold) by ``kind`` (``"persona"``, ``"prices"``) and ``key`` (the name of the player
    or the account), each read and written whole.
    """

    @abstractmethod
    def load(self, kind: str, key: str) -> Any | None:
        """
        The data, ``None`` when there is none. Damaged data raise ``ValueError`` or ``OSError``, a store out of reach
        :class:`StoreUnavailable`.
        """

    @abstractmethod
    def save(self, kind: str, key: str, data: Any) -> None:
        """Write it down; a store behind a service may take a moment until it is safe."""

    def commit(self, kind: str, key: str, data: Any) -> None:
        """Write it down and come back only when it is safe: an account, a character, a deal."""
        self.save(kind, key, data)

    @abstractmethod
    def remove(self, kind: str, key: str) -> None:
        """Nothing is kept under the key from now on."""

    @abstractmethod
    def version(self, kind: str, key: str) -> Any | None:
        """Differs when the data were written anew, by anybody; ``None``: there are none."""

    #: whether :meth:`append` goes anywhere
    history = False

    def append(self, account: str, rows: list) -> None:
        """What happened to a character (:mod:`.eventlog`): only written, never read back. Files have the raw logs for it."""

    def record(self, kind: str, key: str) -> Record:
        return Record(self, kind, key)

    def same(self, name: str, account: str) -> None:
        """Pieces of a character kept under the player's ``name`` are those of its ``account``."""


class Record:
    """One piece of data of a store: what a class of the play gets to read and write itself."""

    __slots__ = ("key", "kind", "store")

    def __init__(self, store: Store, kind: str, key: str):
        self.store, self.kind, self.key = store, kind, key

    def __str__(self) -> str:
        return f"{self.kind} of {self.key}"

    def __eq__(self, other) -> bool:
        return isinstance(other, Record) and (self.store, self.kind, self.key) == (other.store, other.kind, other.key)

    def __hash__(self) -> int:
        return hash((self.kind, self.key))

    def load(self) -> Any | None:
        return self.store.load(self.kind, self.key)

    def save(self, data: Any) -> None:
        self.store.save(self.kind, self.key, data)

    def commit(self, data: Any) -> None:
        self.store.commit(self.kind, self.key, data)

    def remove(self) -> None:
        self.store.remove(self.kind, self.key)

    def version(self) -> Any | None:
        return self.store.version(self.kind, self.key)

    def exists(self) -> bool:
        return self.version() is not None

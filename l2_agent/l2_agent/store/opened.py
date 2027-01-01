"""
Which store a process uses: the JSON files, or with ``L2_STORE=unix:///...`` (``tcp://host:port``) the service of its
machine, over one connection for all that asks.
"""

from __future__ import annotations

import atexit
import os
import threading
from pathlib import Path

from ..config import STATE_DIR
from .base import Store
from .client import StoreClient
from .files import FileStore

#: the address of the service; not set: the files
ADDRESS = "L2_STORE"

_clients: dict[str, StoreClient] = {}
_lock = threading.Lock()


def open_store(root: Path = STATE_DIR, agent: str = "", **folders: Path | None) -> Store:
    """
    ``agent``: whose process this is, told by the first who asks; "" for one that looks after many. Who names a folder that
    is not the usual one (a test, a tool) gets the files there, whatever is set.
    """
    address = os.environ.get(ADDRESS, "")
    own = Path(root) != STATE_DIR or any(p is not None and Path(p) != STATE_DIR / name for name, p in folders.items())
    if not address or own:
        return FileStore(root, **folders)
    with _lock:
        client = _clients.get(address)
        if client is None:
            client = _clients[address] = StoreClient(address, agent)
            atexit.register(client.close)
        return client

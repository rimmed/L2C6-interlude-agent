"""
Where an agent keeps what it remembers between its sessions.

* :class:`Store` - the interface: pieces of data by kind and key, read and written whole;
* :class:`FileStore` - the same JSON files as ever, below ``<STATE_DIR>``;
* :func:`open_store` - the files, or with ``L2_STORE`` the service before the database;
* :class:`AgentStore` / :class:`CharacterStore` - what one player, and one character of it, keeps: a :class:`Record` each;

The classes of the play get a :class:`Record` and know neither a file nor a table. See ``README.md``.
"""

from .agent_store import AgentStore, CharacterStore
from .base import Record, Store, StoreUnavailable
from .files import FileStore, file_record
from .opened import open_store

__all__ = ["AgentStore", "CharacterStore", "FileStore", "Record", "Store", "StoreUnavailable", "file_record",
           "open_store"]

"""The store in JSON files, one for each piece of data, where they have always been."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from ..config import STATE_DIR
from .base import Record, Store

#: kind -> its file below ``<STATE_DIR>``
FILES = {
    "persona": "persona/{}.json",
    "aims": "aims/{}.json",
    "needs": "needs/{}.json",
    "roster": "roster/{}.json",
    "account": "accounts/{}.json",
    "social": "social/{}.json",
    "clan": "clan/{}.json",
    "clan_heard": "clan/{}.heard.json",
    "prices": "market/prices/{}.json",
    "demand": "market/demand/{}.json",
    "clientele": "market/clientele/{}.json",
    "crafters": "market/crafters/{}.json",
    "circle": "market/circle/{}.json",
    "raids": "raids/{}.json",
    "orders": "market/orders/{}.json",
    "commissions": "market/commissions/{}.json",
    "offline": "market/offline/{}.json",
    "stowed": "market/stowed/{}.json",
    "stockroom": "market/stockroom/{}.json",
    "state": "state_{}.json",
    "status": "status/{}.json",
    "signs": "signs/{}.json",
    "enchant": "enchant/{}.json",
    "tuning": "mind/{}/tuning.json",
    "mode": "mind/{}/mode.json",
}
#: only their owner may read these
SECRET = {"account"}


class FileStore(Store):
    """``folders``: where a folder of :data:`FILES` lies instead (``market=...``)."""

    def __init__(self, root: Path = STATE_DIR, **folders: Path | None):
        self.root = Path(root)
        self.folders = {name: Path(path) for name, path in folders.items() if path is not None}

    def __eq__(self, other) -> bool:
        return isinstance(other, FileStore) and (self.root, self.folders) == (other.root, other.folders)

    def __hash__(self) -> int:
        return hash(self.root)

    def path(self, kind: str, key: str) -> Path:
        file = FILES[kind].format(key)
        folder, _, rest = file.partition("/")
        return self.folders[folder] / rest if rest and folder in self.folders else self.root / file

    def load(self, kind: str, key: str) -> Any | None:
        try:
            return json.loads(self.path(kind, key).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None

    def save(self, kind: str, key: str, data: Any) -> None:
        path = self.path(kind, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        new = path.with_suffix(".tmp")
        text = json.dumps(data, ensure_ascii=False)
        if kind in SECRET:
            new.unlink(missing_ok=True)
            with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
                f.write(text)
        else:
            new.write_text(text, encoding="utf-8")
        new.replace(path)

    def remove(self, kind: str, key: str) -> None:
        self.path(kind, key).unlink(missing_ok=True)

    def version(self, kind: str, key: str) -> int | None:
        try:
            return self.path(kind, key).stat().st_mtime_ns
        except FileNotFoundError:
            return None


class _OneFile(FileStore):
    def path(self, kind: str, key: str) -> Path:
        return self.root


def file_record(path: Path) -> Record:
    """A record in just this file (the tools and the tests)."""
    return _OneFile(path).record("file", Path(path).stem)

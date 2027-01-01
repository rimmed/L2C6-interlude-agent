"""
The pieces that could not be written yet, one file each, so that they outlive the service. They are written only while the
database is away. A password is encrypted long before it comes here.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

FOLDER = Path.home() / ".cache" / "l2store" / "spool"
#: what the database refused lies here for a person to look at
BAD = "refused"


class Spool:
    def __init__(self, folder: Path = FOLDER):
        self.folder = Path(folder)
        (self.folder / BAD).mkdir(parents=True, exist_ok=True)
        self.folder.chmod(0o700)
        self._there = {p.name for p in self.folder.glob("*.json")}

    @staticmethod
    def _name(kind: str, key: str) -> str:
        return f"{kind}-{hashlib.sha1(key.encode()).hexdigest()[:16]}.json"

    def keep(self, kind: str, key: str, agent: str, data: Any, folder: str = "") -> None:
        """On the disk when it comes back."""
        name = self._name(kind, key)
        path = self.folder / folder / name
        new = path.with_suffix(".tmp")
        with open(new, "w", encoding="utf-8") as f:
            json.dump({"kind": kind, "key": key, "agent": agent, "data": data}, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        new.replace(path)
        if not folder:
            self._there.add(name)

    def refuse(self, kind: str, key: str, agent: str, data: Any) -> None:
        self.keep(kind, key, agent, data, BAD)
        self.done(kind, key)

    def done(self, kind: str, key: str) -> None:
        name = self._name(kind, key)
        if name in self._there:
            (self.folder / name).unlink(missing_ok=True)
            self._there.discard(name)

    def left(self) -> list[tuple[str, str, str, Any]]:
        """What the last service could not write: (kind, key, agent, data)."""
        out = []
        for path in sorted(self.folder.glob("*.json")):
            try:
                d = json.loads(path.read_text(encoding="utf-8"))
                out.append((d["kind"], d["key"], d["agent"], d["data"]))
            except (OSError, ValueError, KeyError) as exc:
                log.error("%s is damaged: %s", path, type(exc).__name__)
                path.replace(self.folder / BAD / path.name)
        return out

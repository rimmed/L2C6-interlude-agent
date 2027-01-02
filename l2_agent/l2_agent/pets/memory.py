"""
What a character remembers of its pets between two sessions: where it is in the quests for them as far as the server does not tell,
and the life of each pet. It lies in the character's own state (:class:`..config.State`, the column ``pets`` of the database).
"""

from __future__ import annotations

from typing import Any


class PetMemory:
    """``data``: the dictionary that is saved with the character, changed in place."""

    def __init__(self, data: dict[str, Any] | None = None):
        self.data = {} if data is None else data

    # -- the quests -------------------------------------------------------------------------------------------------

    @property
    def asked(self) -> set[int]:
        """The friends of Martin it has asked (419)."""
        return set(self.data.get("asked", ()))

    def ask(self, friend: int) -> None:
        self.data["asked"] = sorted(self.asked | {friend})

    def ask_again(self) -> None:
        self.data.pop("asked", None)

    @property
    def seen(self) -> bool:
        """Mimyu has looked at the hatchling after the trees (421)."""
        return bool(self.data.get("seen"))

    @seen.setter
    def seen(self, yes: bool) -> None:
        self._put("seen", yes)

    @property
    def fed(self) -> set[int]:
        """The Fairy Trees that have their leaf (421)."""
        return set(self.data.get("fed", ()))

    @fed.setter
    def fed(self, trees: set[int]) -> None:
        self._put("fed", sorted(trees))

    def _put(self, key: str, value) -> None:
        if value:
            self.data[key] = value
        else:
            self.data.pop(key, None)

    # -- the pets ---------------------------------------------------------------------------------------------------

    @property
    def own(self) -> dict[str, dict]:
        """Collar (its object id) -> ``kind`` (its item id), ``since``, ``level``, how often it has ``fallen``, ``dead``: it lies there, its ``name``."""
        return self.data.setdefault("own", {})

    def meet(self, collar: int, kind: int, level: int, now: float) -> bool:
        """Whether it is a new one."""
        known = str(collar) in self.own
        entry = self.own.setdefault(str(collar), {"kind": kind, "since": round(now), "level": level, "fallen": 0})
        entry["level"] = max(entry["level"], level)
        return not known

    def part(self, collar: int) -> dict | None:
        """It is its own no more."""
        return self.own.pop(str(collar), None)


__all__ = ["PetMemory"]

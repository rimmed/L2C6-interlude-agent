"""Which crafters a player knows: what each makes for others, for what fee, and where it sat when last seen."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

#: a store seen this long ago may stand there still: it is worth the way; a crafter not met for so long is forgotten
SITS_S, KNOWN_S = 1800.0, 3 * 24 * 3600.0
#: the crafters kept, those met last
KEPT = 40


@dataclass
class Crafter:
    """One of them, as its store looked last."""

    name: str
    town: str
    at: float
    #: recipe number -> fee for one run
    fees: dict[int, int] = field(default_factory=dict)
    #: the most MP it has: a recipe over that it can never make
    max_mp: int = 0
    #: it was not there any more, or could not work now: not gone to before that time
    off_until: float = 0.0


class KnownCrafters:
    """The memory of one player."""

    def __init__(self, path: Path | None = None, clock: Callable[[], float] = time.time):
        self.path = path
        self.clock = clock
        self.met: dict[str, Crafter] = {}
        if path is not None and path.exists():
            self._load()

    def seen(self, name: str, town: str, fees: dict[int, int], max_mp: int = 0) -> None:
        """Its store was looked into."""
        if not name or not fees:
            return
        self.met[name] = Crafter(name, town, self.clock(), {int(i): int(f) for i, f in fees.items()}, int(max_mp))
        self.met = {c.name: c for c in sorted(self.met.values(), key=lambda c: -c.at)[:KEPT]}
        self._save()

    def heard(self, name: str, town: str, fees: dict[int, int]) -> None:
        """It told of its work in the chat; ``fees`` as far as it named them, else a guess. What its store showed stays."""
        if not name or not fees:
            return
        old = self.met.get(name)
        if old is not None and self.clock() - old.at < KNOWN_S:
            self.seen(name, town or old.town, {**fees, **old.fees}, old.max_mp)
        else:
            self.seen(name, town, fees)

    def told(self, name: str, recipe_id: int, fee: int) -> None:
        """The fee it named to this player."""
        if name in self.met:
            self.met[name].fees[int(recipe_id)] = int(fee)
            self._save()

    def put_off(self, name: str, seconds: float = SITS_S) -> None:
        """It was not where it was seen, or it cannot work now."""
        if name in self.met:
            self.met[name].off_until = self.clock() + seconds
            self._save()

    def all(self) -> list[Crafter]:
        now = self.clock()
        return [c for c in self.met.values() if now - c.at < KNOWN_S]

    def recipes(self) -> frozenset[int]:
        return frozenset(i for c in self.all() for i in c.fees)

    def sits(self, crafter: Crafter) -> bool:
        """It may still sit where it was seen."""
        now = self.clock()
        return now - crafter.at < SITS_S and now >= crafter.off_until

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.path.with_suffix(".tmp")
        new.write_text(json.dumps([asdict(c) for c in self.met.values()]), encoding="utf-8")
        new.replace(self.path)

    def _load(self) -> None:
        try:
            for row in json.loads(self.path.read_text(encoding="utf-8")):
                self.met[row["name"]] = Crafter(**{**row, "fees": {int(i): int(f) for i, f in row["fees"].items()}})
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            self.met = {}

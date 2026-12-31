"""
The characters of one player that work for one another: its crafters, and those they work for. Each writes down what it can
make and what it lacks; one does not learn what the other makes already, and makes for it what that one lacks.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .recipes import Recipe

log = logging.getLogger(__name__)

#: from this level on a dwarf makes gear of grade A
TOP_FROM = 55
#: a dwarf not played for so long is not counted on
FRESH_S = 14 * 24 * 3600.0


@dataclass(frozen=True)
class CraftRole:
    """What one dwarf of several is mostly for: only a weight on what it would earn with a thing, by its grade."""

    name: str
    #: grade ("": none) -> weight; 1 for those that are not here
    weights: dict[str, float] = field(default_factory=dict)

    def weight(self, grade: str) -> float:
        return self.weights.get(grade, 1.0)

    @classmethod
    def of(cls, level: int, others: list[int]) -> "CraftRole":
        """``others``: the levels of the other dwarves. Before one of them makes top gear all are alike."""
        if not others or max(level, *others) < TOP_FROM or level == max(others):
            return ANY
        return TOP if level > max(others) else COMMON


ANY = CraftRole("any")
#: resources, parts, shots, gear of the grades D and C
COMMON = CraftRole("common", {"A": 0.3, "S": 0.3})
#: gear of the grades A and S; the parts come from the other one
TOP = CraftRole("top", {"": 0.3, "D": 0.3, "C": 0.5})


@dataclass
class Smith:
    """What one dwarf of the circle told of itself."""

    account: str
    name: str = ""
    level: int = 0
    #: its level of Create Item (0: no crafter), and the free places in its book
    craft: int = 0
    room: int = 0
    adena: int = 0
    position: list[int] = field(default_factory=list)
    recipes: list[int] = field(default_factory=list)
    #: what it lacks for the piece it wants to make next and somebody could make (item id -> count)
    needs: dict[int, int] = field(default_factory=dict)
    at: float = 0.0


class CraftCircle:
    """The circle as one of its dwarves, ``account``, sees it. Without ``path`` it is alone."""

    def __init__(self, account: str = "", path: Path | None = None,
                 recipes: Callable[[list[int]], list[Recipe]] = lambda _ids: [],
                 clock: Callable[[], float] = time.time):
        self.account = account
        self.path = path
        self.recipes = recipes
        self.clock = clock
        self._read_at: int | None = None
        self._smiths: dict[str, Smith] = {}
        #: product -> the recipe one of the others makes it by
        self._made: dict[int, Recipe] | None = None

    def others(self) -> list[Smith]:
        self._read()
        now = self.clock()
        return [s for s in self._smiths.values() if s.account != self.account and now - s.at < FRESH_S]

    def role(self, level: int) -> CraftRole:
        return CraftRole.of(level, [s.level for s in self.others() if s.craft])

    def maker(self, item_id: int) -> Recipe | None:
        """The recipe another one makes it by."""
        others = self.others()
        if self._made is None:
            ids = sorted({i for s in others for i in s.recipes})
            found = self.recipes(ids) if ids else []
            if ids and not found:
                return None  # the reference is unavailable: asked again next time
            self._made = {r.product_id: r for r in found}
        return self._made.get(item_id)

    def needs(self) -> dict[int, int]:
        """What the others lack, together."""
        out: dict[int, int] = {}
        for smith in self.others():
            for item_id, count in smith.needs.items():
                out[item_id] = out.get(item_id, 0) + count
        return out

    def learner(self, recipe: Recipe) -> Smith | None:
        """The one who could learn a recipe there is no place for here."""
        return next((s for s in self.others() if s.room > 0 and s.craft >= recipe.level and recipe.dwarven
                     and recipe.id not in s.recipes), None)

    def tell(self, smith: Smith) -> None:
        """Write down this dwarf as it is now."""
        self._write(smith)

    def handed(self, account: str, items: dict[int, int], adena: int = 0) -> None:
        """``account`` was given ``items`` for its needs."""
        self._read()
        smith = self._smiths.get(account)
        if smith is not None:
            smith.needs = {i: n - items.get(i, 0) for i, n in smith.needs.items() if n > items.get(i, 0)}
            smith.adena += adena
            self._write(smith)

    # -- the file --------------------------------------------------------------------------------------------------------

    def _read(self) -> None:
        if self.path is None:
            return
        try:
            changed = self.path.stat().st_mtime_ns
            if changed == self._read_at:
                return
            rows = json.loads(self.path.read_text(encoding="utf-8"))
            self._smiths = {r["account"]: Smith(**{**r, "needs": {int(i): int(n) for i, n in r["needs"].items()}})
                            for r in rows}
            self._read_at, self._made = changed, None
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            log.warning("%s is damaged: the dwarf counts on nobody", self.path)

    def _write(self, smith: Smith) -> None:
        if self.path is None:
            return
        self._read()
        self._smiths[smith.account], self._made = smith, None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.path.with_suffix(".tmp")
        new.write_text(json.dumps([asdict(s) for s in self._smiths.values()]), encoding="utf-8")
        new.replace(self.path)
        self._read_at = self.path.stat().st_mtime_ns

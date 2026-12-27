"""
Whom one character sells to: the weapons the players it saw had in their hands. The grade says the level a player has
reached, the price what it pays for gear. So a crafter of level 70 on a young server knows that nobody there wears what
only it can make, before it has asked anybody.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path

from ..gear import grade_of

#: a thing this share of the players would wear and pay for sells as well as a thing can
COMMON = 0.3
#: a player who carries a weapon of this price pays so much more for the next piece
STEP_UP = 3.0
#: at first so many unknown players, who buy anything, are counted with those seen; half as many with each ten more
#: seen: one sword for 50 millions that might sell after all would outweigh a whole book of what does sell
UNKNOWN, HALVED_BY = 5.0, 10.0
#: a player not seen for so long is forgotten; so many are remembered
SEEN_S, KEPT = 3 * 24 * 3600.0, 400


class Clientele:
    """The players one character has seen, by the weapon in hand."""

    def __init__(self, item: Callable[[int], dict | None], price: Callable[[int], float], path: Path | None = None,
                 clock: Callable[[], float] = time.time):
        self.item = item
        self.price = price
        self.path = path
        self.clock = clock
        #: name -> (when, the weapon)
        self.seen: dict[str, tuple[float, int]] = {}
        if path is not None and path.exists():
            self._load()

    def look(self, players: dict[int, dict]) -> None:
        """The players in sight now (``Session.player_info``)."""
        now = self.clock()
        for info in list(players.values()):
            if info.get("name") and info.get("weapon") and self._is_weapon(info["weapon"]):
                self.seen[info["name"]] = (now, int(info["weapon"]))
        self._forget(now)

    def interest(self, item_id: int) -> float:
        """
        How well ``item_id`` meets the players, 0: nobody seen would use it, 1: enough of them, or nobody was seen
        yet. Gear and shots of a grade are for the players of that grade, gear also only for those who can pay it.
        """
        row = self.item(item_id)
        if row is None:
            return 1.0
        gear = row["type"] in ("Weapon", "Armor")
        most = [self.price(weapon) * STEP_UP for _, weapon in self.seen.values()
                if self._grade(weapon) == grade_of(row)]
        price = self.price(item_id) if gear else 0.0
        buyers = sum(price <= m for m in most)
        unknown = UNKNOWN * 0.5 ** (len(self.seen) / HALVED_BY)
        return min((buyers + unknown * COMMON) / (len(self.seen) + unknown) / COMMON, 1.0)

    def _is_weapon(self, item_id: int) -> bool:
        row = self.item(int(item_id))
        return row is not None and row["type"] == "Weapon"

    def _grade(self, item_id: int) -> str | None:
        row = self.item(item_id)
        return grade_of(row) if row is not None else None

    def _forget(self, now: float) -> None:
        fresh = [(at, name, weapon) for name, (at, weapon) in self.seen.items() if now - at < SEEN_S]
        self.seen = {name: (at, weapon) for at, name, weapon in sorted(fresh)[-KEPT:]}

    # -- kept between runs ---------------------------------------------------------------------------------------------

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.path.with_suffix(".tmp")
        new.write_text(json.dumps(self.seen), encoding="utf-8")
        new.replace(self.path)

    def _load(self) -> None:
        try:
            rows = json.loads(self.path.read_text(encoding="utf-8"))
            self.seen = {str(name): (float(at), int(weapon)) for name, (at, weapon) in rows.items()}
        except (OSError, ValueError, TypeError, AttributeError):
            self.seen = {}

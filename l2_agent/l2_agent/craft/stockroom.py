"""What a crafter keeps in the warehouse. A private warehouse is the same one in every town."""

from __future__ import annotations

import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)


class Stockroom:
    """
    The things one character has put into its private warehouse, remembered between the visits (and between sessions
    in ``path``). The list the warehouse shows when things are taken out is the truth; a deposit is added to it.
    """

    def __init__(self, trader, traveller, path: Path | None = None):
        self.trader = trader
        self.traveller = traveller
        self.path = path
        self.counts: dict[int, int] = {}
        #: the whole list was seen once: what lies there from before is known
        self.known = False
        if path is not None and path.exists():
            try:
                kept = json.loads(path.read_text(encoding="utf-8"))
                self.counts = {int(i): int(n) for i, n in kept["counts"].items()}
                self.known = bool(kept["known"])
            except (OSError, ValueError, AttributeError, KeyError, TypeError):
                log.warning("%s is damaged: the warehouse counts as empty until it is seen", path)
        if trader is not None:
            trader.stockroom = self

    def count(self, item_id: int) -> int:
        return self.counts.get(item_id, 0)

    # -- told by the trader ----------------------------------------------------------------------------------------------

    def seen(self, items: list[dict]) -> None:
        """The whole list of the warehouse."""
        self.counts, self.known = {}, True
        for item in items:
            self.counts[item["item_id"]] = self.counts.get(item["item_id"], 0) + int(item["count"])
        self._save()

    def moved(self, item_id: int, count: int) -> None:
        """``count`` went in, or out when it is negative."""
        left = self.counts.pop(item_id, 0) + count
        if left > 0:
            self.counts[item_id] = left
        self._save()

    # -- the crafter -----------------------------------------------------------------------------------------------------

    def look(self) -> bool:
        """See what lies there. An empty warehouse shows no list: then it is known to be empty."""
        self.fetch(set(), look=True)
        if not self.known and self.traveller is not None \
                and self.traveller.nearest_type("Warehouse", exclude=self.trader.no_warehouse) is not None:
            self.known = True
            self._save()
        return self.known

    def fetch(self, item_ids: set[int], look: bool = False) -> list[int]:
        """Take the whole stacks of ``item_ids`` out at the nearest warehouse; the ids taken."""
        if not (item_ids or look) or self.trader is None or self.traveller is None:
            return []
        for _ in range(2):  # the nearest may be a freightman: then the next one
            keeper = self.traveller.nearest_type("Warehouse", exclude=self.trader.no_warehouse)
            if keeper is None:
                return []
            taken = self.trader.withdraw(keeper, item_ids)
            if taken or keeper not in self.trader.no_warehouse:
                return taken
        return []

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.path.with_suffix(".tmp")
        new.write_text(json.dumps({"known": self.known, "counts": self.counts}), encoding="utf-8")
        new.replace(self.path)

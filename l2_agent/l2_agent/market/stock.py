"""
What a character may part with, what it keeps and what it buys.

The rules are those of a player going through the bag in town: adena, shots, potions, scrolls and quest items stay;
spoil materials, recipes, spare gear and the rest of the loot are batches to dispose of; a crafter (a dwarf) and a
careful player want the materials themselves later.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

ADENA = 57
#: kinds of etc items never parted with
KEPT_KINDS = ("POTION", "ELIXIR", "SCROLL", "ARROW", "LURE", "PET_COLLAR", "SCRL_ENCHANT_WP", "SCRL_ENCHANT_AM",
              "BLESS_SCRL_ENCHANT_WP", "BLESS_SCRL_ENCHANT_AM")
#: Race ids: a dwarf crafts
DWARF = 4


@dataclass(frozen=True)
class Batch:
    """One stack (or one piece of gear) to dispose of."""

    item_id: int
    object_id: int
    count: int
    name: str
    kind: str
    #: 0-1: how likely the character needs it itself later (crafting, a quest, the next grade)
    need: float = 0.0


class StockPolicy:
    """Sorts a character's bag."""

    def __init__(self, item: Callable[[int], dict | None], conscientiousness: float = 0.5, race: int | None = None,
                 keep: set[int] | frozenset = frozenset()):
        self.item = item  # the item's row by id (:meth:`l2_agent.knowledge.Knowledge.item`), None when unknown
        self.conscientiousness = conscientiousness
        self.race = race
        self.keep = set(keep) | {ADENA}

    def _row(self, item_id: int):
        return self.item(item_id)

    def kind(self, item_id: int) -> str:
        """``keep``, ``material``, ``recipe``, ``gear``, ``dye``, ``loot`` or ``junk`` (worth nothing to anybody)."""
        row = self._row(item_id)
        if item_id in self.keep or row is None:
            return "keep"
        if _flag(row.get("is_questitem")) is True or _flag(row.get("is_tradable")) is False:
            return "keep"
        etc = row.get("etcitem_type")
        if isinstance(etc, str) and etc in KEPT_KINDS:
            return "keep"
        if etc == "MATERIAL":
            return "material"
        if etc == "RECIPE":
            return "recipe"
        if etc == "DYE":
            return "dye"
        if row.get("type") in ("Weapon", "Armor"):
            return "gear"
        price = row.get("price")
        return "junk" if price is None or price != price or price <= 0 else "loot"

    def need(self, item_id: int, kind: str) -> float:
        """How likely the character wants the item itself later."""
        crafter = self.race == DWARF
        if kind == "material":
            return 0.6 if crafter else 0.1 + 0.2 * self.conscientiousness
        if kind == "recipe":
            return 0.7 if crafter else 0.05
        if kind == "dye":
            return 0.3
        return 0.0

    def batches(self, carried: list[dict]) -> list[Batch]:
        """The stacks of ``carried`` (inventory entries) that may go: not equipped, not kept, worth something."""
        out = []
        for item in carried:
            item_id = int(item.get("item_id", 0))
            if item.get("equipped") or item_id in self.keep:
                continue
            kind = self.kind(item_id)
            if kind in ("keep", "junk"):
                continue
            row = self._row(item_id)
            out.append(Batch(item_id, int(item.get("object_id", 0)), int(item.get("count", 1)), str(row["name"]), kind,
                             self.need(item_id, kind)))
        return out

    @staticmethod
    def wanted(carried: dict[int, int], targets: dict[int, int]) -> dict[int, int]:
        """What to buy to have ``targets`` (item id -> count) from ``carried`` (item id -> count)."""
        return {i: n - carried.get(i, 0) for i, n in targets.items() if n > carried.get(i, 0)}


def _flag(value) -> bool | None:
    """A yes / no column of the item table: ``None`` when not set (the default of the item)."""
    if value is None or (isinstance(value, float) and value != value):
        return None
    return bool(value)

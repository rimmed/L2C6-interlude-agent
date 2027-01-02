"""
What a character may part with, what it keeps and what it buys.

The rules are those of a player going through the bag in town: adena, shots, potions, scrolls and quest items stay;
spoil materials, recipes, spare gear and the rest of the loot are batches to dispose of; a crafter and a careful player
want the materials themselves later. A crafter sells what it makes, over its own supply.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ..enchant.keys import DELUXE
from ..knowledge import CRYSTAL_IDS

ADENA = 57
#: kinds of etc items never parted with
KEPT_KINDS = ("POTION", "ELIXIR", "SCROLL", "ARROW", "LURE", "PET_COLLAR")
#: enchant scrolls: goods to who knows what to do with them (:mod:`l2_agent.enchant`), else kept as well
ENCHANT_KINDS = ("SCRL_ENCHANT_WP", "SCRL_ENCHANT_AM", "BLESS_SCRL_ENCHANT_WP", "BLESS_SCRL_ENCHANT_AM")
#: the level of Create Item that makes a crafter: a Scavenger, a dwarf as well, stays at 1 and can make hardly a thing
CRAFTER_FROM = 2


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
    #: only a part of what is in the bag, the rest stays: nothing for the merchant or the warehouse, which take it all
    part: bool = False
    #: a piece of gear enchanted so far
    plus: int = 0


class StockPolicy:
    """Sorts a character's bag."""

    def __init__(self, item: Callable[[int], dict | None], conscientiousness: float = 0.5,
                 keep: set[int] | frozenset = frozenset(), craft_level: Callable[[], int] = lambda: 0):
        self.item = item  # the item's row by id (:meth:`l2_agent.knowledge.Knowledge.item`), None when unknown
        self.conscientiousness = conscientiousness
        #: the level of the skill Create Item
        self.craft_level = craft_level
        #: a crafter: the things it makes, and what it does not part with (item id -> count)
        self.products: Callable[[], set[int]] = set
        self.held_back: Callable[[], dict[int, int]] = dict
        #: ... and the recipes that are no use to it
        self.spare_recipes: Callable[[], set[int]] = set
        self.keep = set(keep) | {ADENA}
        #: the gear of the bag that is better than the worn: it is to be put on, not sold
        self.to_wear: Callable[[], set[int]] = set
        #: the enchant scrolls it keeps for itself (item id -> count), the others are goods; ``None``: all are kept
        self.scrolls_kept: Callable[[], dict[int, int]] | None = None
        #: things without a price that only players deal in: item id -> how many it keeps (the fragments of the Rift)
        self.tokens: Callable[[], dict[int, int]] = dict
        #: what a quest of its own asks for: item id -> how many it keeps
        self.goods: Callable[[], dict[int, int]] = dict
        #: the collars, flutes and bugles (object ids) whose pets it would give away; the others it never sells
        self.pets: Callable[[], set[int]] = set

    def _row(self, item_id: int):
        return self.item(item_id)

    def kind(self, item_id: int) -> str:
        """``keep``, ``material``, ``recipe``, ``gear``, ``dye``, ``scroll``, ``key`` (to a treasure chest), ``loot`` or ``junk`` (worth nothing to anybody)."""
        row = self._row(item_id)
        if item_id in self.keep or row is None:
            return "keep"
        if item_id in self.tokens():
            return "loot"
        if _flag(row.get("is_questitem")) is True or _flag(row.get("is_tradable")) is False:
            return "keep"
        etc = row.get("etcitem_type")
        if isinstance(etc, str) and etc in KEPT_KINDS:
            return "keep"
        if isinstance(etc, str) and etc in ENCHANT_KINDS:
            return "keep" if self.scrolls_kept is None else "scroll"
        if item_id in DELUXE and self.scrolls_kept is not None:
            return "key"
        if etc == "MATERIAL" or item_id in CRYSTAL_IDS:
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
        crafter = self.craft_level() >= CRAFTER_FROM
        if item_id in CRYSTAL_IDS:  # what its work needs is held back, the rest is for summoners
            return 0.05
        if kind == "material":
            return 0.6 if crafter else 0.1 + 0.2 * self.conscientiousness
        if kind == "recipe":
            return 0.7 if crafter and item_id not in self.spare_recipes() else 0.05
        if kind == "dye":
            return 0.3
        return 0.0

    def batches(self, carried: list[dict]) -> list[Batch]:
        """The stacks of ``carried`` (inventory entries) that may go: not equipped, not kept, worth something."""
        out, products, back, own = [], self.products(), dict(self.held_back()), self.to_wear()
        if self.scrolls_kept is not None:
            back.update(self.scrolls_kept())
        back.update(tokens := self.tokens())
        for item_id, count in self.goods().items():
            back[item_id] = back.get(item_id, 0) + count
        pets = self.pets()
        for item in carried:
            item_id = int(item.get("item_id", 0))
            if item.get("object_id") in pets and (row := self._row(item_id)) is not None:
                out.append(Batch(item_id, int(item["object_id"]), 1, str(row["name"]), "pet", part=True, plus=int(item.get("enchant") or 0)))
                continue
            made = item_id in products
            if item.get("equipped") or item_id in own or item_id in self.keep and not made:
                continue
            kind = "product" if made else self.kind(item_id)
            if kind in ("keep", "junk"):
                continue
            row, count = self._row(item_id), int(item.get("count", 1))
            stays = min(back.get(item_id, 0), count)
            if stays:
                back[item_id] -= stays
            if row is None or count <= stays:
                continue
            out.append(Batch(item_id, int(item.get("object_id", 0)), count - stays, str(row["name"]), kind,
                             self.need(item_id, kind), part=made or stays > 0 or item_id in tokens, plus=int(item.get("enchant") or 0)))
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

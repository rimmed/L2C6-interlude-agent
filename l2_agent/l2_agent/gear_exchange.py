"""
Gear of no grade given to a merchant for the next better piece: the merchants of the starting villages, Gludin and Gludio
take the old piece and 110 % of the difference in price, without the tax ("Exchange equipment", multisell 003). Who buys
instead pays the whole price with 15-20 % of tax and gets half the price of the old piece: 2026-12-31 the 400 agents did.
"""

from __future__ import annotations

import heapq
import logging
import time
from dataclasses import dataclass
from functools import cached_property

log = logging.getLogger(__name__)

#: the merchants' link to it; their list shows only what is in the bag, not what is worn
LINK = r"exc_multisell 0*3$"
#: what a merchant pays for the old piece
RESALE = 0.5
#: after an exchange that failed none is tried for so long
REFUSED_S = 1800.0
#: so many times it dresses after one: the server puts on one ring at a time
DRESS = 3


@dataclass(frozen=True)
class ExchangePlan:
    """One way to a better piece."""

    #: the entry of the inventory it gives
    given: dict
    #: the pieces it gets, one after the other, the last is the one it wants
    steps: tuple[int, ...]
    adena: int
    #: what the old piece would have brought at a merchant
    resale: int

    @property
    def item(self) -> int:
        return self.steps[-1]

    @property
    def cost(self) -> int:
        """To compare with the price of the piece in a shop, after which the old one may be sold."""
        return self.adena + self.resale


class ExchangeTable:
    """Which piece becomes which, and for how much (:meth:`~.knowledge.Knowledge.gear_exchanges`)."""

    def __init__(self, raw: dict):
        self.npcs = frozenset(int(n) for n in raw["npcs"])
        self._next: dict[int, list[tuple[int, int]]] = {}
        for given, adena, got in raw["offers"]:
            self._next.setdefault(int(given), []).append((int(adena), int(got)))
        self._ways: dict[int, dict[int, tuple[int, tuple[int, ...]]]] = {}

    def ways(self, item_id: int) -> dict[int, tuple[int, tuple[int, ...]]]:
        """All that ``item_id`` can become, step by step: piece -> (adena, the pieces on the way to it with itself)."""
        if item_id not in self._next:
            return {}
        if item_id not in self._ways:
            found: dict[int, tuple[int, tuple[int, ...]]] = {}
            heap: list[tuple[int, tuple[int, ...]]] = [(0, ())]
            while heap:
                adena, steps = heapq.heappop(heap)
                here = steps[-1] if steps else item_id
                if here in found:
                    continue
                if steps:
                    found[here] = adena, steps
                for more, got in self._next.get(here, ()):
                    if got not in found and got != item_id:
                        heapq.heappush(heap, (adena + more, (*steps, got)))
            self._ways[item_id] = found
        return self._ways[item_id]


class GearExchange:
    """Exchanges the gear of one character."""

    def __init__(self, equipment, clock=time.time):
        self.equipment = equipment
        self.clock = clock
        self._refused_at = -1e9

    @property
    def _table(self) -> ExchangeTable | None:
        ask = getattr(self.equipment.session.knowledge, "gear_exchanges", None)
        return ask(ExchangeTable) if ask is not None else None

    @cached_property
    def _never(self) -> frozenset[int]:
        from .equipment import KEEP, LENT  # noqa: PLC0415  (it imports this module)

        return frozenset(KEEP) | LENT

    # -- what it could get ---------------------------------------------------------------------------------------------

    def npcs(self) -> frozenset[int]:
        """The merchants who exchange."""
        table = self._table
        return table.npcs if table is not None else frozenset()

    def plans(self) -> list[ExchangePlan]:
        """Every better piece it could have for one of its own; an enchanted one is not given, the enchantment would go."""
        e, table = self.equipment, self._table
        if table is None or e._held or self.clock() - self._refused_at < REFUSED_S:
            return []
        k, out, seen = e.session.knowledge, [], set()
        for entry in e.own.bag():
            item_id, worn = int(entry["item_id"]), bool(entry.get("equipped"))
            if (item_id, worn) in seen or entry.get("enchant") or item_id in e.wanted or item_id in self._never:
                continue
            seen.add((item_id, worn))
            ways = table.ways(item_id)
            row = k.item(item_id) if ways else None
            if row is None:
                continue
            resale = int(float(row["price"] or 0) * RESALE) if row.get("is_sellable") is not False else 0
            out += [ExchangePlan(entry, steps, adena, resale) for adena, steps in ways.values()]
        return out

    def gain(self, plan: ExchangePlan, worn: dict[str, float]) -> float:
        """How much stronger the character gets: of two rings the better one may be the one it gives."""
        own, k = self.equipment.own, self.equipment.session.knowledge
        gain = own.gain(k.item(plan.item), worn)
        if plan.given.get("equipped"):
            gain = min(gain, own.strength(k.item(plan.item)) - own.strength(k.item(plan.given["item_id"])))
        return gain

    # -- the exchange --------------------------------------------------------------------------------------------------

    def do(self, plan: ExchangePlan, npc_id: int) -> bool:
        """At ``npc_id``: take the old piece off, exchange it, dress again; whether it has the piece it wanted."""
        e = self.equipment
        s, given = e.session, int(plan.given["item_id"])
        if s.adena < plan.adena:
            return False
        if e.traveller.visit(npc_id) is None:  # there first: it does not walk through the town undressed
            return self._refuse(plan, "the merchant does not answer")
        try:
            # the list leaves an item out when any one of its kind is worn: both of two equal rings come off
            for item in [i for i in s.char.items if i["item_id"] == given and i.get("equipped")]:
                if not e._take_off(item):
                    return self._refuse(plan, "it does not come off")
            for step in plan.steps:
                if not e.trader.exchange(npc_id, step, LINK):
                    return self._refuse(plan, s.knowledge.item_name(step))
            log.info("Exchanged %s for %s: %d adena", s.knowledge.item_name(given), s.knowledge.item_name(plan.item), plan.adena)
            return True
        finally:  # whatever happened, it does not go on without its weapon
            for _ in range(DRESS):
                before = e._equipped_ids()
                e.wear_best()
                if e._equipped_ids() == before:
                    break

    def _refuse(self, plan: ExchangePlan, why: str) -> bool:
        self._refused_at = self.clock()
        log.warning("No exchange of %s: %s", self.equipment.session.knowledge.item_name(plan.given["item_id"]), why)
        return False

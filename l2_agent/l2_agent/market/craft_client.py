"""
Orders at another player's craft store. The server takes the goods out of the customer's bag and the fee with them, for a run
that fails as well, so before each run the client looks at what the store shows: the recipe must be on its list, at the fee
agreed with itself, and the crafter must have the MP.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from l2_client import packets

from ..craft.bill import Step
from .browse import ShopBrowser
from .journal import MarketLog

log = logging.getLogger(__name__)

#: SystemMessages that end an order: the crafter's MP, the own adena, the goods ("You are missing $s2 $s1 ...")
REFUSALS = {24: "no mp", 279: "no adena", 854: "no goods"}
#: a fee this much over the one it reckoned with is another price
DEARER = 1.1
#: so long it waits at the store for the MP of the crafter, looking again now and then
WAITS_S, LOOKS_S = 120.0, 15.0
#: the server answers a run at once
ANSWER_S = 5.0


@dataclass
class Service:
    """What came of an order."""

    #: ``done``, ``failed`` (the recipe did not work) or why it was not made
    status: str = ""
    fees: int = 0
    #: how many of the ordered thing came of it, all runs together
    count: int = 0
    jobs: list[dict] = field(default_factory=list)


class CraftClient:
    """The customer's side of a craft store."""

    def __init__(self, session, browser: ShopBrowser, log_: MarketLog | None = None):
        self.session = session
        self.browser = browser
        self.log = log_

    def order(self, object_id: int | None, steps: list[Step], fees: dict[int, int], stop: Callable[[], bool] | None = None,
              name: str = "") -> Service:
        """
        Have ``steps`` made one run after the other in the store of ``object_id``, each at its fee of ``fees``; ``None``: the store
        of ``name`` is not there any more.
        """
        s, out = self.session, Service("gone")
        name = name or (s.shops.get(object_id) or {}).get("name", "")
        for step in steps if object_id is not None else ():
            for _ in range(step.runs):
                out.status = self._run(object_id, step.recipe, fees[step.recipe.id], out, stop)
                if out.status != "done":
                    break
            if out.status != "done":
                break
        out.count = sum(j["count"] for j in out.jobs if j["item_id"] == steps[-1].recipe.product_id)
        s.settle_bag()
        log.info("Order at %s: %s, %d adena", name, out.status, out.fees)
        if self.log:
            self.log.write("craft_order", **{"with": name}, status=out.status, fees=out.fees,
                           recipe=steps[-1].recipe.id, item_id=steps[-1].recipe.product_id, count=out.count,
                           jobs=[{k: j[k] for k in ("item_id", "count", "fee")} for j in out.jobs])
        return out

    def _run(self, object_id: int, recipe, fee: int, out: Service, stop: Callable[[], bool] | None) -> str:
        s = self.session
        why = self._offered(object_id, recipe, fee, stop)
        if why:
            return why
        if any(s.item_count(i) < n for i, n in recipe.ingredients):
            return "no goods"
        since, seen = time.time(), len([j for j in s.craft_jobs if j["side"] == "by"])

        def job() -> dict | None:
            mine = [j for j in s.craft_jobs if j["side"] == "by" and j["time"] >= since and j["item_id"] == recipe.product_id]
            return mine[-1] if mine and len([j for j in s.craft_jobs if j["side"] == "by"]) > seen else None

        def refused() -> str:
            return next((REFUSALS[i] for at, i in s.system_messages if at >= since and i in REFUSALS), "")

        s.send(packets.build_recipe_shop_make_info(object_id, recipe.id))
        s.idle(1.0)  # the window with the goods, as a player reads it
        since = time.time()
        s.transact(packets.build_recipe_shop_make_item(object_id, recipe.id))
        s.wait_until(lambda: job() is not None or bool(refused()), ANSWER_S)
        s.goods_gone(time.time())
        made = job()
        if made is None:
            return refused() or "no answer"
        out.jobs.append(made)
        out.fees += made["fee"]
        return "done" if made["count"] else "failed"

    def _offered(self, object_id: int, recipe, fee: int, stop: Callable[[], bool] | None) -> str:
        """Why the store cannot make it now, ``""``: it can. It waits a little for the crafter's MP."""
        until = time.time() + WAITS_S
        while True:
            got = self.browser.look(object_id)
            if got is None or got["kind"] != "craft":
                return "gone"
            price = next((i["price"] for i in got["items"] if i["recipe_id"] == recipe.id), None)
            if price is None:
                return "not offered"
            if price > fee * DEARER:
                return "dearer"
            if price > self.session.adena:
                return "no adena"
            if got["mp"] >= recipe.mp:
                return ""
            if got["max_mp"] < recipe.mp or time.time() >= until or stop is not None and stop():
                return "no mp"
            self.session.idle(LOOKS_S)

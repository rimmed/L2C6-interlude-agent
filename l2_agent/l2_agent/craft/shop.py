"""
The craft store: the character sits on the market and makes things out of the goods of whoever clicks it, for a fee.

The server takes the fee and the goods out of the customer's bag and puts the piece there; the crafter gives its MP. The fee
is taken for a failed run too. The list is not kept between logins (``StoreRecipeShopList``): it is sent each time.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from l2_client import packets

from ..market.journal import MarketLog
from ..market.shop import NO_STORE_HERE, REFUSED

if TYPE_CHECKING:
    from .service import Offer

log = logging.getLogger(__name__)

#: "You cannot open a Private Workshop here."
NO_WORKSHOP_HERE = 1297


class CraftShop:
    """The craft store of one character."""

    def __init__(self, session, log_: MarketLog | None = None):
        self.session = session
        self.log = log_
        self.opened_at = 0.0
        self.listed: list[dict] = []
        self.refusal = ""

    @property
    def is_open(self) -> bool:
        return int(getattr(self.session.char, "private_store_type", 0) or 0) == packets.STORE_MANUFACTURE

    def _refused(self, since: float) -> str:
        for at, msg_id in self.session.system_messages:
            if at >= since and (msg_id == NO_WORKSHOP_HERE or msg_id in REFUSED):
                return REFUSED.get(msg_id, NO_STORE_HERE)
        return ""

    def open(self, offers: list["Offer"], title: str) -> bool:
        """Sit down with ``offers``; their recipes must be in the character's own books, as the server showed them."""
        s = self.session
        known = frozenset().union(*s.recipe_books.values()) if s.recipe_books else frozenset()
        offers = [o for o in offers if o.recipe.id in known]
        if not offers:
            return False
        self.close()
        asked, self.refusal = time.time(), ""
        s.send(packets.build_recipe_shop_msg(title))
        s.idle(0.3)
        s.transact(packets.build_recipe_shop_list([(o.recipe.id, o.fee) for o in offers]))
        s.wait_until(lambda: self.is_open or bool(self._refused(asked)), 5.0)
        listed = [{"recipe_id": o.recipe.id, "item_id": o.recipe.product_id, "price": o.fee} for o in offers]
        if not self.is_open:
            self.refusal = self._refused(asked) or "the store did not open"
            log.warning("Craft store refused: %s", self.refusal)
            self._write("store_refused", title=title, items=listed, reason=self.refusal, at=list(s.position))
            return False
        self.opened_at, self.listed = time.time(), listed
        log.info("Craft store open: %r %s", title, listed)
        self._write("store_open", title=title, items=listed, at=list(s.position))
        return True

    def close(self) -> bool:
        s = self.session
        if not self.is_open:
            return True
        s.send(packets.build_recipe_shop_quit())
        closed = s.wait_until(lambda: not self.is_open, 4.0)
        self._write("store_close", minutes=round((time.time() - self.opened_at) / 60.0, 1), jobs=len(self.jobs(self.opened_at)))
        return closed

    def jobs(self, since: float = 0.0) -> list[dict]:
        """What it made for others since ``since``."""
        return [j for j in self.session.craft_jobs if j["time"] >= since and j["side"] == "for"]

    def sit(self, minutes: float, stop: Callable[[], bool] | None = None) -> list[dict]:
        """Sit in the open store for ``minutes`` or until ``stop()``, then close it; the jobs. Each is written as it is done."""
        since, seen = time.time(), 0
        while time.time() < since + minutes * 60.0 and self.is_open and not (stop and stop()):
            self.session.pump(0.5)
            jobs = self.jobs(since)
            for job in jobs[seen:]:
                log.info("Made for a customer: %s", job)
                self._write("craft_service", mp=round(self.session.char.cur_mp or 0), **{k: v for k, v in job.items() if k != "time"})
            seen = len(jobs)
        self.close()
        return self.jobs(since)

    def _write(self, kind: str, **fields) -> None:
        if self.log:
            self.log.write(kind, store="craft", **fields)

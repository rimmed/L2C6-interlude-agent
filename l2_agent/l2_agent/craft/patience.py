"""
What a crafter does not break its work off for. 2026-12-30: of 487 runs begun for sale 183 were made. 21 of 31 breaks were
deals agreed on in the chat a moment ago, whose buyer waits ten minutes; the rest the clan, a word of the model ("go to town",
in the town) and parties. The goods lay in the bag, and after a deal the next one broke the work off again.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable

#: a call waits at most so long (seconds) for the batch to be done; one near, who agreed to no place to meet, does not wait as long.
#: 60 seconds were two or three runs: 2026-12-31 104 of 135 batches broken off were deals, and four minutes went by before the next
WAITS_S, NEAR_WAITS_S = 300.0, 180.0
#: the actions of the mind that can wait: everything else (an invitation, an open trade window) is done at once
CAN_WAIT = frozenset(("deal", "to_market", "town", "resupply", "shop_browse", "shop_buy", "shop_sell_to", "shop_open", "deposit",
                      "dispose_loot", "clan", "clan_put", "clan_errand", "clan_call"))


class WorkPatience:
    """The calls that came in during one piece of work. ``tell``: called with the player of a deal that is put off, once."""

    def __init__(self, tell: Callable[[str], None] = lambda _player: None, clock: Callable[[], float] = time.time):
        self.tell = tell
        self.clock = clock
        self._told: set[str] = set()
        self._clan_since = 0.0

    def breaks(self, actions: Iterable, clan: str = "") -> bool:
        """Whether the work stops now for one of the waiting ``actions`` or for the step its ``clan`` waits for."""
        now = self.clock()
        self._clan_since = (self._clan_since or now) if clan else 0.0
        if clan and now - self._clan_since >= WAITS_S:
            return True
        return any([self._over(action, now) for action in actions])

    def _over(self, action, now: float) -> bool:
        if action.kind not in CAN_WAIT:
            return True
        deal = action.kind == "deal"
        if now - action.created >= (NEAR_WAITS_S if deal and not action.args.get("town") else WAITS_S):
            return True
        if deal and action.id not in self._told:
            self._told.add(action.id)
            self.tell(str(action.args["player"]))
        return False

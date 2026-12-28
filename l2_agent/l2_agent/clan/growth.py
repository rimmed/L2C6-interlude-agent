"""
How a clan grows: what its next level still lacks, which of it the members can bring, and what a member does about
the leader's call.

    level 1       the leader's SP and adena (20 000; 650 000). The clan has no warehouse yet: the leader keeps the
                  price out of its shops and trainers (:meth:`ClanGrowth.saved`), the members hand it adena in a trade
    level 2       SP and adena (2 500 000): the clan saves in its warehouse, the leader calls
    level 3       SP and a Blood Mark: it drops from the Blood Queens of the Dragon Valley (level 60) and can be
                  traded, so whoever of the clan gets one puts it into the clan's warehouse
    level 4, 5    SP and the reward of a quest of the leader (501, 503): not a thing the members can bring
    level 6 - 8   reputation and members

:class:`ClanGrowth` is the leader's side (it has no game in it): the one :class:`ClanNeed` it calls the clan for.
:class:`ClanDuty` is the member's: how much of its adena a call is worth to it, and whether it goes for the thing.
"""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass

from .leaning import ClanLeaning

BLOOD_MARK = 1419
#: a clan has a warehouse from this level on (office.WAREHOUSE_LEVEL)
WAREHOUSE_LEVEL = 1
ADENA, ITEM = "adena", "item"
#: the leader calls the clan for the same need at most this often
CALL_EVERY_S = 3 * 3600.0
#: a call heard is answered for this long (then the leader has to call again)
CALL_S = 6 * 3600.0
#: less than this is not worth a call: the leader pays it itself
CALL_FROM = 20000
#: the share of its spare adena a typical member gives to a call, and the least and the most of the need it covers
CALL_SHARE, CALL_LEAST, CALL_MOST = 0.25, 5000, 0.5
#: a called member gives at most this often
CALL_GIFT_EVERY_S = 1800.0
#: what a thing the clan needs is worth to a member that could hunt for it (adena, for the choice of a ground)
ITEM_WORTH = {BLOOD_MARK: 150000}
#: the monsters of the thing are this strong: who is far below does not go for it
ITEM_LEVEL = {BLOOD_MARK: 60}
GOES_FROM_BELOW = 6


@dataclass(frozen=True)
class ClanNeed:
    """One thing the clan's next level lacks and its members can bring."""

    kind: str
    #: adena lacking, or how many of the item
    amount: int
    #: the clan level it is for
    level: int
    item: int = 0

    def dump(self) -> dict:
        return asdict(self)

    @classmethod
    def load(cls, data: dict | None) -> ClanNeed | None:
        if not data or data.get("kind") not in (ADENA, ITEM):
            return None
        return cls(str(data["kind"]), int(data.get("amount") or 0), int(data.get("level") or 0),
                   int(data.get("item") or 0))


class ClanGrowth:
    """What the leader asks its clan for."""

    def need(self, level: int, missing: dict) -> ClanNeed | None:
        """
        The need to call the clan for, of what the next level misses (:meth:`office.ClanOffice.missing`): the adena
        first (a clan of level 0 has no warehouse to put it in: its members hand it to the leader), then a thing that
        can be handed over. A quest's reward, SP, reputation and members are no call.
        """
        if not missing or "level" in missing:
            return None
        if int(missing.get("adena") or 0) >= CALL_FROM:
            return ClanNeed(ADENA, int(missing["adena"]), level + 1)
        if missing.get("item") and not missing.get("quest") and level >= WAREHOUSE_LEVEL:
            return ClanNeed(ITEM, 1, level + 1, int(missing["item"]))
        return None

    def saved(self, level: int, missing: dict, adena: int, sp: int) -> tuple[int, int]:
        """
        The adena and the SP of the next level's price (``adena``, ``sp``) the leader does not spend on itself.

        Without a warehouse the price lies in the leader's own purse, so the shops get only what is above it: on
        2026-12-27 eleven clans stayed at level 0 for eight hours, one leader had 642 000 of the 650 000 and went
        for gear. From level 1 on the clan's adena lies in its warehouse and the leader's purse is its own. The SP
        are the leader's alone at every level: the 20 000 of the first one always, a later level's when nothing but
        SP stands between the clan and it (a level 3 leader is not kept from its skills for 350 000 SP it has not).
        """
        if "level" in missing:
            return 0, 0
        only_sp = not set(missing) - {"sp"}
        return (adena if level < WAREHOUSE_LEVEL else 0), (sp if level < WAREHOUSE_LEVEL or only_sp else 0)

    def step(self, level: int, missing: dict) -> str:
        """What stands between the clan and its next level, in one word, for a planner and the report."""
        if "level" in missing:
            return "top"
        if not missing:
            return "level_up"
        for what in ("adena", "quest", "item", "sp", "reputation", "members"):
            if missing.get(what):
                return what
        return "level_up"


class ClanDuty:
    """What one member does about its leader's call."""

    def __init__(self, leaning: ClanLeaning, rng: random.Random | None = None):
        self.leaning = leaning
        self.rng = rng or random.Random()

    def answers(self) -> bool:
        """Whether the member says in the clan's chat that it helps (a loyal, sociable one does)."""
        return self.rng.random() < 0.15 + 0.5 * self.leaning.loyalty + 0.2 * self.leaning.affinity

    def gift(self, need: ClanNeed, adena: int, reserve: int) -> int:
        """Adena the member gives to a call for adena (0: nothing): more than its usual gift, never its reserve."""
        if need.kind != ADENA:
            return 0
        spare = adena - reserve
        if spare < CALL_LEAST:
            return 0
        share = CALL_SHARE * (0.4 + 1.2 * self.leaning.loyalty) * (0.6 + 0.8 * self.leaning.affinity)
        amount = min(int(spare * share), int(need.amount * CALL_MOST) or need.amount, need.amount)
        amount -= amount % 1000
        return amount if amount >= CALL_LEAST else 0

    def goes_for(self, need: ClanNeed, level: int) -> int:
        """What the thing called for is worth to the member when it chooses where to hunt (0: it does not go)."""
        if need.kind != ITEM or need.item not in ITEM_WORTH:
            return 0
        if level < ITEM_LEVEL.get(need.item, 1) - GOES_FROM_BELOW:
            return 0
        return int(ITEM_WORTH[need.item] * (0.3 + 0.7 * self.leaning.loyalty))

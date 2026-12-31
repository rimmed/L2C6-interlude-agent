"""
The shadow weapons for the coupons of the class change (custom/ShadowWeapons): the first change gives fifteen for grade
D, the second some for grade C, and a guild master exchanges one for a weapon. It is as strong as the real one, lasts
ninety minutes in the hand and can be neither sold nor given away. 2026-12-30: 272 of 300 agents carried their fifteen
coupons about untouched and fought with weapons of no grade, a third as strong.
"""

from __future__ import annotations

import logging
import math
import time

from l2_client import packets

from .arms_choice import ArmsChoice
from .equipment import SHADOW_COUPONS
from .gear import GRADE_LEVEL, grade_of, is_shadow

log = logging.getLogger(__name__)

#: what a coupon buys (multisell 306893001 of grade D, 306893002 of grade C, 306893003 both)
WEAPONS = {"D": tuple(range(8821, 8830)), "C": (*range(8926, 8935), 8937)}
#: the guild masters who exchange them
MASTERS = frozenset((
    30037, 30066, 30070, 30109, 30115, 30120, 30174, 30175, 30176, 30187, 30191, 30195, 30288, 30289, 30290, 30297, 30373,
    30462, 30474, 30498, 30499, 30500, 30503, 30504, 30505, 30508, 30511, 30512, 30513, 30595, 30676, 30677, 30681, 30685,
    30687, 30689, 30694, 30699, 30704, 30845, 30847, 30849, 30854, 30857, 30862, 30865, 30894, 30897, 30900, 30905, 30910,
    30913, 31269, 31272, 31276, 31285, 31288, 31314, 31317, 31321, 31324, 31326, 31328, 31331, 31334, 31336, 31958, 31961,
    31965, 31968, 31974, 31977, 31996, 32092, 32093, 32094, 32095, 32096, 32097, 32098))
#: the link on a master's first page, then the one that opens the list
LINK = r"ShadowWeapons|multisell"
#: minutes a new one lasts
LASTS_MIN = 90
#: with less left than ``LOW_MIN`` it takes new ones when it is in a town anyway, up to ``ENOUGH_MIN`` in all (the first
#: time two at once: they last only while worn); with less than ``GONE_MIN`` it goes to a town for them
LOW_MIN, ENOUGH_MIN, GONE_MIN = 60, 150, 10
#: a master so near is no detour
NEAR = 4000.0
#: a master looked for in the whole world is remembered so long, one who gave nothing is left alone so long
MASTER_S, REFUSED_S = 300.0, 3600.0
#: so often it looks whether the weapon is gone from the hand, and tries to take the other
LOOK_S, TRY_S = 0.5, 1.5
#: the hands on the paperdoll as the inventory names them
HANDS = (0x0080, 0x4000)


class ShadowArms:
    """Gets and uses the shadow weapons of one character."""

    def __init__(self, session, equipment, trader, traveller, clock=time.time):
        self.session = session
        self.equipment = equipment
        self.trader = trader
        self.traveller = traveller
        self.clock = clock
        self.choice = ArmsChoice(session, equipment)
        self._refused: dict[int, float] = {}
        self._found: tuple[float, int | None] = (-1e9, None)
        #: the weapon last seen in the hand: its object id, whether it was a shadow item
        self._hand: tuple[int, bool] | None = None
        self._looked_at = self._tried_at = -1e9
        self._new_hand = False
        equipment.arms = self

    # -- which one ---------------------------------------------------------------------------------------------------

    def minutes_left(self) -> int:
        """What is left of the shadow weapons it can use, worn or in the bag."""
        k = self.session.knowledge
        return sum(int(i["mana"]) for i in self.session.char.items
                   if is_shadow(i) and (row := k.item(i["item_id"])) is not None and self.choice.usable(row))

    def _coupons(self) -> list[str]:
        """The grades it has a coupon for and may wear."""
        level = int(self.session.char.level)
        return [g for g, item in SHADOW_COUPONS.items() if level >= GRADE_LEVEL[g] and self.session.item_count(item)]

    def pick(self) -> int | None:
        """The weapon it takes for its coupons; ``None``: none is for its class, or its own is as good."""
        return self.choice.best([w for g in self._coupons() for w in WEAPONS[g]])

    # -- when ----------------------------------------------------------------------------------------------------------

    def due(self, left: int = LOW_MIN) -> bool:
        """Whether it wants new ones: less than ``left`` minutes remain of what it has, and there is one for it."""
        return bool(self._coupons()) and self.minutes_left() < left and self.pick() is not None

    def _masters(self) -> list[int]:
        now = self.clock()
        return sorted(n for n in MASTERS if now - self._refused.get(n, -1e9) >= REFUSED_S)

    def near(self) -> int | None:
        """A guild master close by."""
        s = self.session
        npc = self.traveller.nearest(self._masters())
        spawn = s.knowledge.nearest_spawn(npc, *s.position[:2], self.traveller.here) if npc is not None else None
        return npc if spawn is not None and spawn.distance(*s.position[:2]) <= NEAR else None

    def master(self) -> int | None:
        """The guild master it takes the least effort to reach, wherever it stands."""
        near, now = self.near(), self.clock()
        if near is not None:
            return near
        if now - self._found[0] >= MASTER_S:
            self._found = now, self.traveller.nearest_anywhere(self._masters())
        return self._found[1]

    # -- the exchange ----------------------------------------------------------------------------------------------------

    def drop_by(self) -> bool:
        """In a town for something else: the master there, if it wants new ones."""
        s = self.session
        if not self.traveller.town.contains(*s.position[:2]) or not self.due() or self.near() is None:
            return False
        return self.take()

    def take(self) -> bool:
        """To a guild master, wherever it stands, and exchange coupons for weapons; whether it got one."""
        weapon, npc = self.pick(), self.master()
        if weapon is None or npc is None:
            return False
        s, row = self.session, self.session.knowledge.item(weapon)
        if not self.choice.arrows(weapon):
            return False
        if not self.traveller.go_to_npc(npc):
            self._found = -1e9, None
            return False
        count = min(math.ceil((ENOUGH_MIN - self.minutes_left()) / LASTS_MIN), s.item_count(SHADOW_COUPONS[grade_of(row)]))
        got = 0
        while got < count and self.trader.exchange(npc, weapon, LINK):
            got += 1
        if not got:
            self._refused[npc] = self.clock()
            self._found = -1e9, None
            return False
        log.info("%d of %s for coupons", got, s.knowledge.item_name(weapon))
        self.equipment.wear_best()
        self.equipment.auto_shots()
        return True

    # -- in the hand -----------------------------------------------------------------------------------------------------

    def _in_hand(self) -> dict | None:
        return next((i for i in self.session.char.items if i.get("equipped") and i.get("body_part") in HANDS), None)

    def spare(self) -> bool:
        """For a stay in a store: its own weapon in the hand meanwhile, the minutes run only while worn."""
        hand, reserve = self._in_hand(), self.equipment.own.reserve()
        return hand is not None and is_shadow(hand) and reserve is not None and self.equipment.wear(reserve, "weapon")

    def tick(self, now: float) -> None:
        """
        Used up it is gone from the hand, in the middle of a fight as well: the next one at once, or the character's own.
        One packet and no waiting: it runs among the session's tickers.
        """
        if now - self._looked_at < LOOK_S:
            return
        self._looked_at = now
        hand = self._in_hand()
        if hand is not None:
            self._hand = int(hand["object_id"]), is_shadow(hand)
            if self._new_hand:
                self._new_hand = False
                self.equipment.auto_shots()
            return
        s = self.session
        if self._hand is None or not self._hand[1] or now - self._tried_at < TRY_S or s.world.dead:
            return
        if any(i.get("object_id") == self._hand[0] for i in s.char.items):
            return  # taken off, not used up
        item = self.equipment.gear.best_in_bag().get("weapon")
        if item is not None:
            self._tried_at, self._new_hand = now, True
            log.info("The shadow weapon is used up: %s", s.knowledge.item_name(item["item_id"]))
            s.send(packets.build_use_item(item["object_id"]))

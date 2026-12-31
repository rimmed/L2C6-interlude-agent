"""
The weapons the Adventurers' Guild lends to beginners: Miss Queen (custom/MissQueen) gives a character of level 6 to 25
one coupon for a weapon of no grade before its first class change and one for a weapon of grade D after it, and has both
kinds of weapon. They last for good and can be neither sold nor given away. 2026-12-30: none of 300 agents had been to her.
"""

from __future__ import annotations

import logging
import re
import time

from .arms_choice import ArmsChoice
from .dialog import html_text
from .equipment import GUILD_ARMS
from .gear import GRADE_LEVEL
from .inventory import Belongings
from .profession import PROFESSIONS

log = logging.getLogger(__name__)

QUEEN = 31760
#: the coupon for who has no class yet, and the one for the first class
TRAINEE, TRAVELLER = 7832, 7833
#: who has no class yet
BASE_CLASSES = frozenset(p.base for p in PROFESSIONS.values())
#: the levels at which she gives them
FROM_LEVEL, TO_LEVEL = 6, 25
#: coupon -> the link that asks for it, the link to its weapons (the page has the list for giving one back as well), and
#: the grade of these
LINKS = {TRAINEE: (r"newbie_coupon$", r"_multisell 317606001$", ""),
         TRAVELLER: (r"traveller_coupon$", r"_multisell 317606003$", "D")}
#: her answer to who has had the coupon
HAD = r"already received"
#: she is no detour so near; for a trip to her the weapon has to hit so many times as hard as the own one
NEAR, TRIP_GAIN = 4000.0, 1.2
#: how much the character wants the trip in the last level before she gives none any more, and less for each level before
#: it; without a class, when she is not in the area it lives in
LAST_CALL, PER_LEVEL, ABROAD = 0.85, 0.04, 0.6
#: after a visit for nothing she is left alone so long
REFUSED_S = 3600.0


class GuildArms:
    """Gets the weapons of the Adventurers' Guild for one character. ``had``: the coupons it has had, kept by the caller."""

    def __init__(self, session, equipment, trader, traveller, talker, had: list[int], clock=time.time):
        self.session = session
        self.equipment = equipment
        self.trader = trader
        self.traveller = traveller
        self.talker = talker
        self.had = had
        self.clock = clock
        self.choice = ArmsChoice(session, equipment)
        self.things = Belongings(session)
        self._refused_at = -1e9
        equipment.guild_arms = self

    # -- which one ---------------------------------------------------------------------------------------------------

    def _entitled(self) -> int | None:
        """The coupon she would give it now."""
        char = self.session.char
        if not FROM_LEVEL <= int(char.level) <= TO_LEVEL or char.pk_kills > 0:
            return None
        coupon = TRAINEE if char.class_id in BASE_CLASSES else TRAVELLER if char.class_id in PROFESSIONS else None
        return coupon if coupon not in self.had else None

    def _coupons(self) -> list[int]:
        """The coupons it has or may ask for, and whose weapons its level allows."""
        entitled = self._entitled()
        return [c for c, (_, _, grade) in LINKS.items() if (c == entitled or self.session.item_count(c))
                and int(self.session.char.level) >= GRADE_LEVEL[grade]]

    def pick(self, gain: float = 1.0) -> int | None:
        """The weapon it takes of her; ``None``: she has none for it, or none better than its own."""
        coupons = self._coupons()
        return self.choice.best([w for c in coupons for w in GUILD_ARMS[c]], gain) if coupons else None

    # -- when ----------------------------------------------------------------------------------------------------------

    def near(self) -> bool:
        s = self.session
        spawn = s.knowledge.nearest_spawn(QUEEN, *s.position[:2])
        return spawn is not None and spawn.distance(*s.position[:2]) <= NEAR

    def due(self, gain: float = 1.0) -> bool:
        return self.clock() - self._refused_at >= REFUSED_S and self.pick(gain) is not None

    def trip(self) -> float:
        """How much a trip to her is worth, 0: none; the more, the fewer levels are left until she gives nothing."""
        if not self.due(TRIP_GAIN) or self.traveller.nearest_anywhere([QUEEN]) is None:
            return 0.0
        worth = LAST_CALL - PER_LEVEL * max(TO_LEVEL - int(self.session.char.level), 0)
        abroad = self.session.char.class_id in BASE_CLASSES and self.traveller.nearest([QUEEN]) is None
        return max(worth * (ABROAD if abroad else 1.0), 0.0)

    # -- the visit -----------------------------------------------------------------------------------------------------

    def drop_by(self) -> bool:
        """In a village for something else: parts with what it has outgrown, and goes to her if she is there."""
        if not self.traveller.town.contains(*self.session.position[:2]):
            return False
        self.clear()
        return self.near() and self.due() and self.take()

    def take(self) -> bool:
        """To her, wherever she stands: the coupon, and the weapon for it; whether it got one."""
        weapon = self.pick()
        if weapon is None:
            return False
        coupon = next(c for c, weapons in GUILD_ARMS.items() if weapon in weapons)
        if not self.choice.arrows(weapon) or not self.traveller.go_to_npc(QUEEN) \
                or not (self.session.item_count(coupon) or self._ask(coupon)) \
                or not self.trader.exchange(QUEEN, weapon, LINKS[coupon][1]):
            self._refused_at = self.clock()
            return False
        log.info("%s of the Adventurers' Guild", self.session.knowledge.item_name(weapon))
        self.equipment.wear_best()
        self.equipment.auto_shots()
        self.clear()
        return True

    def _ask(self, coupon: int) -> bool:
        """Ask her for the coupon; one that it had before is not asked for again."""
        s = self.session
        dialog = self.traveller.visit(QUEEN)
        link = self.talker.choose(dialog, LINKS[coupon][0]) if dialog is not None else None
        if link is None:
            return False
        answer = self.talker.follow(link)
        got = s.wait_until(lambda: s.item_count(coupon) > 0, 3.0)
        if got or answer is not None and re.search(HAD, html_text(answer.html), re.I):
            self.had.append(coupon)
        else:
            log.info("Miss Queen gives no coupon %d", coupon)
        return got

    def clear(self) -> None:
        """Nobody buys her weapons: one it has a better one for goes into the trash bin."""
        keep = self.equipment.wanted | self.equipment._own_weapons()
        lent = {w for weapons in GUILD_ARMS.values() for w in weapons}
        for i in [i for i in self.session.char.items if i["item_id"] in lent and not i.get("equipped") and i["item_id"] not in keep]:
            self.things.destroy(i["object_id"])

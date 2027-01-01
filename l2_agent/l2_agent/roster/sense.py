"""
How a player notices what it lacks, in the real game: :class:`NeedWatch` looks at its character every few seconds and asks
each :class:`NeedSense` what part of the time since the last look was lost. It changes nothing in the game.
The shares are estimates but for the shots (2026-12-26: four characters killed 7-46 % slower without them).
"""

from __future__ import annotations

import logging
import time

from .. import buffsets
from ..steps import HUNTS
from ..gear import GRADE_LEVEL, GRADES, grade_of, is_shadow
from ..market.stock import CRAFTER_FROM
from ..roles import heals, role_of
from . import need as n
from .book import NeedBook
from .remedy import REMEDIES

log = logging.getLogger(__name__)

#: seconds between two looks; a longer gap was no play; the book is written so often
LOOK_S, GAP_S, SAVE_S = 10.0, 120.0, 300.0
#: what takes a look at the whole bag is asked again only after this long
SLOW_S = 120.0


class NeedSense:
    """Notices one need. ``kind``: which."""

    kind = ""

    def lost(self, c, hours: float) -> float:
        """How many of the ``hours`` since the last look the character ``c`` lost to it."""
        raise NotImplementedError


class SlowSense(NeedSense):
    """One whose answer holds for a while: a share of the time."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self._at, self._share = -SLOW_S, 0.0

    def share(self, c) -> float:
        raise NotImplementedError

    def lost(self, c, hours: float) -> float:
        now = self.clock()
        if now - self._at >= SLOW_S:
            self._at, self._share = now, self.share(c)
        return self._share * hours


def hunting(c) -> bool:
    return c._step[:1] and c._step[0] in HUNTS and not c.in_town and not c.session.world.dead


def alone(c) -> bool:
    """In no party but one of its own windows."""
    party, own = c.session.party, c.session.own_windows
    return party is None or all((m.get("name") or "").lower() in own for m in party.members.values())


class GearSense(SlowSense):
    """Its weapon or most of its armor is of a grade under the one its level may wear."""

    kind = n.GEAR
    #: the loss of a weapon a grade behind (a shadow weapon bridges it for a while), and of the armor
    WEAPON, BRIDGED, ARMOR = 0.3, 0.1, 0.1

    def share(self, c) -> float:
        level = int(c.session.char.level)
        own = max(i for i, g in enumerate(GRADES) if GRADE_LEVEL[g] <= level)
        if not own:
            return 0.0
        weapon, armor, shadow = 0, 0, False
        for item in c.session.char.items:
            row = c.session.knowledge.item(item["item_id"]) if item.get("equipped") else None
            if row is None:
                continue
            grade = GRADES.index(grade_of(row))
            if row.get("type") == "Weapon":
                shadow = is_shadow(item)
                weapon = max(weapon, 0 if shadow else grade)
            elif row.get("bodypart") in ("chest", "onepiece"):
                armor = max(armor, grade)
        return ((self.BRIDGED if shadow else self.WEAPON) if weapon < own else 0.0) + (self.ARMOR if armor < own else 0.0)

    def lost(self, c, hours: float) -> float:
        return super().lost(c, hours) if hunting(c) else 0.0


class ShotsSense(NeedSense):
    """It hunts without shots."""

    kind = n.SHOTS
    SHARE = 0.25

    def lost(self, c, hours: float) -> float:
        return self.SHARE * hours if hunting(c) and c.hunt_check.unshot else 0.0


class MaterialsSense(SlowSense):
    """
    What it has in mind to make, or to have made, waits for the goods. A crafter always plans the next piece, so that alone is
    no loss: its work stands still when for ``STILL_H`` of play it got none of what the piece lacks.
    """

    kind = n.MATERIALS
    OWN_WORK, ORDER, STILL_H = 0.15, 0.05, 1.0

    def __init__(self, clock=time.time):
        super().__init__(clock)
        #: what it lacked at the last look, and the hours it got none of it
        self._lacks: dict[int, int] = {}
        self._still = 0.0

    def lost(self, c, hours: float) -> float:
        self._still += hours
        return super().lost(c, hours)

    def share(self, c) -> float:
        m = c.market
        if m is None:
            return 0.0
        if m.craft is not None and m.craft.book.skill() >= CRAFTER_FROM:
            lacks = {i: count for i, (count, _) in m.craft.gear_goods().items()}
            # another piece with other goods is a change of mind, not goods that came in
            if not lacks or lacks != self._lacks and all(count <= self._lacks.get(i, 0) for i, count in lacks.items()):
                self._still = 0.0
            self._lacks = lacks
            return self.OWN_WORK if self._still >= self.STILL_H else 0.0
        plan = m.orders.plan() if m.orders is not None else None
        return self.ORDER if plan is not None and plan.there < 1.0 else 0.0


class HealingSense(NeedSense):
    """Alone it lies dead, or sits among the monsters until its wounds are closed."""

    kind = n.HEALING
    #: hours a death costs beside the lying: the way back and the lost experience
    DEATH_H, WOUNDED = 0.15, 0.8

    def __init__(self):
        self._dead = False

    def lost(self, c, hours: float) -> float:
        world, char = c.session.world, c.session.char
        died, self._dead = world.dead and not self._dead, bool(world.dead)
        if not alone(c):
            return 0.0
        if world.dead:
            return hours + (self.DEATH_H if died else 0.0)
        wounded = bool(char.max_hp) and char.cur_hp < self.WOUNDED * char.max_hp
        return hours if world.sitting and wounded and hunting(c) else 0.0


class BuffsSense(NeedSense):
    """It hunts without any of the buffs, dances and songs others could give it."""

    kind = n.BUFFS
    SHARE, FROM = 0.12, 10
    GIVEN = frozenset(buffsets.BUFFS_FIGHTER + buffsets.BUFFS_MYSTIC) | buffsets.DANCES | buffsets.SONGS
    #: what the helpers of the towns give the young
    NEWBIE = frozenset(range(4322, 4339))

    def lost(self, c, hours: float) -> float:
        if not hunting(c) or c.session.char.level < self.FROM:
            return 0.0
        on = {int(b.get("skill_id", 0)) for b in getattr(c.session.char, "buffs", []) or []}
        return 0.0 if len(on & (self.GIVEN | self.NEWBIE)) >= 2 else self.SHARE * hours


class ManaSense(NeedSense):
    """It sits for MP over its craft."""

    kind = n.MANA

    def __init__(self):
        self._waited: float | None = None

    def lost(self, c, hours: float) -> float:
        waited, before = c.state.mana_waited, self._waited
        self._waited = waited
        return max(waited - before, 0.0) / 3600.0 if before is not None else 0.0


class RecipesSense(SlowSense):
    """Its book is full, and what found no place in it would have earned something."""

    kind = n.RECIPES
    #: a day has so many hours of play; another crafter's work takes time as well, so only a part of it is lost
    DAY_H, LOST, MOST = 5.0, 0.3, 0.4

    def share(self, c) -> float:
        if c.market is None or c.market.craft is None or not c.state.recipes_passed:
            return 0.0
        return min(self.LOST * c.state.recipes_passed / self.DAY_H / max(c.income.an_hour(), 1.0), self.MOST)


class RoleSense(NeedSense):
    """The people it plays with go without a healer."""

    kind = n.ROLE
    SHARE, PARTY = 0.15, 3

    def lost(self, c, hours: float) -> float:
        if alone(c) or not hunting(c) or role_of(c.session.char.class_id) == "healer":
            return 0.0
        mates = list(c.session.party.members.values())
        if len(mates) < self.PARTY - 1 or any(heals(m) for m in mates):
            return 0.0
        return self.SHARE * hours * (0.4 + 1.2 * float(c.persona.teamplay))


class NoveltySense(NeedSense):
    """The character bores the player, or dies too often."""

    kind = n.NOVELTY
    SHARE, FROM = 0.12, 0.7

    def lost(self, c, hours: float) -> float:
        return self.SHARE * hours * (0.4 + 1.2 * float(c.persona.openness)) if max(c.mood.boredom, c.mood.tilt) > self.FROM else 0.0


SENSES = (GearSense, ShotsSense, MaterialsSense, HealingSense, BuffsSense, ManaSense, RecipesSense, RoleSense, NoveltySense)


class NeedWatch:
    """The senses of a player on its character in the game."""

    def __init__(self, book: NeedBook, character, clock=time.time):
        self.book = book
        self.character = character
        #: kept: a character that stays in the world as an offline store has no session any more when this closes
        self._session = character.session
        self.clock = clock
        self.senses = [sense() for sense in SENSES]
        self._failed: set[str] = set()
        self._looked = self._saved = clock()
        self._session.tickers.append(self.tick)

    def tick(self, _now: float = 0.0) -> None:
        now = self.clock()
        if now - self._looked < LOOK_S or not self.character.session.world.ready:
            return
        passed, self._looked = now - self._looked, now
        if passed > GAP_S:
            return
        hours = passed / 3600.0
        self.book.played(hours, {s.kind: self._lost(s, hours) for s in self.senses})
        if now - self._saved >= SAVE_S:
            self._saved = now
            self.book.save()

    def _lost(self, sense: NeedSense, hours: float) -> float:
        try:
            return sense.lost(self.character, hours)
        except (ConnectionError, OSError):
            raise
        except Exception:  # noqa: BLE001 - what it lacks is not worth a crash of the game
            if sense.kind not in self._failed:
                self._failed.add(sense.kind)
                log.exception("Cannot tell whether it lacks %s", sense.kind)
            return 0.0

    def lift(self, step: str) -> float:
        """What the remedies under way add to the wish for ``step``."""
        return sum(REMEDIES[r].lifts.get(step, 0.0) for r in set(self.book.remedies().values()) if r in REMEDIES)

    def does(self, remedy: str) -> bool:
        return remedy in self.book.remedies().values()

    def close(self) -> None:
        """The character leaves the game."""
        if self.tick in self._session.tickers:
            self._session.tickers.remove(self.tick)
        self.book.save()

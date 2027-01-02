"""
Riding: a long way is made on the back of a strider. The server takes weapon and shield off for it and never gives them back, puts
the mount into its bugle when its rider gets off, and lets nobody on who is in a fight. So it is worth it on a long way only, and who
gets off takes the weapon up again.
"""

from __future__ import annotations

import logging
import time

from l2_client import packets

from .feeding import Feeding
from .growth import PetGrowth

log = logging.getLogger(__name__)

#: no mount for a way shorter than this; a way is so much longer than the straight line
FROM, DETOUR = 4000.0, 1.25
#: seconds: to call the mount and to get on, to send another pet back first
CALL_S, ON_S, SWAP_S = 6.5, 1.5, 3.0
#: a player who cares nothing for riding wants to win so many seconds by it, one who loves it loses as many gladly
WINS_S = 12.0
#: a mount so many levels above its rider, and a hungry one, are half as fast
TOO_STRONG = 10
#: the server counts one as fighting so long after the last blow; a mount that could not be had is not asked for again so soon
FIGHTS_S, LATER_S = 16.0, 60.0
#: how often one under way looks whether it could ride now
LOOK_S = 5.0
NEAR_S, WORN_S = 4.0, 2.0
#: what a player runs without anything known of it
RUN = 120.0


class Rider:
    """One character on its mounts. ``joy``: how much its player likes to ride, 0-1."""

    def __init__(self, growth: PetGrowth, feeding: Feeding, joy: float = 0.5):
        self.growth = growth
        self.feeding = feeding
        self.control = growth.control
        self.session = growth.control.session
        self.joy = joy
        #: what it wore when it got on, by object id
        self._wore: list[int] = []
        self._later = self._looked_at = 0.0
        #: a way is being ridden: nobody else has it get off
        self.under_way = False

    # -- whether ----------------------------------------------------------------------------------------------------

    def mount(self, now: float) -> tuple[dict, object] | None:
        """The fastest of its own it has food for."""
        fit = [(self._speed(c, k), c["object_id"], c, k) for c, k in self.growth.own(now)
               if k.rides and (self.feeding.owners(k) or self.control.kind == k)]
        return max(fit, key=lambda f: f[:2])[2:] if fit else None

    def _speed(self, collar: dict, kind) -> float:
        level = self.growth.level(collar, kind)
        at = self.control.book.level(kind, level)
        return at.ride / (2.0 if level - self.session.char.level >= TOO_STRONG else 1.0) if at else 0.0

    def worth(self, way: float, now: float) -> bool:
        """Whether a way of this length, as the crow flies, is one to ride."""
        found = self.mount(now) if way >= FROM else None
        if found is None:
            return False
        char, pet = self.session.char, self.control.pet
        foot = float(getattr(char, "run_spd", 0) or RUN) * float(getattr(char, "move_multiplier", 1.0) or 1.0)
        ride = self._speed(*found)
        if ride <= 0.0:
            return False
        out = pet is not None and self.control.kind == found[1]
        costs = ON_S + (0.0 if out else CALL_S + SWAP_S * (pet is not None))
        return way * DETOUR * (1.0 / foot - 1.0 / ride) - costs >= WINS_S * (1.0 - 2.0 * self.joy)

    def may(self, now: float) -> bool:
        """Whether the server would let it on: nobody fights, and it goes alone."""
        s = self.session
        return now >= self._later and not s.world.dead and not s.world.sitting and now >= s.world.cast_until \
            and now - s.world.last_hit_at >= FIGHTS_S and not (s.party is not None and s.party.members) \
            and not any(e.get("attacking_me_until", 0.0) > now - FIGHTS_S for e in s.char.radar.entries.values()) \
            and not (self.control.pet or {}).get("dead") and not (s.char.pet and self.control.pet is None)

    def due(self, way: float) -> bool:
        """Under way on foot: whether it could get on now."""
        now = time.time()
        if self.control.riding or now - self._looked_at < LOOK_S:
            return False
        self._looked_at = now
        return self.may(now) and self.worth(way, now)

    # -- on and off -------------------------------------------------------------------------------------------------

    def up(self, way: float) -> bool:
        """Get on for a way of this length if that is worth it."""
        control, now = self.control, time.time()
        if control.riding:
            return True
        if not self.may(now) or not self.worth(way, now):
            return False
        collar, kind = self.mount(now)
        if self._here(collar, kind) and self._on():
            log.info("Rides %s, level %s", kind.name, self.growth.level(collar, kind))
            return True
        self._later = time.time() + LATER_S
        return False

    def _here(self, collar: dict, kind) -> bool:
        control = self.control
        if control.pet is not None and control.kind != kind and not control.send_back():
            return False
        return control.pet is not None or control.call(collar["object_id"])

    def _on(self) -> bool:
        s, control = self.session, self.control
        control.follow(True)
        s.wait_until(lambda: control.pet is None or s.distance(control.pet["x"], control.pet["y"]) < 150.0, NEAR_S)
        self._wore = [i["object_id"] for i in s.char.items if i.get("equipped")]
        return control.mount()

    def down(self) -> bool:
        """Get off, and take the weapon up again."""
        if not self.control.dismount():
            return False
        return self._rearm()

    def _rearm(self) -> bool:
        s = self.session
        if not self._wore or s.world.dead:
            return not self._wore
        s.pump(0.0)
        for _ in range(len(self._wore)):
            off = [i for i in s.char.items if i["object_id"] in self._wore and not i.get("equipped")]
            if not off:
                break
            # the arrows come with the bow, and a shield does not go beside what it was not worn with
            item = min(off, key=lambda i: (s.knowledge.item(i["item_id"]) or {}).get("type") != "Weapon")
            s.send(packets.build_use_item(item["object_id"]))
            if not s.wait_until(lambda oid=item["object_id"]: any(i["object_id"] == oid and i.get("equipped") for i in s.char.items), WORN_S):
                log.warning("Could not take %s up again", s.knowledge.item_name(item["item_id"]))
                self._wore.remove(item["object_id"])
        self._wore = []
        return True

    def tick(self) -> bool:
        """Off the way: still up there after a death or a break, or thrown off by a mount without food. ``True``: it was."""
        if self.under_way or not (self.control.riding or self._wore) or self.session.world.dead:
            return False
        self.down()
        return True


def rider_of(session) -> Rider | None:
    """``None``: it keeps no pets."""
    keeper = getattr(session, "pet_keeper", None)
    return getattr(keeper, "rider", None)


__all__ = ["Rider", "rider_of"]

"""
A party meets where the gatekeeper lets its people out and passes the monsters on the way together (:class:`Rally`).

Everybody went to the party's place by itself. 2026-12-27, three hours, 156 characters: of 36 such trips to the Fortress of
Resistance 11 ended with a death a minute or two after the teleport, by the same camp; two members died there eight
seconds and 500 units from each other. The place itself was fit for the party, the way was not fit for one alone.

Later that day two of the thirteen who died there came by themselves after all: one stepped out of the gate two seconds
after the others had set out and stood there for the rest of the wait, one had joined a party that was there already.
"""

from __future__ import annotations

import logging
import time

from ..density import HIGH, PACK, most_fierce
from ..knowledge import Point

log = logging.getLogger(__name__)

#: how long the others are waited for (one of them may still walk to a gatekeeper), and how near they have to be
RALLY_S, NEAR = 300.0, 1500.0
#: a member this near to the place's middle is there already and does not come to the exit
THERE = 5000.0
#: the server tells where the members are every 12 s: nobody is taken to be at the place before that
POSITIONS_S = 15.0
#: how close to the gatekeeper's exit one stands
AT_EXIT = 500.0
#: the ends of the wait, for the note of the command
GOES, WITH, NOBODY = "goes", "goes along with", "nobody to pass the monsters with"


class Rally:
    """One member's part of it. ``where(object_id)``: where a member is, ``None`` when that is not known."""

    def __init__(self, session, traveller, where):
        self.session, self.traveller, self.where = session, traveller, where

    def needed(self, place: dict) -> bool:
        """
        More aggressive monsters on the way to ``place`` than one alone can take, and the way is still ahead. From level
        HIGH on one is too many: most of those who died alone there on 2026-12-28 were on their way to their party.
        """
        s, level = self.session, self.session.char.level
        most = most_fierce(1, level) - (level >= HIGH)
        if s.party is None or not s.party.members or not place.get("exit") \
                or place.get("way", 0) <= most and place.get("way_pack", 0) <= PACK:
            return False
        x, y, _ = place["exit"]
        return s.distance(place["x"], place["y"]) + AT_EXIT >= Point(x, y, 0).distance(place["x"], place["y"])

    def meet(self, place: dict, leader: str = "", alone: bool = True) -> str:
        """
        To the exit and wait there: :data:`GOES` (on to the place), :data:`WITH` (behind ``leader``, who is here) or
        :data:`NOBODY`. ``alone``: with everybody else at the place already it goes by itself, not past packs though.
        ``""``: did not get there. Those who were here and set out are followed at once.
        """
        s, exit_ = self.session, Point(*place["exit"])
        if not self.traveller.reach(exit_, arrive=AT_EXIT):
            return ""
        began, seen = time.time(), set()
        while s.party is not None and s.party.members and not s.world.dead:
            if self.traveller.fighter.attackers():
                self.traveller.fighter.defend()
                continue
            spots = {oid: self.where(oid) for oid in list(s.party.members)}
            near = [oid for oid, p in spots.items() if p and s.distance(p[0], p[1]) <= NEAR]
            waited = time.time() - began
            left = [oid for oid in seen if spots.get(oid) and oid not in near]
            ahead = [oid for oid in left if Point(place["x"], place["y"], 0).distance(*spots[oid][:2])
                     < Point(place["x"], place["y"], 0).distance(exit_.x, exit_.y)]
            if left and len(left) == len(seen) and leader and leader.lower() in self._names(ahead):
                log.info("The others have just set out to %s", place["place"])
                return WITH
            seen.update(near)
            there = [oid for oid, p in spots.items() if p and Point(place["x"], place["y"], 0).distance(p[0], p[1]) <= THERE]
            coming = len(spots) - len(near) - (len(there) if waited > POSITIONS_S else 0)
            if coming <= 0 or waited > RALLY_S:
                log.info("At the exit to %s: %d of %d here after %.0f s", place["place"], len(near), len(spots), waited)
                if not near:
                    return GOES if alone and place.get("way_pack", 0) <= PACK else NOBODY
                return WITH if leader and leader.lower() in self._names(near) else GOES
            s.idle(1.0)
        return "" if s.world.dead else GOES

    def _names(self, members) -> set[str]:
        return {(self.session.party.members.get(oid, {}).get("name") or "").lower() for oid in members}

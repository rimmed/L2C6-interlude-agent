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

from l2_client import packets

from ..density import PACK, most_fierce, past_too_many
from ..knowledge import Point
from ..roles import heals, hunts_alone

log = logging.getLogger(__name__)

#: how long the others are waited for (one of them may still walk to a gatekeeper), and how near they have to be
RALLY_S, NEAR = 300.0, 1500.0
#: a member this near to the place's middle is there already and does not come to the exit
THERE = 5000.0
#: the server tells where the members are every 12 s: nobody is taken to be at the place before that
POSITIONS_S = 15.0
#: how close to the gatekeeper's exit one stands
AT_EXIT = 500.0
#: who goes first waits for a member so far behind (one farther off than GONE is in a town), for so long; the sit for MP
#: ends when the healer has so much of it again
BEHIND, GONE, BEHIND_S = 1200.0, 6000.0, 60.0
#: ... and not again for so long, when it did not come
NOT_AGAIN_S = 240.0
HEALER_MP, HEALER_RESTED, MP_REST_S = 0.3, 0.75, 150.0
#: without its healer the party does not go on: it is waited for so long, however far behind, then all go back
HEALER_BEHIND_S = 240.0
#: the longest way of a party
MARCH_S = 2700.0
#: who comes after the others have gone on runs after them by itself past so many aggressive monsters at most. Night of
#: 2027-01-02, with four of them: 59 of 87 who died on the way to their party never got to the exit, ten went on from it alone
LATE_WAY = 1
#: the ends of the wait, for the note of the command
GOES, WITH, NOBODY = "goes", "goes along with", "nobody to pass the monsters with"
AHEAD = "the others are past the monsters already"


class Rally:
    """One member's part of it. ``where(object_id)``: where a member is, ``None`` when that is not known."""

    #: the party goes nowhere without its healer
    healer_first = True

    def __init__(self, session, traveller, where):
        self.session, self.traveller, self.where = session, traveller, where

    def needed(self, place: dict) -> bool:
        """
        A way to ``place`` past more than one aggressive monster (from level HIGH on past any), and it is still ahead: a
        lone hunter dares two of them, but it hunts among easier ones than a party; a healer that does not hunt alone dares
        none. 2026-12-31: 77 of the 82 who died on a
        walk in two hours were members of a party, 59 of them with no other one within 1500; most had not met before.
        """
        s = self.session
        if s.party is None or not s.party.members or not place.get("exit") \
                or place.get("way", 0) <= self._dares and place.get("way_pack", 0) <= PACK:
            return False
        x, y, _ = place["exit"]
        return s.distance(place["x"], place["y"]) + AT_EXIT >= Point(x, y, 0).distance(place["x"], place["y"])

    @property
    def _dares(self) -> int:
        """How many aggressive monsters at a time it passes by itself."""
        return most_fierce(1, self.session.char.level) - 1 if self._may_go_alone() else 0

    def from_the_field(self, place: dict) -> bool:
        """
        Alone in the field, far from the others and with too many monsters on the way on foot: a Scroll of Escape first, then
        by the gatekeeper like everybody. True: read. Night of 2027-01-02: 43 of 87 who died on the way to their party had
        set out on foot from where the last fight or death had left them, past camps; for its length alone no scroll was read.
        """
        s, t = self.session, self.traveller
        members = list(s.party.members) if s.party is not None else []
        if not members or s.distance(place["x"], place["y"]) <= THERE or t.in_a_town(*s.position[:2]) \
                or any(p and s.distance(p[0], p[1]) <= NEAR for p in map(self.where, members)):
            return False
        goal = Point(*map(int, place["exit"])) if self.needed(place) else Point(place["x"], place["y"], place["z"])
        end = t.on_foot_to(goal)
        if end is None or not past_too_many(t.fighter.density, s.position, end, self._dares):
            return False
        log.info("Too many monsters on the way to %s for one alone: back to town first", place["place"])
        return t.read_out(goal)

    def meet(self, place: dict, leader: str = "", alone: bool = True, half: bool = False) -> str:
        """
        To the exit and wait there: :data:`GOES` (on to the place), :data:`WITH` (behind ``leader``, who is here),
        :data:`NOBODY` came, or :data:`AHEAD`: the others are at the place already and the way is too hard for one.
        ``alone``: past a few monsters (:data:`LATE_WAY`, no packs) it runs after them. 2026-12-31: at 94 of 380 exits nobody
        else was, at 65 of them the party was at the place already; who had waited in vain walked on alone all the same.
        ``""``: did not get there. Those who were here and set out are followed at once. ``half``: nobody sets out with
        fewer than half of the others here.
        """
        s, exit_, alone = self.session, Point(*place["exit"]), alone and self._may_go_alone()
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
            if leader and leader.lower() in self._names([*ahead, *self._on_the_way(spots, place, exit_)]):
                # others may stand here still, each waiting for the rest; or it left a moment before we came
                log.info("The others have just set out to %s", place["place"])
                return WITH
            seen.update(near)
            there = [oid for oid, p in spots.items() if p and Point(place["x"], place["y"], 0).distance(p[0], p[1]) <= THERE]
            coming = len(spots) - len(near) - (len(there) if waited > POSITIONS_S else 0)
            if coming <= 0 or waited > RALLY_S:
                log.info("At the exit to %s: %d of %d here after %.0f s", place["place"], len(near), len(spots), waited)
                if half and 2 * len(near) < len(spots):
                    return NOBODY
                if not near:
                    if not there:
                        return NOBODY
                    return GOES if alone and place.get("way", 0) <= LATE_WAY and place.get("way_pack", 0) <= PACK else AHEAD
                return WITH if leader and leader.lower() in self._names(near) else GOES
            s.idle(1.0)
        return "" if s.world.dead else GOES

    def _may_go_alone(self) -> bool:
        """
        Not a healer, a buffer or an orc shaman past the level where it hunts alone. Night of 2027-01-01: of the 234 members who
        died on the way with no other one near 124 were healers, 5.4 in an hour of walking against 0.8 of the fighters.
        """
        char = self.session.char
        return hunts_alone(getattr(char, "class_id", None) or 0, char.level)

    @staticmethod
    def _on_the_way(spots: dict, place: dict, exit_: Point) -> list[int]:
        """Who is between the exit and the place, neither here nor there."""
        goal = Point(place["x"], place["y"], 0)
        return [oid for oid, p in spots.items() if p and exit_.distance(p[0], p[1]) > NEAR
                and THERE < goal.distance(p[0], p[1]) < goal.distance(exit_.x, exit_.y)]

    def beside(self, leader: str) -> bool:
        """``leader`` stands near, out of any town: the way is walked behind that one."""
        s = self.session
        members = s.party.members if s.party is not None else {}
        at = next((self.where(oid) for oid, m in list(members.items()) if leader and (m.get("name") or "").lower() == leader.lower()
                   and m.get("cur_hp") != 0), None)
        return at is not None and s.distance(at[0], at[1]) <= NEAR and not self.traveller.in_a_town(at[0], at[1])

    def march(self, spot: Point, arrive: float = 600.0, healer: bool = True) -> bool:
        """
        On to ``spot`` at the head of the party: who falls behind is waited for, who fell is given the time to be raised, and
        the healer the time to get its MP back. False: did not get there (a death that ended in a town). ``healer``: not
        without one.
        """
        self.healer_first = healer
        s, t = self.session, self.traveller
        until, teleports, left = time.time() + MARCH_S, s.world.teleports, {}
        while time.time() < until and s.world.teleports == teleports:
            why = self._waits(left)
            if why:
                self._wait(left)
                if "healer" in self._waits(left).values():
                    log.info("On the way: the healer does not come")
                    return False
                continue
            if t.walk(spot, arrive=arrive, timeout=until - time.time(), interrupt=lambda: bool(self._waits(left))):
                return True
            if not t.interrupted:
                return False
            s.idle(0.5)
        return False

    def _waits(self, left: dict[int, float]) -> dict[int, str]:
        """Whom the party waits for: behind, fallen, or a healer without MP. ``left``: those waited for in vain, until when."""
        s, out = self.session, {}
        members = list(s.party.members.items()) if s.party is not None else []
        healers = {oid: at for oid, m in members if heals(m) and m.get("cur_hp") != 0 and (at := self.where(oid)) is not None}
        if self.healer_first and healers and not any(s.distance(at[0], at[1]) <= BEHIND for at in healers.values()):
            out[min(healers, key=lambda oid: s.distance(healers[oid][0], healers[oid][1]))] = "healer"
        for oid, m in members:
            at = self.where(oid)
            if oid in out or left.get(oid, 0.0) > time.time() or at is None or (far := s.distance(at[0], at[1])) > GONE:
                continue
            if m.get("cur_hp") == 0:
                out[oid] = "fallen"
            elif far > BEHIND:
                out[oid] = "behind"
            elif heals(m) and m.get("max_mp") and m.get("cur_mp", 0) < HEALER_MP * m["max_mp"]:
                out[oid] = "mp"
        return out

    def _wait(self, left: dict[int, float]) -> None:
        s, t, began = self.session, self.traveller, time.time()
        whom = self._waits(left)
        long = HEALER_BEHIND_S if "healer" in whom.values() else MP_REST_S if "mp" in whom.values() else BEHIND_S
        log.info("On the way: waits for %s", whom)

        def over() -> bool:
            members = s.party.members if s.party is not None else {}
            tired = [oid for oid, why in whom.items() if why == "mp" and oid in members
                     and members[oid].get("cur_mp", 0) < HEALER_RESTED * (members[oid].get("max_mp") or 0)]
            return not tired and not self._waits(left)

        while time.time() - began < long and not s.world.dead and not over():
            if t.fighter.attackers():
                t.fighter.defend()
                continue
            if "mp" in whom.values() and not s.world.sitting:  # the others sit down with who goes first
                s.send(packets.build_request_action_use(0))
                s.wait_until(lambda: s.world.sitting, 2.0)
            s.idle(1.0)
        if s.world.sitting:
            t.nav.stand_up()
        left.update(dict.fromkeys(self._waits(left), time.time() + NOT_AGAIN_S))

    def _names(self, members) -> set[str]:
        return {(self.session.party.members.get(oid, {}).get("name") or "").lower() for oid in members}

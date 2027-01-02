"""
Into the Dimensional Rift and out again, for one character: the talks that take it there and back.

    a town's priest  ->  the Oracle of Dawn / Dusk  ->  its Festival Guide  ->  the waiting room  ->  the Rift Post of a tier
                                                                                     |                  (the party's leader)
    the town it came from  <-  "I want to go back to my world" of a Rift Post  <-----+--  a room, its Guardian of Border

The waiting room is an island: no road, no gatekeeper, and a Scroll of Escape, /unstuck and a death in a room all end in it.
So the way from there to anywhere begins with :meth:`RiftGate.home`, which the traveller asks for by itself
(:attr:`..travel.Traveller.island`).
"""

from __future__ import annotations

import logging
import time

from ..dialog import Talker, html_text
from ..knowledge import Point
from ..signs.catalog import COMPETITION, DAWN, DUSK, NULL, VALIDATION
from ..signs.priest import SignsPriest
from ..travel import SCROLL_OF_ESCAPE, Traveller
from .book import RiftBook, Room

log = logging.getLogger(__name__)

#: the Festival Guides of either Oracle: each of them sends to the Rift
GUIDES = {DAWN: range(31127, 31132), DUSK: range(31137, 31142)}
#: everything of the Rift lies within this of its waiting room, and nothing else does
AROUND, HEIGHT = 12000.0, 1000.0
#: the answer to a link that teleports comes within this long; the new surroundings after this
JUMP_S, ARRIVE_S = 8.0, 2.0
#: an NPC answers from this near
TALKS = 120.0
#: a way home is tried so many times (a scroll first, then the Rift Post)
TRIES = 3
#: what the Rift Post answers to who is not let in -> why
REFUSALS = {"can't go alone": "no party", "not party leader": "not the leader", "is to weak": "too few",
            "located in the waiting room": "not all here", "do not have enough": "no fragments",
            "only one teleportation": "last room"}


class RiftGate:
    """Takes one character to the Rift, through it and back."""

    def __init__(self, session, traveller: Traveller, talker: Talker, priest: SignsPriest, book: RiftBook | None = None):
        self.session = session
        self.traveller = traveller
        self.talker = talker
        self.priest = priest
        self.book = book or RiftBook(session.knowledge)
        #: why the last talk came to nothing
        self.refusal = ""

    # -- where the character is --------------------------------------------------------------------------------------

    def inside(self) -> bool:
        """In the waiting room or a room: no way leads out on foot."""
        return self.holds(Point(*self.session.position))

    def holds(self, spot: Point) -> bool:
        at = self.book.waiting
        return at is not None and at.distance(spot.x, spot.y) < AROUND and abs(spot.z - at.z) < HEIGHT

    def waits(self) -> bool:
        return self.book.waits(*self.session.position)

    def room(self) -> Room | None:
        """The room it is in, of whatever tier."""
        if not self.inside() or self.waits():
            return None
        return next((r for t in self.book.tiers if (r := self.book.room_at(t.number, *self.session.position)) is not None), None)

    # -- there ------------------------------------------------------------------------------------------------------

    def side(self) -> int | None:
        """
        Whose priest lets the character go now, ``None``: nobody's. While the sides gather stones, its own side's (either
        side's for who has joined none); while the seals hold, only the winners' (who has
        not heard who won asks its own priest); in the days between, no priest does.
        """
        cycle = self.priest.cycle
        if cycle.period == VALIDATION:
            return cycle.cabal if cycle.cabal != NULL and cycle.winner in (None, cycle.cabal) else None
        if cycle.period not in (None, COMPETITION):
            return None
        if cycle.cabal != NULL:
            return cycle.cabal
        ids = {n: cabal for cabal in (DAWN, DUSK) for n in self.priest.catalog.priests(cabal)}
        return ids.get(self.traveller.nearest(ids) or self.traveller.nearest_anywhere(ids))

    def open(self) -> bool:
        """Whether there is a way in now, as far as the character has heard."""
        return self.side() is not None

    def to_waiting_room(self) -> bool:
        """From a town to the waiting room of the Rift: priest, Oracle, Festival Guide. It costs nothing."""
        s = self.session
        self.refusal = ""
        if self.waits():
            return True
        if self.inside():
            self.refusal = "in a room"
            return False
        side = self.side()
        if side is None:
            self.refusal = "the priests let nobody of ours go now"
            return False
        dialog = self.priest.visit(side)
        if dialog is None:
            self.refusal = self.priest.refusal
            return False
        if self.side() != side:  # its first page tells the period and who won
            self.refusal = "the priests let nobody of ours go now"
            return False
        page = dialog if self.talker.choose(dialog, r"SevenSigns 8 \d") is not None \
            else self._follow(dialog, r"SevenSignsDesc 1[67]\b")  # "I want to participate in the Festival of Darkness."
        if not self._jump(self._follow(page, r"SevenSigns 8 \d"), r"OracleTeleport$"):
            return self._refused("the priest does not send to the Oracle")
        if not self._jump(self._guide(side), r"OracleTeleport Dimensional"):
            return self._refused("no Festival Guide sends to the Rift")
        if not self.waits():
            self.refusal = f"not in the waiting room: {s.position}"
            return False
        self._write("arrived", side=side)
        return True

    def enter(self, tier: int) -> bool:
        """The party's leader, all members in the waiting room with their fragments: into a room of the tier."""
        self.refusal = ""
        post = next((t for t in self.book.tiers if t.number == tier), None)
        if post is None or not self.waits():
            self.refusal = "no such tier" if post is None else "not in the waiting room"
            return False
        dialog = self.traveller.visit(post.post, by_foot=True)
        if not self._jump(dialog, rf"_EnterRift {tier}\b"):
            # the one refusal without a page is that of a tier with parties in all its rooms
            return self._refused("full" if dialog is not None else "the Rift Post does not answer")
        self._write("entered", tier=tier, room=getattr(self.room(), "number", None))
        return True

    # -- in a room --------------------------------------------------------------------------------------------------

    def change_room(self, hurried: bool = False) -> bool:
        """
        The leader gives up this room for the next one: it counts as one of the trip's. ``hurried``: under blows, without
        fighting them off first.
        """
        return self._ask_guardian(r"_ChangeRiftRoom", hurried=hurried) and not self.waits()

    def give_up(self, hurried: bool = False) -> bool:
        """The leader takes all of the party back into the waiting room."""
        return self._ask_guardian(r"_Chat 1\b", r"_ExitRift", hurried=hurried) and self.waits()

    def _ask_guardian(self, *patterns: str, hurried: bool = False) -> bool:
        self.refusal = ""
        room = self.room()
        if room is None:
            self.refusal = "in no room"
            return False
        page = self._run_to(room) if hurried else self.traveller.visit(room.guardian, by_foot=True)
        for pattern in patterns[:-1]:
            page = self._follow(page, pattern)
        if not self._jump(page, patterns[-1]):
            return self._refused("the guardian does not let go")
        self._write("left_room", room=room.number, how=patterns[-1].strip("_"))
        return True

    def _run_to(self, room: Room):
        """The guardian's first page, whoever is hitting us meanwhile."""
        s = self.session
        npc = s.find_npc(room.guardian)
        if npc is None:
            return None
        if s.distance(npc.x, npc.y) > TALKS:
            self.traveller.nav.move_to(Point(npc.x, npc.y, npc.z), arrive=TALKS * 0.7, timeout=8.0)
        return self.talker.open(npc)

    # -- back -------------------------------------------------------------------------------------------------------

    def leave(self) -> bool:
        """From the waiting room back to the town whose priest sent the character."""
        self.refusal = ""
        if not self.waits():
            self.refusal = "not in the waiting room"
            return False
        post = min(self.book.tiers, key=lambda t: self.session.distance(t.post_at.x, t.post_at.y)).post
        if not self._jump(self.traveller.visit(post, by_foot=True), r"OracleTeleport Return"):
            return self._refused("the Rift Post does not send back")
        self._write("left")
        return not self.inside()

    def home(self, unstuck: bool = True) -> bool:
        """
        Out of the Rift, wherever in it the character is; ``True`` also when it is not there. From a room a scroll (or
        ``unstuck``) leads into the waiting room only, as a death does; a party still plays on when one of it goes so.
        """
        s, t = self.session, self.traveller
        for _ in range(TRIES):
            if s.world.dead and not t.fighter.revive():
                return False
            if not self.inside():
                return True
            if self.waits():
                if self.leave():
                    return True
                continue
            if not (s.item_count(SCROLL_OF_ESCAPE) and t.escape()) and not s.world.dead and not (unstuck and t._unstuck()):
                self.refusal = "no way out of the room"
                return False
        return not self.inside()

    # -- talks ------------------------------------------------------------------------------------------------------

    def _guide(self, side: int):
        """The first page of the nearest Festival Guide of this side's Oracle."""
        s = self.session
        at = {n: s.knowledge.nearest_spawn(n, *s.position[:2]) for n in GUIDES[side]}
        near = min((n for n, p in at.items() if p is not None), key=lambda n: s.distance(at[n].x, at[n].y), default=None)
        return self.traveller.visit(near, by_foot=True) if near is not None else None

    def _follow(self, dialog, pattern: str):
        link = self.talker.choose(dialog, pattern)
        return self.talker.follow(link) if link is not None else None

    def _jump(self, dialog, pattern: str) -> bool:
        """Takes the link; ``True`` once the character is somewhere else."""
        s, link = self.session, self.talker.choose(dialog, pattern)
        if link is None:
            return False
        teleports, asked = s.world.teleports, time.time()

        def answered() -> bool:
            return s.world.teleports > teleports or s.dialog is not None and s.dialog.received >= asked

        self.talker.follow(link, expect=answered, timeout=JUMP_S)
        if s.world.teleports == teleports:  # some send a page along with the teleport
            s.wait_until(lambda: s.world.teleports > teleports, 1.0)
        if s.world.teleports == teleports:
            page = html_text(s.dialog.html).lower() if s.dialog is not None and s.dialog.received >= asked else ""
            self.refusal = next((why for text, why in REFUSALS.items() if text in page), page[:80])
            return False
        s.idle(ARRIVE_S)
        return True

    def _refused(self, why: str) -> bool:
        self.refusal = self.refusal or why
        self._write("refused", why=self.refusal)
        log.info("The Rift: %s", self.refusal)
        return False

    def _write(self, phase: str, **more) -> None:
        self.session.journal.write({"kind": "rift", "status": "note", "phase": phase, **more})


__all__ = ["RiftGate"]

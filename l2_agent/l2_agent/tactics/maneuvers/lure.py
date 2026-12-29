"""
Lure a monster out: up to it until it notices the character, then back to where the party waits. One that attacks nobody
by itself gets a blow first.
"""

from __future__ import annotations

import logging
import time

from ...knowledge import Point

log = logging.getLogger(__name__)

#: an aggressive monster sees this far at most (server: 450); this much nearer one is seen for sure
SEES, NEARER = 450.0, 120.0
#: it looks round about once a second: so long in its sight, then it gets a blow; so long to land that
LOOKS_S, BLOW_S = 3.0, 8.0
#: one that attacks nobody by itself is walked up to within this, the blow is the last step
STRIKES_FROM = 150.0
#: an order to hit is given again after so long without an answer; after so many it steps right up to the monster
ORDER_S, ORDERS, UP_TO = 1.0, 2, 60.0
#: walking there and back takes so long at most
THERE_S, BACK_S = 12.0, 14.0
#: with less than this share of HP nobody goes in for another one
GOES_HP = 0.5


class Lure:
    """One monster (and those that come with it) from the room to the place."""

    note = "lures"

    def __init__(self, mob: int, spot: Point, wild: bool):
        self.mob, self.spot, self.wild = mob, spot, wild
        #: what came of it: "came", "no" (it does not follow or cannot be reached), "" (broken off)
        self.done = ""
        #: the monster that came, 0: none; not always the one we went for
        self.came = 0

    def step(self, play, now: float, stop) -> bool:
        """There and back: it takes the time it takes, but ends at once when others of us are hit."""
        s = play.session
        self.done, self.came = "", 0
        entry = play._unhide(self.mob)  # on the radar, or it is not told whom it runs at
        if entry is None or s.char.cur_hp < GOES_HP * max(s.char.max_hp, 1):
            return False

        def off() -> bool:
            return stop() or s.world.dead or bool(play.threats(time.time()))

        def seen() -> bool:
            return self.noticed(play)

        reached = play.nav.move_to(Point(int(entry["x"]), int(entry["y"]), int(entry["z"])),
                                   arrive=SEES - NEARER if self.wild else STRIKES_FROM, timeout=THERE_S,
                                   interrupt=lambda: off() or seen())
        if off():
            return True
        if not seen() and not reached:
            self.done = "no"
            return True
        if not seen() and self.wild:
            s.wait_until(lambda: seen() or off(), LOOKS_S)
        if not seen() and not off():
            self._strike(play, lambda: seen() or off())
        if off():
            return True
        self.done = "came" if seen() else "no"
        self.came = self._who(play) if self.done == "came" else 0
        play.nav.move_to(self.spot, arrive=60, timeout=BACK_S, interrupt=off)
        return True

    def _strike(self, play, over) -> None:
        """
        Hit it until it answers. One order was not enough in the trials of 2026-12-25: the server had no blow of it, the
        walk there may have been under way still, or the monster walked on.
        """
        s = play.session
        for orders in range(round(BLOW_S / ORDER_S)):
            if over():
                return
            entry = play._entry(self.mob)
            if entry is None:
                return
            if orders >= ORDERS and s.distance(entry["x"], entry["y"]) > UP_TO:
                play.nav.move_to(Point(int(entry["x"]), int(entry["y"]), int(entry["z"])), arrive=UP_TO, timeout=2.0,
                                 interrupt=over)
            play._engage(self.mob, strike=True)
            s.wait_until(over, ORDER_S)

    def noticed(self, play) -> bool:
        """Whether it (or another one) is after us."""
        return play.hit_now() or self._who(play) != 0

    def _who(self, play) -> int:
        """The monster that is after us: the one we went for before any other, then the nearest. 0: none."""
        now, s = time.time(), play.session
        after = []
        for m, e in play.rooms.monsters().items():
            track, (_, hit_at) = s.tracker.tracks.get(m), play.on_party.get(m, (0, 0.0))
            if e.get("attacking_me_until", 0.0) > now or now - hit_at <= 3.0 \
                    or track is not None and track.follows == s.char.object_id:
                after.append((m != self.mob, s.distance(e["x"], e["y"]), m))
        return min(after)[2] if after else 0



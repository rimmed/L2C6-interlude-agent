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

    def step(self, play, now: float, stop) -> bool:
        """There and back: it takes the time it takes, but ends at once when others of us are hit."""
        s = play.session
        self.done = ""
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
            play._engage(self.mob)
            s.wait_until(lambda: seen() or off(), BLOW_S)
        if off():
            return True
        self.done = "came" if seen() else "no"
        play.nav.move_to(self.spot, arrive=60, timeout=BACK_S, interrupt=off)
        return True

    def noticed(self, play) -> bool:
        """Whether it (or another one) is after us."""
        now, s = time.time(), play.session
        track = s.tracker.tracks.get(self.mob)
        entry = play._entry(self.mob) or {}
        return play.hit_now() or entry.get("attacking_me_until", 0.0) > now \
            or track is not None and track.follows == s.char.object_id



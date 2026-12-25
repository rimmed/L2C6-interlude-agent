"""
The way back to the hunt: the character remembers where it last fought out of town, and in ``lead`` or
``party_play`` without a spot of the mind's it goes back there after a death, a scroll to town or shopping, as a player
goes back to the spot of the party. Seen on 2026-12-25: 21 of 30 agents of the load test ended in towns, the modes
played on where they stood.

:class:`HuntSpot` holds the rules (no game objects: tested alone); :func:`back_to_spot` is the step of
:class:`~.mind.Mind` that walks there. The mind turns it off with ``tune {return_to_spot: 0}``, or stays with ``hold``.
"""

from __future__ import annotations

import json
import logging
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from l2_actor.executor import HEALING_POTION_IDS

from ..knowledge import Point

if TYPE_CHECKING:
    from .mind import Mind

log = logging.getLogger(__name__)

#: the play's notes of a fight (party_play.py, healer.py): the spot is where they come
FIGHTING = ("fight", "pull", "aggression", "guards", "casts", "spoil")
#: a spot older than this is forgotten (a new session goes where the mind sends it)
KEEP_S = 2 * 3600.0
#: farther than this from the spot: away from it ...
FAR = 2500.0
#: ... and back only from a town or from this far (a chase, a wrong turn nearby is the play's own business)
VERY_FAR = 8000.0
#: away this long first: the party gathers, the dead get up, a shop is done
SETTLE_S = 20.0
#: a leader of party_play nearer than this leads the way back itself
LEADER_NEAR = 3000.0
#: buy before the way back when fewer shots / healing potions than this are left
FEW_SHOTS, FEW_POTIONS = 300, 5


@dataclass
class Spot:
    """Where and when the character last fought."""

    x: float
    y: float
    z: float
    at: float


class HuntSpot:
    """The last spot of a fight out of town (in ``path``), and when to go back to it."""

    def __init__(self, path: Path | None = None, clock=time.time):
        self.path, self.clock = path, clock
        self.spot: Spot | None = None
        self._away_since: float | None = None
        if path is not None:
            try:
                self.spot = Spot(**json.loads(path.read_text()))
            except (OSError, ValueError, TypeError):
                self.spot = None

    def seen(self, position, note: str, now: float | None = None) -> bool:
        """The play's step ended with ``note`` at ``position``: a fight makes it the spot. Whether it did."""
        if not any(note.startswith(word) for word in FIGHTING):
            return False
        now = self.clock() if now is None else now
        self.spot = Spot(float(position[0]), float(position[1]), float(position[2]), now)
        self._away_since = None
        if self.path is not None:
            try:
                self.path.write_text(json.dumps(self.spot.__dict__))
            except OSError:
                log.warning("hunt spot not saved to %s", self.path)
        return True

    def away(self, position) -> float:
        """How far ``position`` is from the spot (0 without one)."""
        if self.spot is None:
            return 0.0
        return math.hypot(position[0] - self.spot.x, position[1] - self.spot.y)

    def way_back(self, position, in_town, now: float | None = None) -> Point | None:
        """
        The spot to go back to, or ``None``: known and recent, ``position`` far from it and in a town (``in_town``:
        a callable, asked only then) or very far, and so for :data:`SETTLE_S` already.
        """
        now = self.clock() if now is None else now
        if self.spot is None or now - self.spot.at > KEEP_S:
            return None
        far = self.away(position)
        if far <= FAR or (far <= VERY_FAR and not in_town()):
            self._away_since = None
            return None
        if self._away_since is None:
            self._away_since = now
        if now - self._away_since < SETTLE_S:
            return None
        return Point(int(self.spot.x), int(self.spot.y), int(self.spot.z))

    def went_back(self) -> None:
        """The way back was tried: wait :data:`SETTLE_S` again before the next try."""
        self._away_since = None


def back_to_spot(mind: Mind, kind: str, args: dict, generation: int) -> bool:
    """
    The mind's step before the mode plays: in ``lead`` / ``party_play`` with no spot of the mind's, far from the hunt,
    buy what lacks and go back. Whether it went (the mode's step then starts afresh there).
    """
    c, s = mind.character, mind.session
    if kind not in ("lead", "party_play") or "x" in args or s.world.dead or not mind.tuning["return_to_spot"]:
        return False
    if kind == "party_play" and mind.play is not None:  # the leader near: following it is the way back
        leader = mind.play.where(mind.play.member_id(args.get("leader", "")))
        if leader is not None and math.hypot(leader[0] - s.position[0], leader[1] - s.position[1]) < LEADER_NEAR:
            return False
    spot = mind.spot.way_back(s.position, lambda: c.traveller.town.contains(*s.position[:2]))
    if spot is None:
        return False
    mind.spot.went_back()
    shot = c.equipment._shot_item()
    if (shot and s.item_count(shot) < FEW_SHOTS or sum(s.item_count(i) for i in HEALING_POTION_IDS) < FEW_POTIONS) \
            and s.adena >= 10000 and c.traveller.town.contains(*s.position[:2]):
        c.equipment.supply(1.0, gear=False)
        mind._stock_shots()
    if kind == "lead" and s.party:
        mind.chatter.say("party", "йдемо назад на спот")
    far = round(mind.spot.away(s.position))
    ok = c.traveller.reach(spot, arrive=300, interrupt=lambda: mind.book.interrupt(generation))
    mind.feed.emit("back_to_spot", spot=[spot.x, spot.y, spot.z], far=far, ok=bool(ok))
    log.info("Back to the hunting spot %s from %d away: %s", spot, far, "there" if ok else "not there")
    mind.play = None  # the mode plays on from the spot
    return True

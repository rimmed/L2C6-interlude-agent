"""
Adena for a teleport on the character's side: :class:`FareNeed` knows when it stands in a town without the fare to where
it wants to go, :class:`FareGift` brings another player the fare (the action ``give_fare``), window to window. Who asks
whom, and who gives, is up to the society (:mod:`l2_agent.society.fare_talk`). A gift: nobody keeps account of it.

2027-01-02: one of level 68 paid 39 000 of its 50 000 adena for a way, died there and stood in Rune with 19 adena all day.
"""

from __future__ import annotations

import logging
import math
import random
import re
import time
from dataclasses import dataclass
from typing import Callable

from ..knowledge import Point
from ..market.deal import ADENA, ALONE_NOWHERE, OFF, DirectDeal
from ..market.places import LANDMARKS, TOWN_WORDS
from ..regions import TOWNS

log = logging.getLogger(__name__)

#: a giver parts with no more than this share of its adena, its own ways there and back included; nobody gives or asks for more
#: than ``MOST``
SHARE, MOST = 0.05, 60_000
#: a journey refused so long ago is no wish any more
WISH_S = 1800.0
#: the fee of any journey is under this
ANY_FEE = 10_000_000
#: the player is beside, in the same place; for one farther away it travels
NEAR = 3000.0
#: how long it holds the trade out to the player
HOLDS_OUT_S = 90.0
#: how it ended, the first word of the note
GIVEN, FIGHT, BUSY, DEAR, FAR, CALLED_OFF, REFUSED = "given", "fight", "busy", "dear", "far", "called off", "not taken"

#: the towns in a line as it was typed
NAMES = {**TOWN_WORDS, "Oren": r"\boren\b|\bорен", "Heine": r"\bheine\b|\b[гх]ейн", "Schuttgart": r"\bschuttgart|\bшут+гарт",
         "Rune": r"\brune\b|\bрун[аіиу]?\b"}


def town_named(text: str) -> str:
    """The town the line names, ``""``."""
    return next((town for town, words in NAMES.items() if re.search(words, text.lower())), "")


@dataclass
class Wish:
    """A journey that was not made: to ``goal``, ``fee`` adena from ``town``."""

    goal: Point
    fee: int
    town: str
    at: float
    #: the society sent it there (the party's place), not its own idea of a hunt
    sent: bool


class FareNeed:
    """What a character lacks for the way to where it wants to go. ``sent()``: whether it goes by the society's word."""

    def __init__(self, session, traveller, sent: Callable[[], bool] = lambda: False):
        self.session, self.traveller, self.sent = session, traveller, sent
        self._wishes: list[Wish] = []

    def refused(self, goal: Point, now: float | None = None) -> None:
        """There was no way to ``goal``, or too little adena for it: which of the two?"""
        now = time.time() if now is None else now
        x, y, _ = self.session.position
        if not self.traveller.in_a_town(x, y):
            return
        fee = sum(hop.fee for hop in self.traveller.plan(goal, adena=ANY_FEE) or ())
        if fee > self.session.adena:
            self._wishes = [w for w in self._wishes if now - w.at < WISH_S and w.goal != goal]
            self._wishes.append(Wish(goal, fee, self.traveller.here.name, now, self.sent()))

    def wish(self, now: float | None = None) -> Wish | None:
        """The journey it lacks the fare for, if it still does: the one it was sent on last, else the cheapest."""
        now, s = time.time() if now is None else now, self.session
        x, y, _ = s.position
        if s.world.dead or not self._wishes or not self.traveller.in_a_town(x, y):
            return None
        town = self.traveller.here.name
        wishes = [w for w in self._wishes if now - w.at < WISH_S and w.town == town]
        sent = [w for w in wishes if w.sent]
        wish = sent[-1] if sent else min(wishes, key=lambda w: w.fee, default=None)
        return wish if wish is not None and 0 < wish.fee - s.adena <= MOST else None

    def brief(self, now: float | None = None) -> dict | None:
        """For the status: how much it lacks, in whole hundreds, in which town, and where the gatekeeper stands."""
        wish = self.wish(now)
        if wish is None:
            return None
        x, y, _ = self.session.position
        gate = min((p for _, p, _ in self.traveller._towns()), key=lambda p: p.distance(x, y), default=None)
        return {"lack": math.ceil((wish.fee - self.session.adena) / 100) * 100, "town": wish.town,
                **({"gate": [gate.x, gate.y, gate.z]} if gate is not None else {})}


def gate_of(traveller, town: str) -> Point | None:
    """Where the gatekeeper of ``town`` stands, ``None``: not known."""
    known = next((m.spot for m in LANDMARKS if m.town == town and m.kind == "gatekeeper"), None)
    area = next((t.area for t in TOWNS if t.name == town), None)
    if known is not None or area is None:
        return known
    inside = [(len(offers), p) for _, p, offers in traveller._towns() if area.contains(p.x, p.y)]
    return max(inside, key=lambda g: g[0], default=(0, None))[1]  # the Ivory Tower's, by Oren, go to fewer places


class FareGift:
    """Brings one player adena for a teleport. ``say(player, text)`` whispers; ``promise(player, amount)``: it is on its way."""

    def __init__(self, character, say: Callable[[str, str], None], promise: Callable[[str, int], None],
                 rng: random.Random | None = None):
        self.character, self.session = character, character.session
        self.say, self.promise, self.rng = say, promise, rng or random.Random()

    def give(self, social, player: str, amount: int, where: tuple | None = None, town: str = "",
             since: float = 0.0) -> tuple[bool, str]:
        """
        The gift, and how it ended (:data:`GIVEN` ... first). ``where``: the spot of a player of the party, ``town``: the one
        the player has named. Whispered "відбій" later than ``since``, the player needs nothing any more.
        """
        s, traveller = self.session, self.character.traveller

        def off() -> bool:
            return any(line["name"] == player and line["channel"] == "whisper" and not line["own"] and line["time"] >= since
                       and OFF.search(str(line["text"])) for line in list(s.chat))

        why = self._unfit(amount)
        if why:
            return False, why
        if not self._in_sight(player):
            goal = Point(*map(int, where)) if where is not None else gate_of(traveller, town) if town else None
            if goal is None:
                return False, FAR
            if s.distance(goal.x, goal.y) > NEAR:
                hops = traveller.plan(goal)
                if not hops or not traveller.in_a_town(goal.x, goal.y):  # it gives up no hunt for hours of walking
                    return False, FAR
                if amount + 2 * sum(hop.fee for hop in hops) > s.adena * SHARE:
                    return False, DEAR
            self.promise(player, amount)
            if not traveller.reach(goal, arrive=300, interrupt=lambda: off() or self._in_sight(player)) \
                    and not self._in_sight(player):
                return False, CALLED_OFF if off() else FAR
            if not self._in_sight(player) and not off():
                self.say(player, self.rng.choice(ALONE_NOWHERE))
        else:
            self.promise(player, amount)
        deal = DirectDeal(s, social, rng=self.rng, say=self.say, honesty=1.0,  # nobody tricks with a gift
                          walk=lambda x, y, z: bool(traveller.walk(Point(int(x), int(y), int(z)), arrive=80.0)))
        result = deal.run(player, {ADENA: amount}, {}, HOLDS_OUT_S, off=off)
        ok = result.status == "done"
        s.journal.write({"kind": "fare", "status": "ok" if ok else "failed", "player": player, "adena": amount,
                         "reason": result.note})
        if ok:
            return True, f"{GIVEN} {amount}"
        return False, CALLED_OFF if result.status == "called_off" else f"{REFUSED}, {result.note}"

    def _in_sight(self, player: str) -> bool:
        s = self.session
        return any((info.get("name") or "").lower() == player.lower() and oid in s.players for oid, info in s.player_info.items())

    def _unfit(self, amount: int) -> str:
        s = self.session
        if s.world.dead or self.character.in_fight:
            return FIGHT
        if s.trade is not None:
            return BUSY
        return "" if 0 < amount <= min(s.adena * SHARE, MOST) else DEAR

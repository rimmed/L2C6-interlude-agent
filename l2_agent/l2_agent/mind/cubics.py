"""
Keeps the character's own cubics out: summoned in a quiet moment of the party's play (before the next pull), again
shortly before they are over. The combat model never casts them (``PartyPlay._mp_budget``).

What is out is read from UserInfo. A cubic of another player takes a place too and is not driven out.
"""

from __future__ import annotations

import logging
import time

from l2_client import packets

from ..cubics import CRYSTAL_D, LASTS_S, OWN, SPIRIT_ORE, Cubic, allowed
from ..roles import mp_cost

log = logging.getLogger(__name__)

#: summoned again this long before the end
AGAIN_S = 60.0
#: a tank spends its MP as fast as it comes: for a cubic it drinks a Mana Potion and lets the next pull wait so long at
#: most, then not for a while (a cubic costs 40 MP in a quarter of an hour)
MANA_POTION, MP_WAIT_S, MP_AGAIN_S = 728, 20.0, 60.0
#: a cast not seen starting after START_S is asked for again; UserInfo may come so much after the cast
START_S, SHOWS_S = 3.0, 1.0
#: after a cast that brought nothing: at once again (the pull waits), from the third in a row on much later
RETRY_S, RETRIES, RETRY_LONG_S = 1.0, 3, 60.0
#: says once that the crystals last less than this many minutes
LOW_MIN = 30.0
#: what was told is told again after this long at the soonest; that there are none left only when there were some between
TOLD_AGAIN_S = {"low": 1800.0, "none": float("inf")}
NAMES = {CRYSTAL_D: "кристалів D", SPIRIT_ORE: "спіріт орів"}


class Cubics:
    """The cubics of one character in its party play."""

    def __init__(self, play):
        self.play = play
        #: skill -> when its cubic came out
        self._since: dict[int, float] = {}
        self._asked: tuple[int, float] = (0, 0.0)
        self._failed = 0
        self._retry_at = self._hold_until = 0.0
        self._short_at = self._potion_at = 0.0
        #: (item, what) -> when it was told; kept with the session, a new play begins with every word of the party
        session = play.session
        if not hasattr(session, "told_short"):
            session.told_short = {}
        self._said: dict[tuple[int, str], float] = session.told_short

    def _levels(self) -> dict[int, int]:
        return {sk.get("id", sk.get("skill_id")): int(sk.get("level", 1)) for sk in self.play.session.char.skills}

    def own(self) -> list[tuple[Cubic, int]]:
        """The cubics to keep out, with the level of the skill: the best ones, as many as it may hold."""
        levels = self._levels()
        return [(c, levels[c.skill]) for c in OWN.values() if c.skill in levels][:allowed(levels)]

    def minutes_left(self, item: int) -> float | None:
        """How long the character's pieces of ``item`` keep its cubics out, ``None``: it needs none."""
        once = sum(c.count(level) for c, level in self.own() if c.item == item)
        return self.play.session.item_count(item) // once * (LASTS_S - AGAIN_S) / 60.0 if once else None

    def _on(self) -> set[int]:
        return set(getattr(self.play.session.char, "cubics", None) or ())

    def tick(self, now: float, calm: bool) -> bool:
        """``True`` while the character is at it: no pull and no step then (a fight takes over at once)."""
        s = self.play.session
        asked, at = self._asked
        if asked:
            started = s.world.cast_until > at
            if now < (s.world.cast_until + SHOWS_S if started else at + START_S):
                return calm
            self._asked = (0, 0.0)
            self._ended(asked, started, started and OWN[asked].cubic in self._on(), now)
        if not calm:
            self._short_at = 0.0
        if not calm or now < self._retry_at or now < s.world.cast_until:
            return calm and now < self._hold_until
        on, own = self._on(), self.own()
        free = allowed(self._levels()) - len(on)
        for cubic, level in own:
            if cubic.cubic in on:
                since = self._since.get(cubic.skill)
                if since is None or since + LASTS_S - now > AGAIN_S:
                    continue  # out before this play began: it is summoned again when it is gone
            elif free <= 0:
                continue
            if s.encoder._cooldown_until.get(cubic.skill, 0.0) > now:
                continue
            if s.item_count(cubic.item) < cubic.count(level):
                self._tell(cubic.item, "none", f"нема {NAMES[cubic.item]}, кубіка не буде")
                continue
            if s.char.cur_mp < mp_cost(cubic.skill, level):
                return self._wait_for_mp(now)
            self._short_at = 0.0
            s.send(packets.build_use_skill(cubic.skill))
            self._asked = (cubic.skill, now)
            return True
        return False

    def _wait_for_mp(self, now: float) -> bool:
        s = self.play.session
        if not self._short_at:
            self._short_at = now
            potion = s.items_of(MANA_POTION)
            if potion and now - self._potion_at > MP_AGAIN_S:
                self._potion_at = now
                s.send(packets.build_use_item(potion[0]["object_id"]))
        if now - self._short_at < MP_WAIT_S:
            return True
        self._short_at, self._retry_at = 0.0, now + MP_AGAIN_S
        return False

    def _ended(self, skill: int, started: bool, out: bool, now: float) -> None:
        s, item = self.play.session, OWN[skill].item
        if not out:
            self._failed += 1
            again = self._failed < RETRIES
            self._retry_at = now + (RETRY_S if again else RETRY_LONG_S)
            self._hold_until = self._retry_at if again else 0.0
            log.info("Cubic %d did not come out (%d in a row, the cast %s, %d MP)", skill, self._failed,
                     "began" if started else "did not begin", s.char.cur_mp)
            return
        self._failed = 0
        self._since[skill] = now
        left = s.item_count(item)
        log.info("Cubic %d is out (%d of item %d left)", skill, left, item)
        s.journal.write({"kind": "cubic", "status": "note", "skill": skill, "item": item, "left": left})
        minutes = self.minutes_left(item)
        if minutes is not None and minutes >= LOW_MIN:
            for k in [k for k in self._said if k[0] == item]:
                del self._said[k]
        elif minutes:
            self._tell(item, "low", f"{NAMES[item]} на кубіки лишилось хв на {minutes:.0f}")

    def _tell(self, item: int, what: str, text: str) -> None:
        now = time.time()
        told = self._said.get((item, what))
        if self.play.say is not None and (told is None or now - told >= TOLD_AGAIN_S[what]):
            self._said[item, what] = now
            self.play.say(text)

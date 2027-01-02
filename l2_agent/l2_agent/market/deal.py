"""
A deal agreed in the chat, done window to window: who, what each side gives, how much adena. :class:`DirectDeal` goes
to the landmark of the town the seller has named, to the player there, opens the trade (or takes the player's request), puts its side in and presses OK only after it has
looked into the partner's side: the items and the adena agreed, not less.

A sly persona (low Honesty-Humility) now and then puts in less than agreed and waits: when the partner presses OK
without looking, the trade goes through so; when the partner says something or waits, the character "remembers"
("ой, сорі"), cancels and puts in all (the server takes an item into the window once, so a short stack cannot be made
whole). It is caught then, and the deal's result says so: the society spoils the others' attitude to it.
"""

from __future__ import annotations

import logging
import math
import random
import re
import time
from dataclasses import dataclass, field
from functools import partial
from typing import Callable

from l2_client import packets

from ..social import TOO_FAR
from .places import REACH, TOWN_REACH, Landmark, beside, landmark_for

log = logging.getLogger(__name__)

ADENA = 57
#: an agent this honest never tricks; below it the chance grows to TRICK_MOST
TRICK_BELOW, TRICK_MOST = 0.35, 0.5
#: what a trick holds back of a stack (share)
HOLD_BACK = (0.1, 0.25)
#: a held-back trick is given up when the partner has not pressed OK this long (it looks into the window)
TRICK_PATIENCE_S = (6.0, 12.0)
#: the trade range and how near the character goes
TRADE_RANGE, ARRIVE = 150.0, 80.0
#: OK pressed farther than 150 from the partner (heights count) makes the server cancel the trade: it is pressed this near
OK_RANGE = 110.0
#: seconds from one trade request to the next; after "too far" sooner: one of the two has just learnt where it stands
ASK_AGAIN_S, TOO_FAR_AGAIN_S = 20.0, 5.0
#: how long it stands after a walk to the partner that found no way: 2026-12-31 one tried 3899 times in four minutes
NO_WAY_S = 2.0
#: a partner not beside it for so long is gone; one who does not answer so many requests has something else to do
GONE_S, ASKS = 45.0, 5
#: an open window has at least so long, however late it opened
WINDOW_S = 30.0
#: a partner who closed the window is given so long to open it again. 2026-12-28: one that had put in too little cancelled
#: to put in all, and the seller took it for the end
AGAIN_S, PARTNER_CANCELLED = 25.0, "the partner cancelled"
#: a partner who pressed OK on a short side: the trade is cancelled after this long (nothing can be put in any more)
FIX_S = 3.0
#: with a place to meet the partner is waited for so long there, and the way there and the waiting end after so long
MEET_S, MEET_MOST_S = 600.0, 1200.0
#: a buyer waits so long for the seller to name the place before it goes to the town's
UNNAMED_S = 25.0
#: a seller who waits so long opens its store meanwhile, with what the partner has not asked for
STORE_AFTER_S = 10.0
#: with nothing to work with at its bench it looks again only after so long
BENCH_AGAIN_S = 60.0
#: nobody there so long after it came: it writes where it stands and asks, again after a while, a few times
ALONE_S, ALONE_AGAIN_S, ALONE_ASKS = 20.0, 90.0, 3
#: a way that failed (a fight, a death) is begun anew so often
WAY_TRIES = 4
#: a seller goes to where the partner says it stands only after so long in the place it has named itself
SELLER_MOVES_S = 90.0
#: what it writes then ({place}: "біля складу, Randolf"), and what it says of a place not worth the way
ALONE = ("я {place}, а ти де?", "стою {place}, не бачу тебе. ти де?", "я вже {place}, де ти?")
ALONE_NOWHERE = ("ти де? не бачу тебе", "де ти стоїш?")
NOT_THERE = ("ой, це далеко, відбій", "сорі, відбій, туди не поїду")
#: for less it does not go to another town
TRIP_WORTH = 5000
#: the partner's word that a deal agreed on is off: it has agreed with somebody else, or the goods are gone
OFF = re.compile(r"відбій|\bvidbi[jy]\b", re.IGNORECASE)


@dataclass
class DealResult:
    """
    How a deal ended: ``done``, ``cancelled``, ``short`` (the partner pressed OK with less, once), ``cheated`` (twice),
    ``no_partner``, ``called_off`` (the partner has agreed with somebody else).
    """

    status: str
    trick: bool = False
    caught: bool = False
    note: str = ""
    got: dict[int, int] = field(default_factory=dict)

    def line(self) -> dict:
        return {"status": self.status, "trick": self.trick, "caught": self.caught, "note": self.note,
                "got": {str(k): v for k, v in self.got.items()}}


def window(entries: list[dict]) -> dict[int, int]:
    """Item id -> count of one side of the trade window."""
    out: dict[int, int] = {}
    for e in entries:
        out[int(e["item_id"])] = out.get(int(e["item_id"]), 0) + int(e["count"])
    return out


def missing(have: dict[int, int], want: dict[int, int]) -> dict[int, int]:
    """What ``have`` lacks of ``want``."""
    return {i: n - have.get(i, 0) for i, n in want.items() if have.get(i, 0) < n}


class DirectDeal:
    """The window-to-window deals of one character."""

    def __init__(self, session, social, honesty: float = 0.5, rng: random.Random | None = None,
                 say: Callable[[str, str], None] | None = None, walk: Callable[[float, float, float], bool] | None = None,
                 item_name: Callable[[int], str] | None = None, log_=None,
                 go: Callable[[object, Callable[[], bool]], bool] | None = None,
                 store: Callable[[bool], object] | None = None,
                 bench: Callable[[], Callable[[Callable[[], bool]], bool] | None] | None = None):
        self.session = session
        self.social = social
        self.honesty = honesty
        self.rng = rng or random.Random()
        self.say = say or (lambda _to, _text: None)
        self.walk = walk
        #: to a place in this town or another, until the second argument says stop
        self.go = go
        #: opens (True) the own store while it waits, closes it (False)
        self.store = store
        #: a crafter's work while it waits, ``None``: nothing to do; it ends when its argument says stop, ``False``: nothing made
        self.bench = bench or (lambda: None)
        self.item_name = item_name or str
        self.log = log_
        #: player -> how often they pressed OK on a short side (a second time is a cheat)
        self._shorted: dict[str, int] = {}
        #: the store was opened while it waits
        self._kept = False
        #: why the trade window did not open
        self._why = ""

    @property
    def trick_chance(self) -> float:
        if self.honesty >= TRICK_BELOW:
            return 0.0
        return TRICK_MOST * (TRICK_BELOW - self.honesty) / TRICK_BELOW

    # -- the partner -----------------------------------------------------------

    def _partner(self, name: str) -> int | None:
        s = self.session
        return next((oid for oid, info in s.player_info.items()
                     if (info.get("name") or "").lower() == name.lower() and oid in s.players), None)

    def _distance(self, oid: int) -> float:
        x, y = self.session.player_at(oid)[:2]
        return math.hypot(x - self.session.position[0], y - self.session.position[1])

    def _place(self, named: Landmark | None, heard: Landmark | None, town: str, sells: bool, there: float) -> Landmark | None:
        """
        Where to go: the seller's place holds, so that two never change places; it is ``there`` seconds in its own. A
        buyer who has heard of none goes to the town's, at once from away, else when none is named.
        """
        if sells:
            return heard if heard is not None and (named is None or there > SELLER_MOVES_S) else named
        if heard is not None or named is not None or not town:
            return heard or named
        spot = landmark_for(town, *self.session.position[:2])
        return spot if spot is not None and (there > UNNAMED_S or self._way(spot) > TOWN_REACH * 2) else None

    def _way(self, place: Landmark) -> float:
        return math.hypot(place.spot.x - self.session.position[0], place.spot.y - self.session.position[1])

    def _meet(self, name: str, wait_s: float, off: Callable[[], bool], place: Landmark | None = None, town: str = "",
              heard: Callable[[], Landmark | None] | None = None, sells: bool = False, worth: int = 0) -> int | None:
        """:meth:`_wait_for`, and the store kept meanwhile is closed: the server lets nobody trade who sits in one."""
        self._kept = False
        try:
            return self._wait_for(name, wait_s, off, place, town, heard, sells, worth)
        finally:
            self._keep_store(False)

    def _keep_store(self, open_: bool) -> None:
        if self.store is not None and open_ != self._kept:
            self._kept = open_
            self.store(open_)

    def _wait_for(self, name: str, wait_s: float, off: Callable[[], bool], place: Landmark | None = None, town: str = "",
              heard: Callable[[], Landmark | None] | None = None, sells: bool = False, worth: int = 0) -> int | None:
        """
        Go to the place, wait for the player to be in sight, go next to them; their object id. ``off()``: nobody comes
        any more. 2026-12-26: two agreed to meet "in Dion" and waited 4,000 apart for a quarter of an hour.
        """
        s, heard = self.session, heard or (lambda: None)
        started = since = time.time()
        deadline, last = started + wait_s, started + max(wait_s, MEET_MOST_S)
        at, asks, asked_at, tries, bench_at = None, 0, 0.0, 0, started + STORE_AFTER_S

        def ask() -> None:
            """Where the partner is, a few times."""
            nonlocal asks, asked_at
            now = time.time()
            if (to is not None or town) and asks < ALONE_ASKS and now - since > ALONE_S and now - asked_at > ALONE_AGAIN_S:
                asks, asked_at = asks + 1, now
                mark = beside(*s.position[:2])
                self.say(name, self.rng.choice(ALONE).format(place=mark.beside) if mark else self.rng.choice(ALONE_NOWHERE))

        def met(named: Landmark | None) -> bool:
            """The work ends; it asks where the partner is without a pause: 2026-12-31 14 of 46 pieces of work ended so with nothing made."""
            ask()
            return off() or self._partner(name) is not None or heard() is not named or time.time() > min(deadline, last)

        while time.time() < min(deadline, last) and not off():
            oid = self._partner(name)
            if oid is not None:
                self._keep_store(False)
                if self._distance(oid) > TRADE_RANGE and self.walk is not None:
                    self._walk_up(oid)
                if oid in s.players and self._distance(oid) <= TRADE_RANGE * 2:  # they may have left meanwhile
                    return oid
                s.pump(0.5)
                continue
            now = time.time()
            to = self._place(place, heard(), town, sells, now - since) if self.go is not None else None
            if to is not None and to is not at:
                if self._way(to) > REACH and worth < TRIP_WORTH and to is not place:
                    self.say(name, self.rng.choice(NOT_THERE))
                    self._why = "too far"
                    return None
                self._keep_store(False)
                arrived = self.go(to.spot, lambda: off() or self._partner(name) is not None
                                  or not sells and heard() not in (None, to))
                tries += 1
                if arrived or tries >= WAY_TRIES:  # there, or no way: it waits where it got to
                    at, since, tries = to, time.time(), 0
                    place = to if sells else place
                    deadline = max(deadline, since + MEET_S)
                else:
                    s.pump(0.5)
                continue
            ask()
            work = None
            if now >= bench_at and now - since > STORE_AFTER_S:
                work, bench_at = self.bench(), now + BENCH_AGAIN_S
            if work is not None:
                # 2026-12-31: a crafter stood ten minutes for each of eight buyers who never came
                self._keep_store(False)
                if work(partial(met, heard())):
                    bench_at = 0.0
                    continue
                bench_at = time.time() + BENCH_AGAIN_S
            if sells and town and now - since > STORE_AFTER_S:  # 2026-12-27: two kept their stores shut for 7 and 8
                self._keep_store(True)  # minutes for one who did not come, and sent others away
            s.pump(0.5)
        return None

    def _beside(self, oid: int, reach: float) -> bool:
        return oid in self.session.players and self._distance(oid) <= reach

    def _follow(self, oid: int) -> None:
        """After the partner, who walked on (it fights, it has to go)."""
        if self.walk is not None and self._beside(oid, TRADE_RANGE * 10):
            self._walk_up(oid)

    def _walk_up(self, oid: int) -> None:
        s = self.session
        if not self.walk(*s.players[oid][:2], s.height_of(oid)):
            until = time.time() + NO_WAY_S
            # a pump ends with the first packet; the partner's own request ends the wait
            while time.time() < until and s.trade is None and getattr(self.social, "trade_asked_by", 0) != oid:
                s.pump(0.5)

    def _open(self, oid: int, deadline: float) -> bool:
        """
        The trade window with ``oid``: their request taken, or ours sent (again, until the deadline). 2026-12-26: one
        asked an empty spot for a trade for six minutes, another a player who sat in its store for ten.
        """
        s = self.session
        asked_at, asks, beside_at, self._why = 0.0, 0, time.time(), "no trade window"
        while time.time() < deadline:
            if s.trade is not None and s.trade.partner_id != oid:
                self.social.finish_trade(False, 5.0)  # a window left open with somebody else: nothing goes in there
                s.wait_until(lambda: s.trade is None, 2.0)
                continue
            if s.trade is not None:
                return True
            if self.social.trade_asked_by == oid:
                due = s.trade_request[1] + s.answers_in() if s.trade_request else 0.0
                s.wait_until(lambda: time.time() >= due or self.social.trade_asked_by != oid, 10.0)
                if self.social.trade_asked_by != oid:
                    continue
                self.social.answer_trade(True)
                continue
            if self._beside(oid, TRADE_RANGE):
                beside_at = time.time()
            elif time.time() - beside_at > GONE_S:
                self._why = "the partner is gone"
                return False
            else:
                self._follow(oid)
                s.pump(0.5)
                continue
            if time.time() - asked_at > (TOO_FAR_AGAIN_S if self.social.trade_refused == TOO_FAR else ASK_AGAIN_S):
                if asks >= ASKS:
                    self._why = "the partner does not answer"
                    return False
                asked_at, asks = time.time(), asks + 1
                if self.social.open_trade(oid):
                    return True
            s.pump(0.5)
        return s.trade is not None and s.trade.partner_id == oid

    # -- putting in --------------------------------------------------------

    def _stack(self, item_id: int) -> dict | None:
        """The plainest piece of it: nobody gives an enchanted one away by mistake."""
        return min((i for i in self.session.items_of(item_id) if not i.get("equipped")),
                   key=lambda i: int(i.get("enchant") or 0), default=None)

    def _put(self, give: dict[int, int]) -> bool:
        for item_id, count in give.items():
            if count <= 0:
                continue
            stack = self._stack(item_id)
            if stack is None or int(stack.get("count", 1)) < count:
                return False
            if not self.social.put_in_trade(stack["object_id"], count):
                return False
        return True

    def _held_back(self, give: dict[int, int]) -> dict[int, int]:
        """The sly side: less of the biggest stack (adena included)."""
        if not give:
            return give
        biggest = max(give, key=give.get)
        if give[biggest] < 4:
            return give
        held = dict(give)
        held[biggest] = give[biggest] - max(1, int(give[biggest] * self.rng.uniform(*HOLD_BACK)))
        return held

    # -- the deal ----------------------------------------------------------

    def run(self, player: str, give: dict[int, int], take: dict[int, int], wait_s: float = 120.0,
            spoke: Callable[[float], bool] | None = None, off: Callable[[], bool] | None = None,
            place: Landmark | None = None, town: str = "", heard: Callable[[], Landmark | None] | None = None) -> DealResult:
        """
        Give ``give`` (item id -> count; adena as item 57) for ``take`` with ``player``; ``spoke(since)``: whether the
        partner said something to the character since then (it looks at the window); ``off()``: it has called the deal off.
        ``place``: where they meet, in ``town``; ``heard()``: the place the partner has named last.
        """
        s = self.session
        give = {int(k): int(v) for k, v in give.items() if int(v) > 0}
        take = {int(k): int(v) for k, v in take.items() if int(v) > 0}
        for item_id, count in give.items():
            stack = self._stack(item_id)
            if stack is None or int(stack.get("count", 1)) < count:
                return self._end(player, give, take, DealResult("cancelled", note=f"not enough of {item_id}"))
        off = off or (lambda: False)
        self._why = ""
        oid = self._meet(player, wait_s, off, place, town, heard, ADENA in take, give.get(ADENA, 0) or take.get(ADENA, 0))
        if oid is None and off():
            return self._end(player, give, take, DealResult("called_off", note="agreed with somebody else"))
        if oid is None:
            return self._end(player, give, take, DealResult("no_partner", note=self._why or "not in sight"))
        deadline = time.time() + wait_s
        trick = self.rng.random() < self.trick_chance
        result = self._once(oid, player, self._held_back(give) if trick else give, give, take, deadline, trick, spoke)
        if result.note == PARTNER_CANCELLED and not trick:  # it may have forgotten something and ask again at once
            s.wait_until(lambda: s.trade is None, 5.0)
            result = self._once(oid, player, give, give, take, min(deadline, time.time() + AGAIN_S), False, spoke)
        if result.status == "short":  # a slip, perhaps: once more
            s.wait_until(lambda: s.trade is None, 5.0)
            result = self._once(oid, player, give, give, take, deadline, False, spoke)
        if result.status == "caught":  # cancelled to put in all: once more, honestly
            self.say(player, self.rng.choice(("ой, сорі, не все поклав", "сорі, забув докласти, зараз", "ой, перекину")))
            s.wait_until(lambda: s.trade is None, 5.0)
            again = self._once(oid, player, give, give, take, deadline, False, spoke)
            again.trick, again.caught = True, True
            result = again
        return self._end(player, give, take, result)

    def _once(self, oid: int, player: str, put: dict[int, int], give: dict[int, int], take: dict[int, int],
              deadline: float, trick: bool, spoke: Callable[[float], bool] | None) -> DealResult:
        s = self.session
        if not self._open(oid, deadline):
            return DealResult("no_partner", note=self._why)
        opened = time.time()
        deadline = max(deadline, opened + WINDOW_S)
        if not self._put(put):
            self.social.finish_trade(False, 5.0)
            return DealResult("cancelled", note="could not put the items in")
        patience = opened + self.rng.uniform(*TRICK_PATIENCE_S)
        pressed, told, short_since = False, False, 0.0
        while time.time() < deadline:
            if s.trade is None:  # ended: the trade result says how
                done = s.trade_result is not None and s.trade_result[1] >= opened and s.trade_result[0] == 1
                return DealResult("done" if done else "cancelled", trick=trick and put != give,
                                  note="" if done else PARTNER_CANCELLED)
            trade = s.trade  # a step or a click reads the server on: the partner may close the window meanwhile
            got = window(trade.other)
            short = missing(got, take)
            if trick and put != give and (spoke and spoke(opened) or time.time() > patience) and not trade.other_ok:
                self.social.finish_trade(False, 5.0)  # caught: start again with all
                return DealResult("caught", trick=True, caught=True)
            beside = self._beside(oid, OK_RANGE)
            if not beside:
                self._follow(oid)
                if s.trade is None:
                    continue
            if beside and not short and not pressed and (trade.other_ok or not trick or put == give):
                s.transact(packets.build_trade_done(True))  # looked into their side: all there
                pressed = True
            if short and trade.other_ok:
                # OK pressed on a short side: nobody can put anything in any more (the server), so it is cancelled;
                # once may be a slip, the second time it is a cheat
                short_since = short_since or time.time()
                if not told:
                    told = True
                    lacking = ", ".join(f"{n} {'адени' if i == ADENA else self.item_name(i)}" for i, n in short.items())
                    self.say(player, f"не вистачає {lacking}" + ("" if self._shorted.get(player) else ", перекинь трейд"))
                if time.time() - short_since > FIX_S:
                    self.social.finish_trade(False, 5.0)
                    self._shorted[player] = self._shorted.get(player, 0) + 1
                    status = "cheated" if self._shorted[player] > 1 else "short"
                    return DealResult(status, note=f"pressed OK short of {short}", got=got)
            s.pump(0.3)
        if s.trade is not None:
            self.social.finish_trade(False, 5.0)
        return DealResult("cancelled", note="time over")

    def _end(self, player: str, give: dict[int, int], take: dict[int, int], result: DealResult) -> DealResult:
        log.info("Deal with %s: %s", player, result.line())
        if self.log is not None:
            self.log.write("deal", player=player, give={str(k): v for k, v in give.items()},
                           take={str(k): v for k, v in take.items()}, **result.line())
        return result

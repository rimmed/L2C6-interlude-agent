"""
The shots of a character in a party: how fast they go, how long they last, and sharing them before they run out.

Counted from the character's own inventory only. Ten minutes before the end it asks in the party chat; an agent of the
party with enough of the same shots answers with a number and opens the existing deal window to window (``deal`` of the
mind) in the next quiet moment; the one who asked waits and takes the trade (``Mind._gift``). A player who gives some opens the trade as ever.
"""

from __future__ import annotations

import logging
import re
import time
from collections import deque
from typing import Callable

from .events import SOULSHOTS, SPIRITSHOTS

log = logging.getLogger(__name__)

SHOTS = (*SOULSHOTS, *SPIRITSHOTS)
#: looked at this often, over this long; a rate needs at least so much of it
SAMPLE_S, WINDOW_S, RATE_MIN_S = 10.0, 900.0, 120.0
#: asks this many minutes before the end, again only after so long
ASK_MIN, ASK_AGAIN_S = 10.0, 300.0
#: nobody gave any: each next request waits this much longer, and these are its words ({what}: read by :data:`ASK`)
ASK_LONGER = 3.0
ASK_WORDS = ("{what}, поділиться хтось?", "{what}, є в когось зайві?", "{what} лишилось, хто дасть трохи?",
             "{what}, підкиньте хтось", "в мене {what}, у вас як?")
#: a giver keeps enough for this many minutes and gives at least so many
KEEP_MIN, GIVE_MIN = 15.0, 100
#: with fewer than this it is out of them; who went for shots after its request brings some within so long
OUT, ERRAND_S = 50, 1800.0
#: several could give: each next one (by object id) speaks this much later; an offer or a request lasts so long
TURN_S, LASTS_S = 8.0, 90.0
#: item -> what players call it: "соски C", "спс C", "бспс C"
NAMES = {item: f"{word} {grade}" for word, items in (("соски", SOULSHOTS), ("спс", SPIRITSHOTS[:6]), ("бспс", SPIRITSHOTS[6:]))
         for item, grade in zip(items, ("NG", "D", "C", "B", "A", "S"))}
ITEMS = {name: item for item, name in NAMES.items()}
ASK = re.compile(r"((?:соски|спс|бспс) (?:NG|[DCBAS])) на \d+ хв")
OFFER = re.compile(r"^(\S+), тримай (\d+)\b")


class Supplies:
    """The shots of one character and the sharing in its party."""

    def __init__(self, play):
        self.play = play
        #: item -> (when, how many) of the last ``WINDOW_S``
        self._counts: dict[int, deque[tuple[float, int]]] = {}
        self._sampled_at = 0.0
        self._asked_at = -1e9
        self._asked_item = 0
        self._asks = 0
        self._heard_at = time.time()
        #: the request to answer: (who, item, when to speak)
        self._wanted: tuple[str, int, float] | None = None
        #: the deal agreed on: (player, give, take, until)
        self._deal: tuple[str, dict[int, int], dict[int, int], float] | None = None
        #: how many it had when it was promised some
        self._had = 0
        #: opens the deal of the mind: (player, give, take); set by the mind
        self.deal: Callable[[str, dict[int, int], dict[int, int]], None] | None = None
        #: shots brought for the others (:class:`~.errand.PartyErrand`) and the shots of the weapon in hand; set by the mind
        self.errand = None
        self.shot: Callable[[], int | None] = lambda: None

    def sample(self, now: float) -> None:
        if now - self._sampled_at < SAMPLE_S:
            return
        self._sampled_at = now
        for item in SHOTS:
            count = self.play.session.item_count(item)
            if not count and item not in self._counts:
                continue
            seen = self._counts.setdefault(item, deque())
            seen.append((now, count))
            while now - seen[0][0] > WINDOW_S:
                seen.popleft()

    def rate(self, item: int) -> float | None:
        """Pieces a minute over the last quarter of an hour (what came in does not count); ``None``: too early to say."""
        seen = self._counts.get(item) or ()
        if len(seen) < 2 or seen[-1][0] - seen[0][0] < RATE_MIN_S:
            return None
        rows = list(seen)
        used = sum(max(0, a[1] - b[1]) for a, b in zip(rows, rows[1:]))
        return used / ((rows[-1][0] - rows[0][0]) / 60.0)

    def minutes_left(self, item: int) -> float | None:
        """How long the shots last at that rate, ``None``: not known or none is used."""
        rate = self.rate(item)
        return self.play.session.item_count(item) / rate if rate else None

    def used(self) -> int | None:
        """The shots this character fights with: those that go the fastest."""
        rates = {i: r for i in self._counts if (r := self.rate(i))}
        return max(rates, key=rates.get) if rates else None

    def spare(self, item: int) -> int:
        """How many it can give away: half of what it does not need itself for a while. What it bought for them is not."""
        brought = self.errand.bought.get(item, 0) if self.errand is not None else 0
        left = self.play.session.item_count(item) - brought - KEEP_MIN * (self.rate(item) or 0.0)
        return max(0, int(left / 2) // 50 * 50)

    def _listen(self, now: float) -> None:
        play, s = self.play, self.play.session
        me = (getattr(getattr(s, "conn", None), "character_name", None) or "").lower()
        members = {(m.get("name") or "").lower(): oid for oid, m in play.members().items()}
        for line in list(getattr(s, "chat", ())):
            if line["time"] <= self._heard_at or line["own"] or line["channel"] != "party":
                continue
            self._heard_at = line["time"]
            who, text = str(line["name"]), str(line["text"])
            if who.lower() not in members:
                continue
            ask, offer = ASK.search(text), OFFER.match(text)
            if ask and self.spare(ITEMS[ask[1]]) >= GIVE_MIN:
                before = sum(oid < s.char.object_id for name, oid in members.items() if name != who.lower())
                self._wanted = (who, ITEMS[ask[1]], now + TURN_S * before)
            elif offer and self._wanted is not None and offer[1].lower() == self._wanted[0].lower():
                self._wanted = None  # another one gives
            elif offer and offer[1].lower() == me and self._deal is None and (item := self._awaited(now)):
                self._deal = (who, {}, {item: int(offer[2])}, now + LASTS_S)
                self._had = s.item_count(item)

    def _awaited(self, now: float) -> int:
        """What it asked the party for a moment ago, or before one of them went for shots; 0: nothing."""
        if self._asked_item and now - self._asked_at < LASTS_S:
            return self._asked_item
        item, at = self.errand.own if self.errand is not None else (0, 0.0)
        return item if now - at < ERRAND_S else 0

    def _brings(self, now: float) -> bool:
        """Hand over what it bought for one of the others who is near."""
        near = {m.get("name") or "" for oid, m in self.play.members().items() if oid in self.play.session.players}
        gift = self.errand.gift(near, now) if self.errand is not None else None
        if gift is None:
            return False
        who, item, count = gift
        self.play.say(f"{who}, тримай {count}")
        self._deal = (who, {item: count}, {}, now + LASTS_S)
        return True

    def share(self, now: float, quiet: bool) -> None:
        """Ask for shots, offer some, and with ``quiet`` (no fight) open the deal that was agreed on."""
        self.sample(now)
        play = self.play
        if self.deal is None or play.say is None or not play.members():
            return
        self._listen(now)
        if self._deal is not None:
            player, give, take, until = self._deal
            play.waiting.trade_until = until
            if not give:
                # it takes what the giver holds out: a trade of its own came after that and stood empty before both
                item, count = next(iter(take.items()))
                if now > until or play.session.item_count(item) >= self._had + count // 2:
                    self._deal, play.waiting.trade_until = None, 0.0
                return
            if quiet or now > until:
                self._deal, play.waiting.trade_until = None, 0.0
                if now <= until:
                    log.info("Shots with %s: gives %s, takes %s", player, give, take)
                    self.deal(player, give, take)
            return
        if self._wanted is not None and now >= self._wanted[2]:
            (who, item, _), self._wanted = self._wanted, None
            count = self.spare(item)
            if count >= GIVE_MIN:
                play.say(f"{who}, тримай {count}")
                self._deal = (who, {item: count}, {}, now + LASTS_S)
            return
        if quiet and self._brings(now):
            return
        item, held = self.used(), self.shot()
        left = self.minutes_left(item) if item else None
        if held and play.session.item_count(held) < OUT:  # nothing is used any more: the rate says nothing
            item, left = held, 0.0
        if left is not None and left >= 2 * ASK_MIN:
            self._asks = 0
        if left is not None and left < ASK_MIN and now - self._asked_at > ASK_AGAIN_S * ASK_LONGER ** max(self._asks - 1, 0):
            self._asked_at, self._asked_item = now, item
            if self.errand is not None:
                self.errand.own = item, now
            what = f"{NAMES[item]} на {max(int(left), 1)} хв"
            play.say(ASK_WORDS[self._asks % len(ASK_WORDS)].format(what=what))
            self._asks += 1

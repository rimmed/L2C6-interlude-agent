"""
Who gets what fell from a raid boss. The server gives each piece to one of the party by lot; then it goes by what was said
before the fight: who asked for a piece gets it from who holds it, as a gift or for a part of its price, by the character of
the holder, or hears nothing. Window to window, beside the boss, before the goodbyes.
"""

from __future__ import annotations

from dataclasses import dataclass

from .haggle import adena_text
from .raid_talk import RaidTalk
from .router import skeleton

ADENA = 57
#: who asked for something waits so long for a word after the kill, who holds something thinks so long, a handing over takes at most
WORD_S, THINKS_S, HANDS_S = 25.0, (4.0, 12.0), 75.0
#: a price asked of one of the party, as a share of what the piece is worth to who sells it
PART = (0.5, 0.85)
#: nobody pays more of its adena than this for a piece
PURSE = 0.7


@dataclass
class Handing:
    """One piece on its way: to (``gives``) or from ``player``."""

    player: str
    item: dict
    price: int
    gives: bool
    since: float
    #: the window is asked for; a price waits for the other one's word first
    agreed: bool = False


class RaidShare:
    """One party, one boss. ``finder``: the character, what it wants to say and do."""

    def __init__(self, finder, talk: RaidTalk):
        self.finder = finder
        self.talk = talk
        #: what the others said they would like to have: (who, line)
        self.asked: list[tuple[str, str]] = []
        #: what it asked for itself: {"id", "name", "worth"}
        self.own: dict | None = None
        self.hand: Handing | None = None
        self._killed = self._speaks_at = 0.0
        self._done: set[int] = set()

    # -- before the fight ---------------------------------------------------------------------------------------------------

    def hears(self, name: str, text: str, now: float) -> bool:
        """A line of the party: a wish, or words about what fell."""
        hand = self.hand
        if hand is not None and hand.gives and not hand.agreed and name == hand.player:
            if self.talk.refuses(text) or self.talk.too_dear(text):
                self.hand = None
                return True
            if self.talk.agrees(text) or self.talk.takes(text):
                self._opens(hand, now)
                return True
        if (gift := self.talk.hands(text)) is not None:
            return self._offered(name, text, *gift, now)
        if self.talk.wishes(text):
            self.asked = [(n, line) for n, line in self.asked if n != name or line != text][-20:] + [(name, text)]
            return True
        return False

    # -- after it -------------------------------------------------------------------------------------------------------------

    def busy(self, now: float, spoils: list[dict], members: set[str]) -> bool:
        """After the kill: ``True`` while there is something to hand over or a word to wait for."""
        if not self._killed:
            self._killed, self._speaks_at = now, now + self.finder.rng.uniform(*THINKS_S)
        if self.hand is not None:
            if now - self.hand.since < HANDS_S and self.hand.player in members:
                return True
            self.hand = None
        open_ = [(item, who) for item in spoils if (who := self._who(item, members))]
        if open_:
            if now < self._speaks_at:
                return True
            return self._offers(*open_[0], now)
        return (self.own is not None or self.finder.organizes and bool(self.asked)) and now - self._killed < WORD_S

    def _who(self, item: dict, members: set[str]) -> str:
        """Who asked for it, the one it likes best: nobody when it wears the piece itself."""
        if item["id"] in self._done or item.get("wears"):
            return ""
        name = skeleton(item["name"])
        asked = [n for n, line in self.asked if n in members and name in skeleton(line)]
        return max(asked, key=lambda n: (self.finder._attitude(n), -asked.index(n)), default="")

    def _offers(self, item: dict, to: str, now: float) -> bool:
        """It gives the piece, sells it, or keeps it and says nothing, as it is."""
        f = self.finder
        self._done.add(item["id"])
        kind = 0.45 * f.trait("agreeableness") + 0.35 * f.trait("honesty") + 0.2 * f.trait("teamplay") + 0.3 * f._attitude(to)
        drawn = f.rng.random()
        if drawn > kind + 0.45:
            return True  # the next piece in the next step
        worth = int(item.get("worth") or 0)
        price = 0 if drawn < kind or worth < 1000 else self._round(worth * f.rng.uniform(*PART))
        self.hand = hand = Handing(to, item, price, True, now)
        self._say("sells" if price else "gives", who=to, item=item["name"], price=adena_text(price) if price else "")
        if not price:
            self._opens(hand, now)
        return True

    @staticmethod
    def _round(price: float) -> int:
        """Two digits that count, as people name a price."""
        step = 10 ** max(len(str(int(price))) - 2, 0)
        return int(price // step * step)

    def _offered(self, name: str, text: str, to: str, price: int, now: float) -> bool:
        """Somebody gives a piece to somebody: to this one, when it is named and asked for that."""
        own, f = self.own, self.finder
        if own is None or skeleton(to) != skeleton(str(f._status.get("name") or "")) or skeleton(own["name"]) not in skeleton(text):
            return False
        if price > own["worth"] or price > PURSE * float(f._status.get("adena") or 0):
            self.own = None
            self._say("dear")
            return True
        self.hand = Handing(name, own, price, False, now)
        self._say("takes" if price else "thanks")
        self._opens(self.hand, now)
        return True

    def _opens(self, hand: Handing, now: float) -> None:
        hand.agreed, hand.since = True, now
        piece, adena = [{"item_id": hand.item["id"], "count": 1}], [{"item_id": ADENA, "count": hand.price}] if hand.price else []
        give, take = (piece, adena) if hand.gives else (adena, piece)
        f = self.finder
        f._out.append(f._command("deal", "what fell from the boss goes to who asked for it", ttl=HANDS_S, player=hand.player,
                                 give=give, take=take, wait_s=60))

    def dealt(self, player: str) -> None:
        """The trade window with somebody is closed, one way or another."""
        if self.hand is not None and self.hand.player == player:
            self.own = self.own if self.hand.gives else None
            self.hand = None

    def _say(self, key: str, **words) -> None:
        from .party_finder import Say  # noqa: PLC0415 (it imports this package)

        self.finder._out.append(Say("party", self.talk.say(key, **words), exact=True))


__all__ = ["Handing", "RaidShare"]

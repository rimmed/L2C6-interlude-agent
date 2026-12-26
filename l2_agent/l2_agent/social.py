"""What a character does with other players: parties, trades, gestures."""

from __future__ import annotations

import logging
import time

from l2_client import packets

from .journal import REFUSED, recorded
from .session import Session

log = logging.getLogger(__name__)

GREET, VICTORY, ADVANCE, NO, YES, BOW = 2, 3, 4, 5, 6, 7
#: the server gives an invited player 15 s to answer
ANSWER_S = 16.0
#: an invitation or a trade request older than this is gone
REQUEST_S = 14.0


class Social:
    """Parties, trades and gestures of one character."""

    def __init__(self, session: Session):
        self.session = session

    # -- party -----------------------------------------------------------

    @recorded("party_invite", lambda self, name, *a, **k: {"name": name})
    def invite(self, name: str, distribution: int = 0) -> bool:
        """Invite a player in the world to the party; whether it joined."""
        s, asked = self.session, time.time()
        s.send(packets.build_request_join_party(name, distribution))
        s.wait_until(lambda: s.party_answer is not None and s.party_answer[1] >= asked, ANSWER_S)
        if s.party_answer is None or s.party_answer[1] < asked:
            s.journal.hint(REFUSED, "no answer")
            return False
        if s.party_answer[0] != 1:
            s.journal.hint(REFUSED, "declined")
            return False
        return s.wait_until(lambda: s.party is not None and any(m["name"] == name for m in s.party.members.values()), 3.0)

    @property
    def invited_by(self) -> str | None:
        """The player whose invitation waits for an answer."""
        invite = self.session.party_invite
        return invite["name"] if invite and time.time() - invite["received"] < REQUEST_S else None

    @recorded("party_answer", lambda self, accept: {"name": self.invited_by, "accept": accept})
    def answer_invite(self, accept: bool) -> bool:
        s = self.session
        if self.invited_by is None:
            return False
        s.send(packets.build_answer_join_party(accept))
        s.party_invite = None
        return s.wait_until(lambda: s.party is not None, 4.0) if accept else True

    @recorded("party_leave", lambda self: {})
    def leave_party(self) -> bool:
        s = self.session
        s.send(packets.build_withdraw_party())
        return s.wait_until(lambda: s.party is None, 4.0)

    # -- trade -----------------------------------------------------------

    @property
    def trade_asked_by(self) -> int | None:
        """The player (object id) whose trade request waits for an answer."""
        request = self.session.trade_request
        return request[0] if request and time.time() - request[1] < REQUEST_S else None

    @recorded("trade_open", lambda self, object_id: {"with": object_id})
    def open_trade(self, object_id: int) -> bool:
        """
        Ask the player next to the character for a trade and wait for the window; a request of theirs ends the wait:
        both had asked at once, and each waited for the other's answer until both requests were gone (2026-12-25).
        """
        s = self.session
        if s.trade is not None:
            return s.trade.partner_id == object_id
        s.transact(packets.build_trade_request(object_id))
        s.wait_until(lambda: s.trade is not None or self.trade_asked_by == object_id, ANSWER_S)
        return s.trade is not None

    @recorded("trade_answer", lambda self, accept: {"with": self.trade_asked_by, "accept": accept})
    def answer_trade(self, accept: bool) -> bool:
        s = self.session
        if self.trade_asked_by is None:
            return False
        s.transact(packets.build_answer_trade_request(accept))
        s.trade_request = None
        return s.wait_until(lambda: s.trade is not None, 4.0) if accept else True

    @recorded("trade_add", lambda self, object_id, count: {"item": object_id, "count": count})
    def put_in_trade(self, object_id: int, count: int) -> bool:
        s = self.session
        if s.trade is None:
            return False
        s.transact(packets.build_add_trade_item(object_id, count))
        return s.wait_until(lambda: s.trade is None or any(i["object_id"] == object_id for i in s.trade.own), 4.0) \
            and s.trade is not None

    @recorded("trade_finish", lambda self, confirm=True, timeout=60.0: {"confirm": confirm})
    def finish_trade(self, confirm: bool = True, timeout: float = 60.0) -> bool:
        """Press OK (or Cancel) and wait for the other side; whether the trade ended that way."""
        s, asked = self.session, time.time()
        s.transact(packets.build_trade_done(confirm))
        s.wait_until(lambda: s.trade_result is not None and s.trade_result[1] >= asked, timeout)
        done = s.trade_result is not None and s.trade_result[1] >= asked
        return done and s.trade_result[0] == int(confirm)

    # -- gestures --------------------------------------------------------

    def gesture(self, action_id: int) -> None:
        """A social action: ``GREET``, ``VICTORY``, ``BOW``, ... (the server ignores it in a fight)."""
        self.session.send(packets.build_social_action(action_id))

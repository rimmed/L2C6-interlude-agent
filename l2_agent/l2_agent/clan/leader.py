"""
What the leader of a clan (and an officer with the right to invite) decides: whom to take and into which unit, which
rank a member gets, who is let go, and what the clan goes for next.

Like :class:`~.choice.ClanChoice` it has no game in it. The goal it names (:meth:`ClanLeader.goal`) is a step of the
:class:`~.desk.ClanDesk`; a language model may narrow the leader's choices with :meth:`ClanLeader.steer`.
"""

from __future__ import annotations

import os
import random

from l2_client import packets

from .charter import ACADEMY_BELOW, ClanCharter
from .leaning import ClanLeaning
from .memory import ClanMemory
from .state import ClanState, Privilege

P = Privilege
#: the ranks the leader keeps: what each may do. A new member starts at 5 (the server's choice), the academy is 9.
DEPUTY, OFFICER, TRUSTED, MEMBER, ACADEMY = 1, 2, 3, 5, 9
DOORS = P.HALL_OPEN_DOOR | P.CASTLE_OPEN_DOOR
RANK_PRIVILEGES = {
    DEPUTY: P.INVITE_MEMBER | P.ASSIGN_TITLE | P.ACCESS_WAREHOUSE | P.REMOVE_MEMBER | P.DISMISS_MENTEE | DOORS
    | P.HALL_FUNCTIONS | P.HALL_BANISH | P.CASTLE_FUNCTIONS,
    OFFICER: P.INVITE_MEMBER | P.ASSIGN_TITLE | P.ACCESS_WAREHOUSE | DOORS | P.HALL_FUNCTIONS,
    TRUSTED: P.INVITE_MEMBER | P.ACCESS_WAREHOUSE | DOORS,
    MEMBER: P.ACCESS_WAREHOUSE | DOORS,
    ACADEMY: DOORS,
}
#: the length of a clan's "day" in seconds: ``L2_CLAN_DAY_S`` shortens it for a test run (the ranks a leader gives by
#: itself and the patience with members that are gone take days of play otherwise)
DAY_S = float(os.environ.get("L2_CLAN_DAY_S") or 86400.0)
#: days in the clan and the leader's attitude that make a trusted member, an officer, the deputy
TRUSTED_AFTER_S, OFFICER_AFTER_S = 2 * DAY_S, 7 * DAY_S
TRUSTED_FROM, OFFICER_FROM, DEPUTY_FROM = 0.1, 0.3, 0.5
#: a member not seen for this many days is let go by a typical leader (a patient one waits twice as long)
GONE_DAYS = 10.0
#: an attitude this bad gets a member expelled, and one this bad keeps a candidate out
EXPELS_BELOW, REFUSES_BELOW = -0.5, -0.2


class ClanLeader:
    """The decisions of one player for its clan."""

    def __init__(self, leaning: ClanLeaning, memory: ClanMemory, charter: ClanCharter | None = None,
                 rng: random.Random | None = None):
        self.leaning = leaning
        self.memory = memory
        self.charter = charter or ClanCharter.load(memory.charter)
        self.rng = rng or random.Random()
        #: what a planner asked for: {recruit: bool, min_level: int, goal: str}
        self.steered: dict = {}

    def steer(self, **wishes) -> None:
        """Take a planner's wishes: ``recruit`` on or off, another ``min_level``, the ``goal`` to go for first."""
        if "min_level" in wishes:
            self.charter.min_level = max(1, min(80, int(wishes.pop("min_level"))))
            self.memory.charter = self.charter.dump()
        self.steered.update(wishes)

    @property
    def recruits(self) -> bool:
        """It takes people now: wished so, and the server lets the clan (not for a day after an expulsion)."""
        return bool(self.steered.get("recruit", True)) and self.memory.takes_new()

    def unit_for(self, state: ClanState, level: int | None, attitude: float) -> int | None:
        """The unit a candidate goes into, ``None``: not taken."""
        if attitude <= REFUSES_BELOW:
            return None
        academy_open = packets.PLEDGE_ACADEMY in state.units and state.room(packets.PLEDGE_ACADEMY) > 0
        if level is not None and level < self.charter.main_from(academy_open) and attitude < 0.3:
            # too low for the clan itself: the academy, when there is one and the candidate is young enough
            return packets.PLEDGE_ACADEMY if academy_open and self.charter.academy and level < ACADEMY_BELOW else None
        if state.room() > 0:
            return packets.PLEDGE_MAIN
        for unit in (*packets.PLEDGE_ROYAL_GUARDS, *packets.PLEDGE_KNIGHTS):
            if state.room(unit) > 0:
                return unit
        return None

    def rank_for(self, joined_at: float, attitude: float, now: float, academy: bool = False,
                 deputy_free: bool = False) -> int:
        """The rank a member has earned by its time in the clan and what the leader thinks of it."""
        if academy:
            return ACADEMY
        time_in = now - joined_at
        if deputy_free and time_in >= OFFICER_AFTER_S and attitude >= DEPUTY_FROM:
            return DEPUTY
        if time_in >= OFFICER_AFTER_S and attitude >= OFFICER_FROM:
            return OFFICER
        if time_in >= TRUSTED_AFTER_S and attitude >= TRUSTED_FROM:
            return TRUSTED
        return MEMBER

    def expels(self, state: ClanState, attitudes: dict[str, float], now: float, own: str) -> list[tuple[str, str]]:
        """Members to let go now: (name, why), ``gone`` for long or ``quarrel``."""
        patience = GONE_DAYS * DAY_S * (0.5 + self.leaning.loyalty)
        out = []
        for member in state.members.values():
            if member.name == own:
                continue
            if attitudes.get(member.name, 0.0) <= EXPELS_BELOW:
                out.append((member.name, "quarrel"))
                continue
            seen = self.memory.members_seen.get(member.name)
            if not member.online and seen is not None and now - seen > patience:
                out.append((member.name, "gone"))
        return out

    def goal(self, state: ClanState, missing: dict, privileges_set: bool) -> str:
        """
        The step of the clan's desk the leader takes next. ``missing``: what the next level still needs
        (:meth:`office.ClanOffice.missing`), empty when the level can be raised now.
        """
        wished = self.steered.get("goal")
        if not privileges_set:
            return "ranks"
        if wished in ("level_up", "academy", "skills", "hall", "recruit"):
            return wished
        if state.level < 8 and not missing:
            return "level_up"
        if state.level >= 5 and self.charter.academy and packets.PLEDGE_ACADEMY not in state.units:
            return "academy"
        if set(missing) == {"members"} or (state.room() > 0 and self.recruits):
            return "recruit"
        if state.level >= 2 and self.charter.wants_hall and not state.hall_id:
            return "hall"
        if state.level >= 5 and state.reputation > 0:
            return "skills"
        return "save"

    def brief(self, state: ClanState, missing: dict) -> dict:
        """The clan for a planner: where it stands and what its leader thinks."""
        return {**state.summary(), "kind": self.charter.kind, "min_level": self.charter.min_level,
                "room": state.room(), "next_level_needs": missing, "recruits": self.recruits}

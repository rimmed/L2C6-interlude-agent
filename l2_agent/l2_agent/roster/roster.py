"""The characters of one player (``roster/<agent>.json``): what each was made for, how far it is to come, whether it is there."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field

from ..newcomer import Newcomer
from ..profession import PROFESSIONS
from ..session import SessionConfig
from ..store import AgentStore, CharacterStore, Store
from .book import SESSION_H
from .remedy import BEHIND, LAST_LEVEL, MEMBERS, Situation, Wanted, professions_of

log = logging.getLogger(__name__)

#: nobody plays more characters than this; a player's own time holds it back long before
MOST = 5
#: a character still to be raised that was not played for so many sessions is given up
GIVEN_UP = 12
#: a helper so many levels behind the main character is raised again
TOO_FAR = 8
#: a character made for the fun of it that had so much of the main one's time since becomes the main one
LIKED_MORE = 1.0
#: what the crafters of 2026-12-28 raised had these letters behind the account: they stay with their players
OLD_ONES = {"h": "healer", "s": "crafter"}


@dataclass
class Member:
    """One character beside the first."""

    account: str
    #: of :data:`~.remedy.MEMBERS`
    kind: str
    needs: list[str] = field(default_factory=list)
    #: the level it is raised to
    goal: int = 20
    #: the first classes that do -> the player's liking, until the character is made
    professions: dict[int, float] = field(default_factory=dict)
    made: float = 0.0
    grown: bool = False
    given_up: bool = False
    #: hours played with it, those the main one had meanwhile, and the sessions since it was played last
    hours: float = 0.0
    mains: float = 0.0
    idle: int = 0

    @property
    def raising(self) -> bool:
        return not self.grown and not self.given_up


class Roster:
    """``first``: the login of the character the player began with."""

    def __init__(self, agent: str, persona, first: SessionConfig, store: Store, clock=time.time):
        self.agent = agent
        self.persona = persona
        self.first = first
        self.store = store
        self.clock = clock
        self.record = AgentStore(store, agent).roster
        #: the account it plays most
        self.main = first.account
        self.members: list[Member] = []
        self._logins: dict[str, SessionConfig] = {first.account: first}
        self._load()

    # -- kept between runs ---------------------------------------------------------------------------------------------

    def _load(self) -> None:
        try:
            kept = self.record.load()
            if kept is None:
                self._find_old_ones()
                return
            self.members = [Member(**{**m, "professions": {int(c): float(v) for c, v in m["professions"].items()}})
                            for m in kept["members"] if m["kind"] in MEMBERS]
            if any(m.account == kept["main"] for m in self.members):
                self.main = kept["main"]
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            # the accounts are in the newcomer's files: nothing is lost but what they were for
            log.warning("%s: damaged, %s plays its first character alone", self.record, self.agent)

    def _find_old_ones(self) -> None:
        """The characters it had before there was a roster."""
        for letter, kind in OLD_ONES.items():
            account = f"{self.first.account}{letter}"
            if CharacterStore(self.store, account).state.exists():
                self.members.append(Member(account, kind, made=self.clock()))

    def save(self) -> None:
        self.record.commit({"main": self.main, "members": [asdict(m) for m in self.members]})

    # -- who there is ----------------------------------------------------------------------------------------------------

    def member(self, account: str) -> Member | None:
        return next((m for m in self.members if m.account == account), None)

    @property
    def raising(self) -> Member | None:
        """The one being raised: a player raises one at a time."""
        return next((m for m in self.members if m.raising and m.account != self.main), None)

    @property
    def others(self) -> list[str]:
        """The accounts beside the main one that it still plays."""
        accounts = [self.first.account, *(m.account for m in self.members if not m.given_up)]
        return [a for a in accounts if a != self.main]

    def login(self, account: str) -> SessionConfig:
        """Of any of them; the player makes the account and the character at the first login."""
        if account not in self._logins:
            member = self.member(account)
            if member.professions or Newcomer.known(account, self.store):
                self._logins[account] = Newcomer(account, self.persona, self.store, member.professions).join(self.first)
            else:  # raised before players made their accounts by themselves
                from dataclasses import replace  # noqa: PLC0415

                self._logins[account] = replace(self.first, account=account, password=f"{account}pw", char_slot=0,
                                                create=None, newcomer=None)
        return self._logins[account]

    def status(self, account: str) -> dict:
        """What the character wrote of itself last."""
        try:
            return CharacterStore(self.store, account).status.load() or {}
        except (OSError, ValueError):
            return {}

    def situation(self, knows_crafter: bool = False) -> Situation:
        now = self.status(self.main)
        return Situation(int(now.get("level") or 1), int(now.get("class_id") or 0), knows_crafter, len(self.others),
                         frozenset(m.kind for m in self.members if not m.given_up and m.account != self.main))

    # -- what changes ----------------------------------------------------------------------------------------------------

    def add(self, wanted: Wanted) -> Member | None:
        """Make room for one more; the character itself is made at its first login."""
        if self.raising is not None or len(self.others) + 1 >= MOST:
            return None
        number = 2
        while self.member(f"{self.first.account}_{number}") is not None:
            number += 1
        professions = professions_of(wanted.kind, self.persona, int(self.status(self.main).get("class_id") or 0))
        member = Member(f"{self.first.account}_{number}", wanted.kind.name, list(wanted.needs), wanted.level, professions,
                        self.clock())
        self.members.append(member)
        self.save()
        log.info("%s raises a %s to level %d for its %s: worth %.0f hours more than it costs", self.agent, member.kind,
                 member.goal, ", ".join(member.needs), wanted.gain)
        return member

    def reconsider(self, character: Callable[[Situation], Wanted | None], knows_crafter: bool = False) -> None:
        """The one it has in mind but has not made yet: does it still pay? ``character``: what it would raise now."""
        member = self.raising
        if member is None or member.hours or self.status(member.account) or Newcomer.known(member.account, self.store):
            return
        self.members.remove(member)
        wanted = character(self.situation(knows_crafter))
        if wanted is not None and wanted.kind.name == member.kind:
            member.goal, member.needs = wanted.level, list(wanted.needs)
            self.members.append(member)
        else:
            log.info("%s has thought better of raising a %s", self.agent, member.kind)
        self.save()

    def look(self) -> None:
        """How the members have come on."""
        level = int(self.status(self.main).get("level") or 0)
        for m in self.members:
            now = self.status(m.account)
            has = int(now.get("level") or 0)
            if not has and m.grown:
                continue  # nothing is known of it: no reason to raise it again
            if MEMBERS[m.kind].window and m.grown and min(level, LAST_LEVEL + BEHIND) - has > TOO_FAR:
                m.grown, m.goal, m.idle = False, min(level - BEHIND, LAST_LEVEL), 0
                log.info("%s has outgrown %s: on to level %d", self.main, m.account, m.goal)
            if m.raising and has >= m.goal and _has_class(int(now.get("class_id") or 0)):
                m.grown = True
                log.info("%s is raised: a %s of level %d", m.account, m.kind, has)
            elif m.raising and m.idle >= GIVEN_UP:
                m.given_up = True
                log.info("%s gives up %s", self.agent, m.account)

    def played(self, account: str, hours: float) -> None:
        """A session is over."""
        for m in self.members:
            if m.account == account:
                m.hours, m.idle, m.given_up = m.hours + hours, 0, False
            elif hours >= SESSION_H:
                m.idle += 1
                m.mains += hours if account == self.main else 0.0
        self.look()
        member = self.member(account)
        if member is not None and member.kind == "fresh" and member.grown and member.hours >= LIKED_MORE * member.mains:
            log.info("%s likes %s better than %s: it is the main one now", self.agent, account, self.main)
            self.main = account
        self.save()


def _has_class(class_id: int) -> bool:
    """It has changed its class at least once."""
    return class_id not in {p.base for p in PROFESSIONS.values()}

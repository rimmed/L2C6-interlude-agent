"""
What a party is gathered for (:class:`Outing`). The search for people is the same whatever they come together for: ads,
whispers, invitations, "всі готові?" (:class:`~.party_finder.PartyFinder`). What differs is asked of the outing: whom it
takes and how many, what the ad says, when they set out, what they do there and when it is over.

    PartyFinder  ->  Outing  <-  HuntOuting    monsters of their level, on from place to place (the usual party)
                             <-  ClanOuting    a hunt of the clan's quest, its people named by the leader

A kind of outing is one object for the agent's whole life; :attr:`PartyFinder.outing` is the one under way. To add a kind:
a class here or beside it, and its place in ``PartyFinder.outings``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ..clan.ambition import GROUNDS
from ..clan.muster import FULL, MUSTER
from ..clan.recruit import read_second
from .ads import Ad

ALONE, SEEKING, GATHERING, PLAYING = "alone", "seeking", "gathering", "playing"
#: levels apart at most (the server cuts the experience from 10 on)
SPREAD = 5
#: members a leader looks for, itself included
SIZES = (3, 4, 5)
#: after so long without luck the leader takes any role
ANYBODY_S = 600.0
#: a party short of its size leaves after so long with three, after this with two
GATHER_S, GATHER_LONG_S = 300.0, 420.0
#: a command (a journey, a shopping trip) not heard of for so long is given up
COMMAND_S = 1500.0
#: the clan's party (l2_agent.clan.muster): the invitations go out one after the other so far apart, and those who did not
#: come are not waited for longer than CLAN_GATHER_S; a gathering without luck begins anew after CLAN_AGAIN_S
CLAN_NEXT_S, CLAN_GATHER_S, CLAN_AGAIN_S = 6.0, 180.0, 150.0
#: the leader calls it back to the town so often; so many deaths for each member of late and it gives up
REGROUPS, CLAN_DEATHS = 3, 2
#: a party that has not set out after so long is given up by whoever waits in it
CANCEL_S = 1200.0
#: ... and its way takes so long at most (the meeting at the exit and Rally.march)
CLAN_WAY_S = 3300.0


@dataclass(frozen=True)
class Requirement:
    """What a member must have beside level and role. The leader asks in a whisper and believes what it is told."""

    name: str
    #: the question, one of several
    question: tuple[str, ...]
    #: the answer: enough, too little, or ``None``: no answer to this
    reads: Callable[[str], bool | None]
    #: what who has too little is told
    refusal: tuple[str, ...]


class Outing:
    """One kind of purpose; the methods tell about the outing under way, or (the first ones) whether to begin one."""

    #: of an ad (:attr:`~.ads.Ad.goal`): "" is the usual hunt
    kind = ""
    #: whoever answers the ad is taken, and ads go out; else only those it has named itself
    strangers = True
    #: a party of two goes over to another one that gathers
    merges = True
    #: it goes from place to place, shops when something runs out, leaves what is too hard
    roams = True
    #: it has an end of its own: nobody leaves it for the evening's or its class' sake
    own_end = False
    #: a command of it may take so long; its most members
    way_s, most = COMMAND_S, SIZES[-1]
    #: so many it has room for at the least once another party has joined it
    united = 0
    #: whoever waits in a party for the others gives it up after so long
    waits_s = CANCEL_S
    #: how what falls is shared (:data:`.party_contract.LOOT`), told with the invitation; ``None``: as the character is used to
    loot: int | None = None

    def __init__(self, finder):
        self.finder = finder

    @property
    def status(self) -> dict:
        return self.finder._status

    @property
    def leads(self) -> bool:
        return self.status.get("party_leader") == "me"

    # -- before it begins ---------------------------------------------------------------------------------------------------

    def begins(self, now: float) -> bool:
        """Asked while the agent has no party; ``True``: the outing began or keeps it busy this turn."""
        return False

    def is_ours(self) -> bool:
        """Asked when a party has formed: whether it is for this."""
        return False

    def reads(self, name: str, text: str, ad: Ad | None, now: float) -> Ad | None:
        """The ad as this outing understands the line; ``ad``: what the reader made of it."""
        return ad

    def joins(self, ad: Ad, now: float) -> bool:
        """Whether the agent would go along with who wrote an ad of this kind."""
        return True

    def heard(self, channel: str, name: str, text: str, now: float) -> bool:
        """Any line of the chat; ``True``: it was for this outing alone."""
        return False

    def answer(self, name: str, text: str) -> str | None:
        """A whisper that asks what the agent has for such an outing (:class:`Requirement`): its answer."""
        return None

    def offered(self, name: str, text: str, now: float) -> bool | None:
        """A player offers a place in its party for this; whether the agent goes along, ``None``: it is not for this."""
        return None

    def expects(self, inviter: str, now: float) -> bool:
        """Whether an invitation of this one was agreed on for it."""
        return False

    def tempts(self, now: float) -> bool:
        """Asked while the agent hunts with a party; ``True``: it has left that party for this."""
        return False

    def proposes(self, name: str, text: str, now: float) -> bool:
        """A line of the chat of a party that came for something else; ``True``: from now on it is for this."""
        return False

    # -- while it gathers ---------------------------------------------------------------------------------------------------

    @property
    def title(self) -> str:
        """Where to, in the words of the chat."""
        return self.finder.place or "поля"

    def ask(self, ad: Ad) -> str | None:
        """What it writes to who gathers, ``None``: as for any party."""
        return None

    def offer(self) -> str | None:
        """What it writes to who looks for a party, ``None``: as for any."""
        return None

    def call(self) -> str:
        """The leader's word to set out."""
        return self.finder.talk_words.say("go", place=self.finder.place)

    def levels(self) -> tuple[int, int]:
        level = self.finder._level
        return max(level - SPREAD, 1), level + SPREAD

    def takes(self, level: int) -> bool:
        low, high = self.levels()
        return low <= level <= high

    def seat(self, role: str) -> bool:
        """Whether one more of this role may come, with the places kept for those it cannot do without."""
        return True

    def unites(self, size: int) -> bool:
        """Whether a party of so many, after a while without more, asks another one that gathers for the same to take it."""
        return self.merges and size == 2

    def goes_over(self, leader: str, now: float) -> None:
        """The party is about to become a part of that of ``leader``."""

    def recruits(self) -> bool:
        """Whether others may still come to the party, now that it is where it is."""
        return True

    def asks(self) -> Requirement | None:
        """What a member must have; asked before it is invited."""
        return None

    def wanted(self, now: float) -> list[str]:
        """The roles it looks for now, the most needed first."""
        return []

    def line(self, wanted: list[str], now: float) -> str | None:
        """The ad for them, ``None``: not now."""
        return None

    def declined(self, name: str, now: float) -> None:
        """One invited did not take it."""

    def gathers(self, members: set[str], now: float) -> bool:
        """Every turn of the leader while it gathers; ``True``: it has taken care of this turn."""
        return False

    def waits(self, now: float) -> bool:
        """Every turn of a member while the leader gathers; ``True``: it has taken care of this turn."""
        return False

    def away(self) -> bool:
        """It waits for the others at the goal, not in a town."""
        return False

    def done(self, trip, ok: bool, note: str, now: float) -> None:
        """A command this outing gave itself (``PartyFinder.trip.owner``) is over."""

    def full(self, size: int, waited: float) -> bool:
        """Whether they ask for the last time who is ready."""
        return size >= self.finder.size

    # -- on the way and there -------------------------------------------------------------------------------------------------

    def way(self) -> dict:
        """More arguments of the journey."""
        return {}

    def arrived(self, ok: bool, note: str, now: float) -> bool:
        """The journey is over; ``True``: what comes next is done."""
        return False

    def plays(self, members: set[str], now: float) -> bool:
        """Every turn of a party that is on its way or there; ``True``: it has taken care of this turn."""
        return False

    def goes_first(self, now: float) -> bool:
        """The same once nobody has to be fetched or waited for."""
        return False

    def moves(self, why: str, now: float) -> bool | None:
        """The place is no good (``why``); ``None``: on to another one, as a hunt does."""
        return None

    def told(self, name: str, text: str, now: float) -> bool:
        """A line of the party's chat; ``True``: it was for this outing."""
        return False

    # -- its end --------------------------------------------------------------------------------------------------------------

    def still(self) -> bool:
        """Whether the party (still) goes for it."""
        return True

    def closes(self, now: float) -> bool:
        """It is not :meth:`still`: home and goodbye; ``True``: it has taken care of this turn."""
        return False

    def ended(self, now: float) -> None:
        """The agent is out of the party."""


class HuntOuting(Outing):
    """Monsters of their level."""

    def wanted(self, now: float) -> list[str]:
        f = self.finder
        contract = f.contract if self.status.get("party") else type(f.contract)(roles={"me": f._role})
        wanted = contract.wants(f.size)
        if wanted and now - f.since > ANYBODY_S and "dps" not in wanted:
            wanted = [*wanted[:1], "dps", *wanted[1:]]  # no luck with these alone
        return wanted

    def line(self, wanted: list[str], now: float) -> str | None:
        return self.finder.gather_line(self.status, wanted, self.finder.place, now)

    def full(self, size: int, waited: float) -> bool:
        return size >= self.finder.size or waited > GATHER_S and size >= 3 or waited > GATHER_LONG_S


class ClanOuting(Outing):
    """A hunt of the clan's quest: the first party is the clan leader's, a second another's."""

    strangers = merges = roams = False
    own_end = True
    way_s, most = CLAN_WAY_S, FULL

    def __init__(self, finder):
        super().__init__(finder)
        #: when it was gathered last, whom the clan's leader told this one to gather, how often all were called back to the town
        self.at, self.second, self.regroups = 0.0, [], 0
        #: who did not take the invitation and has got a second one
        self.asked_twice: set[str] = set()
        #: whether it has gone to the town at the end of the hunt
        self.homeward = False

    @property
    def me(self) -> dict:
        return self.status.get("clan_self") or {}

    @property
    def muster(self) -> dict:
        return (self.me.get("quest") or {}).get("muster") or {}

    def heard(self, channel: str, name: str, text: str, now: float) -> bool:
        if channel != "clan" or (second := read_second(text)) is None:
            return False
        if second[0] == self.status.get("name") and name == (self.status.get("clan") or {}).get("leader"):
            self.second = second[1]
        return True

    def called(self) -> list[str]:
        """Whom it is to invite."""
        if self.me.get("leader"):
            return list(self.muster["parties"][0][1:]) if self.muster.get("go") and self.muster.get("parties") else []
        if (self.me.get("errand") or {}).get("part") != MUSTER:
            self.second = []
        return self.second

    def begins(self, now: float) -> bool:
        """All of them stand here and have said that they come: no talk, one invitation after the other."""
        names, f = self.called(), self.finder
        if not names:
            return False
        f._mode("free", now)
        if now - self.at < CLAN_AGAIN_S:
            return True
        part = self.muster.get("part")
        if part is None:  # a second party: the leader's call named the monster
            from ..clan.ambition import part_of  # noqa: PLC0415

            part = part_of(int((self.me.get("errand") or {}).get("monster") or 0))
        f.talk, f.expected, f.state, f.since = None, ("", 0.0), SEEKING, now
        f.organizes, f.outing, self.at, self.regroups = True, self, now, 0
        f.size, f.place, f.place_level = len(names) + 1, GROUNDS[part].name, f._level
        f.promised = {name: now + i * CLAN_NEXT_S for i, name in enumerate(names)}
        self.asked_twice = set()
        return True

    def is_ours(self) -> bool:
        if self.me.get("leader"):
            ours = bool(self.muster.get("go"))
        else:
            errand, leader = self.me.get("errand") or {}, self.status.get("party_leader")
            ours = errand.get("part") == MUSTER and (
                leader == "me" and self.finder.outing is self or leader in (errand.get("mates") or ()))
        return ours

    still = is_ours

    def place(self) -> str:
        """Where the quest is played, for a leader that did not gather the party itself."""
        part = self.muster.get("part")
        return GROUNDS[part].name if part else ""

    def declined(self, name: str, now: float) -> None:
        f = self.finder
        if name not in self.asked_twice:
            self.asked_twice.add(name)
            f.promised[name] = now + CLAN_NEXT_S  # it stands at the muster and has missed the window
        elif f.state in (SEEKING, GATHERING):
            f.size -= 1  # it does not come: its place is free

    def gathers(self, members: set[str], now: float) -> bool:
        f = self.finder
        # who came to the muster after the party was made up: along with it while there is room and it stands in the town
        for name in self.muster.get("late") or ():
            if name not in members and name not in f.promised and name not in self.asked_twice and f.size < FULL:
                f.size += 1  # the places of those who were called first are theirs
                self.asked_twice.add(name)
                f.promised[name] = now
        if self.full(len(members) + 1, now - f.since) and f.contract.missing():  # who was to heal or to go first did not come
            f._goodbye("farewell_wait", "no tank or no healer for the clan's hunt", now)
            return True
        return False

    def full(self, size: int, waited: float) -> bool:
        return size >= self.finder.size or waited > CLAN_GATHER_S

    def regroup(self, now: float) -> None:
        """The leader does not get to its party alone, or stands with too few: all back to the town and on together."""
        f = self.finder
        self.regroups += 1
        if self.regroups > REGROUPS:
            f._goodbye("farewell_wait", "the clan's party does not come together", now)
            return
        f.state = PLAYING
        f.party_says("regroup")
        f._prepare(now, "return")

    def told(self, name: str, text: str, now: float) -> bool:
        f = self.finder
        if f.state != PLAYING or not f.talk_words.regroups(text):
            return False
        if (self.status.get("supplies") or {}).get("in_town"):
            f._prepare(now, "return")
        else:
            f._start("town", now, "the party meets in the town", "regroup")
        return True

    def way(self) -> dict:
        part = next((part for part, ground in GROUNDS.items() if ground.name == self.finder.place), "")
        return {"part": part} if part else {}

    def arrived(self, ok: bool, note: str, now: float) -> bool:
        if not ok and self.leads:  # it is nothing for one alone: the leader fetches all, a member tries again
            self.regroup(now)
        return not ok

    def plays(self, members: set[str], now: float) -> bool:
        f = self.finder
        if not self.leads:
            return False
        if self.muster.get("keeper"):
            f._start("clan", now, "the gravekeeper and its coffer are the leader's", step="quest")
            return True
        if f.life.fallen(now) >= CLAN_DEATHS * (len(members) + 1):
            f._goodbye("farewell_deaths", "too many deaths at the clan's hunt", now)
            return True
        return f._back_to_place(now)

    def goes_first(self, now: float) -> bool:
        f = self.finder
        if self.leads or f.contract.puller != self.status.get("name") or not f.life.empty(self.status, now):
            return False
        f.life.moved_on(now)
        f._travel(now)  # it goes first: to the next camp
        return True

    def moves(self, why: str, now: float) -> bool:
        """To the next camp of the same monsters, the others behind it; or together from the town again."""
        f = self.finder
        if why == "empty":
            if f.contract.puller != self.status.get("name"):
                return False  # who goes first looks for it (:meth:`goes_first`)
            f._travel(now)
        else:
            f._calls = 0
            self.regroup(now)
        return True

    def closes(self, now: float) -> bool:
        """
        They stand among the monsters: a scroll to the town first, then the party parts. 2026-12-28: it parted in the
        giants' camp, and half a minute later the leader and the tank were dead there.
        """
        f = self.finder
        if f.trip is not None and f.trip.what == "home":
            return True
        if not self.homeward and (self.status.get("supplies") or {}).get("in_town") is False:
            self.homeward = True
            f._start("town", now, "the clan's hunt is done: to the town, then the party parts", "home")
            return True
        f._goodbye("clan_done", "the clan's hunt is done", now)
        return True

    def ended(self, now: float) -> None:
        self.homeward = False


__all__ = ["ClanOuting", "HuntOuting", "Outing", "Requirement"]

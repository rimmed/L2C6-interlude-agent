"""
What a player remembers of its needs from one session to the next (``needs/<agent>.json``): what each of them cost of late,
what it does about it, and how often that has helped. Old experience fades, so a market that has come to life is tried again.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field

from ..store import Record
from .need import KINDS, MATERIALS, Need

log = logging.getLogger(__name__)

#: hours of play after which what a need cost weighs half
HALF_H = 12.0
#: so few hours are taken for this many: the first hour says little
KNOWS_H = 3.0
#: a need under this many hours of ten is not felt
FELT = 0.3
#: a session shorter than this goes on in the next one (a new login, a crash)
SESSION_H = 0.5
#: a remedy helped when the session lost no more than this part of what it lost before
HELPED = 0.5
#: how much of the experience with a remedy is left after each session it is not tried in
FADES = 0.93
#: what was learned of the remedies by another measure is not read: before 2, a remedy taken up in the middle of a session was
#: blamed for all of it (the night to 2027-01-01: 260 tries, none had helped)
#: before 3, the goods of a crafter were missed as long as it planned anything, so nothing could help (46 tries, none had):
#: of an older book only that need is forgotten
JUDGED, GOODS_JUDGED = 3, 2


@dataclass
class Trouble:
    """One need as the file keeps it."""

    #: hours lost, all that fades and those of this session
    lost: float = 0.0
    now: float = 0.0
    sessions: int = 0
    #: what the player does about it, and what the need cost when it took that up
    remedy: str = ""
    before: float = 0.0
    #: what it had cost in this session, and the session's hours, when the player took that up: only what came after counts
    lost_before: float = 0.0
    from_h: float = 0.0


@dataclass
class Tries:
    """How often a remedy was tried and helped; both fade."""

    tries: float = 0.0
    helped: float = 0.0


@dataclass
class NeedBook:
    """The needs of one player, felt with the character it plays most."""

    record: Record | None = None
    hours: float = 0.0
    session: float = 0.0
    troubles: dict[str, Trouble] = field(default_factory=dict)
    #: "<need>/<remedy>" -> what came of it
    known: dict[str, Tries] = field(default_factory=dict)

    @classmethod
    def load(cls, record: Record) -> "NeedBook":
        try:
            kept = record.load()
            if kept is None:
                return cls(record)
            judged = kept.get("judged") or 0
            kinds = KINDS if judged >= JUDGED else [k for k in KINDS if k != MATERIALS]
            known = kept["known"] if judged >= GOODS_JUDGED else {}
            return cls(record, kept["hours"], kept["session"],
                       {k: Trouble(**v) for k, v in kept["troubles"].items() if k in kinds},
                       {k: Tries(**v) for k, v in known.items() if k.split("/")[0] in kinds})
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            log.warning("%s: damaged, the player has forgotten what it lacks", record)
            return cls(record)

    def save(self) -> None:
        if self.record is not None:
            self.record.save({"judged": JUDGED, "hours": self.hours, "session": self.session,
                              "troubles": {k: asdict(t) for k, t in self.troubles.items()},
                              "known": {k: asdict(t) for k, t in self.known.items()}})

    # -- while it plays --------------------------------------------------------------------------------------------------

    def played(self, hours: float, lost: dict[str, float]) -> None:
        """So much time went by, and ``lost`` of it (need -> hours) to what it lacks."""
        fades = 0.5 ** (hours / HALF_H)
        self.hours = self.hours * fades + hours
        self.session += hours
        for trouble in self.troubles.values():
            trouble.lost *= fades
        for kind, much in lost.items():
            if much > 0.0:
                trouble = self.troubles.setdefault(kind, Trouble())
                trouble.lost += much
                trouble.now += much

    def loss(self, kind: str) -> float:
        """Hours of ten."""
        trouble = self.troubles.get(kind)
        return 10.0 * trouble.lost / max(self.hours, KNOWS_H) if trouble is not None else 0.0

    def needs(self) -> list[Need]:
        """Those it feels, the worst first."""
        found = [Need(k, self.loss(k), t.sessions) for k, t in self.troubles.items()]
        return sorted((n for n in found if n.loss >= FELT), key=lambda n: -n.loss)

    # -- between the sessions --------------------------------------------------------------------------------------------

    def end_session(self) -> bool:
        """The player goes to bed: did what it does help? ``False``: too short to tell."""
        if self.session < SESSION_H:
            return False
        for tries in self.known.values():
            tries.tries *= FADES
            tries.helped *= FADES
        for kind, trouble in self.troubles.items():
            cost = 10.0 * trouble.now / self.session
            tried_h = self.session - trouble.from_h
            if trouble.remedy and tried_h >= SESSION_H:
                since = 10.0 * max(trouble.now - trouble.lost_before, 0.0) / tried_h
                tries = self.known.setdefault(f"{kind}/{trouble.remedy}", Tries())
                tries.tries += 1.0
                tries.helped += since <= HELPED * trouble.before
            trouble.sessions = trouble.sessions + 1 if cost >= FELT else 0
            trouble.now = trouble.lost_before = trouble.from_h = 0.0
        self.session = 0.0
        return True

    def take(self, kind: str, remedy: str) -> None:
        """What the player does about a need from now on, ``""``: nothing."""
        trouble = self.troubles.get(kind)
        if trouble is not None and trouble.remedy != remedy:
            trouble.remedy, trouble.before = remedy, self.loss(kind)
            trouble.lost_before, trouble.from_h = trouble.now, self.session

    def remedies(self) -> dict[str, str]:
        """Need -> what it does about it."""
        return {k: t.remedy for k, t in self.troubles.items() if t.remedy}

    def chance(self, kind: str, remedy: str, prior: float, weight: float = 2.0) -> float:
        """That the remedy helps: a guess at first (it weighs as much as ``weight`` tries), then what the player has seen."""
        tries = self.known.get(f"{kind}/{remedy}", Tries())
        return (prior * weight + tries.helped) / (weight + tries.tries)

    def tried(self, kind: str, remedy: str) -> float:
        """How often of late."""
        return self.known.get(f"{kind}/{remedy}", Tries()).tries

"""
What a player remembers about clans, kept over restarts in ``<STATE_DIR>/clan/<agent>.json``: its opinion of each clan
it met, the clans it was in and why it left, what it gave to its clan, whom it asked and who asked it, and since when
its own clan is quiet. A leader keeps the charter of its clan and when it last saw each member here too.

The opinion of a clan is -1 (never again) to 1; it starts at 0 and moves by what happens (:data:`NUDGES`).
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..config import STATE_DIR

CLAN_DIR = STATE_DIR / "clan"
#: how much an event moves the opinion of a clan
NUDGES = {"ad": 0.01, "invited": 0.05, "friend_inside": 0.15, "good_party": 0.05, "helped": 0.1, "refused_me": -0.15,
          "expelled_me": -0.5, "left_quiet": -0.2, "left_angry": -0.5, "graduated": 0.4, "rude": -0.2, "gift": 0.1}
#: the server's waiting times, as the agent expects them (Player.ini); a refusal of the server corrects the agent
JOIN_WAIT_S, CREATE_WAIT_S = 86400.0, 10 * 86400.0
#: a test server may count them in minutes (Player.ini ClanPenaltiesInMinutesForTests): the same number here
if os.environ.get("L2_CLAN_WAIT_MIN"):
    JOIN_WAIT_S = CREATE_WAIT_S = float(os.environ["L2_CLAN_WAIT_MIN"]) * 60.0
FACTS_KEPT, HISTORY_KEPT = 8, 20


def _clamp(x: float) -> float:
    return max(-1.0, min(1.0, x))


@dataclass
class KnownClan:
    """One clan as the player knows it."""

    opinion: float = 0.0
    facts: list[str] = field(default_factory=list)
    #: who recruits for it, the level it asks for, when its ad was heard last
    recruiter: str = ""
    min_level: int = 0
    #: its ad says that it takes the younger ones into an academy
    academy: bool = False
    heard: float = 0.0
    #: when the player asked to join, and when it was invited
    asked: float = 0.0
    invited: float = 0.0


class ClanMemory:
    """The clan memory of one agent; :meth:`save` writes it atomically."""

    def __init__(self, agent: str, path: Path | None = None):
        self.agent = agent
        self.path = path or CLAN_DIR / f"{agent}.json"
        self.clans: dict[str, KnownClan] = {}
        #: the clans it was in: {clan, joined, left, why}
        self.history: list[dict] = []
        #: the clan it is in: its name, since when, adena given and when last
        self.current: dict = {}
        #: until when the server lets it join no clan / create none
        self.join_after = 0.0
        self.create_after = 0.0
        #: since when its clan is quiet (nobody else online), 0 when it is not
        self.quiet_since = 0.0
        #: a leader's: the charter of the clan, each member -> when seen online last
        self.charter: dict = {}
        self.members_seen: dict[str, float] = {}
        #: ... and who came for the clan's quest, those that brought their symbol first: only they find herbs later
        self.helpers: list[str] = []
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.clans = {k: KnownClan(**v) for k, v in data.get("clans", {}).items()}
            for key in ("history", "current", "join_after", "create_after", "quiet_since", "charter", "members_seen", "helpers"):
                if key in data:
                    setattr(self, key, data[key])

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        data = {"agent": self.agent, "clans": {k: asdict(v) for k, v in self.clans.items()}, "history": self.history,
                "current": self.current, "join_after": self.join_after, "create_after": self.create_after,
                "quiet_since": self.quiet_since, "charter": self.charter, "members_seen": self.members_seen, "helpers": self.helpers}
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    # ------------------------------------------------------------------

    def clan(self, name: str) -> KnownClan:
        known = self.clans.get(name)
        if known is None:
            known = self.clans[name] = KnownClan()
        return known

    def opinion(self, name: str) -> float:
        known = self.clans.get(name)
        return known.opinion if known else 0.0

    def note(self, name: str, event: str, fact: str = "") -> float:
        """Something happened with the clan ``name`` (a key of :data:`NUDGES`); the new opinion."""
        known = self.clan(name)
        known.opinion = round(_clamp(known.opinion + NUDGES.get(event, 0.0)), 3)
        if fact and fact not in known.facts:
            known.facts.append(fact)
            del known.facts[:-FACTS_KEPT]
        return known.opinion

    def heard_ad(self, name: str, recruiter: str, min_level: int, now: float,
                 academy: bool = False) -> None:
        known = self.clan(name)
        if now - known.heard > 3600.0:
            self.note(name, "ad")
        known.recruiter, known.min_level, known.heard = recruiter, min_level, now
        known.academy = academy

    def was_in(self, name: str) -> bool:
        return any(h["clan"] == name for h in self.history)

    def can_join(self, now: float | None = None) -> bool:
        return (time.time() if now is None else now) >= self.join_after

    def can_create(self, now: float | None = None) -> bool:
        return (time.time() if now is None else now) >= self.create_after

    def takes_new(self, now: float | None = None) -> bool:
        """The server lets its clan take new members."""
        return (time.time() if now is None else now) >= self.current.get("closed_until", 0.0)

    def closed(self, at: float) -> bool:
        """The server said at ``at`` that the clan takes nobody for a day after an expulsion; whether that is news."""
        if not self.current or not self.takes_new(at):
            return False  # known already: a refused invitation doesn't start the day again
        self.current["closed_until"] = at + JOIN_WAIT_S
        return True

    def joined(self, name: str, now: float | None = None) -> None:
        now = time.time() if now is None else now
        if self.current.get("clan") != name:
            # what it was told before the list of members came (the leader's call) belongs to this clan
            told = {} if "clan" in self.current else self.current
            self.current = {**told, "clan": name, "joined": now, "given": 0, "gave_at": 0.0}
            self.quiet_since = 0.0

    def left(self, why: str, now: float | None = None, leader: bool = False) -> None:
        """The player is in no clan any more: it left (``quiet``, ``angry``, ``own``), was ``expelled``, ``dissolved``;
        ``graduated`` from its academy: no quarrel and no waiting time, it may come back as a full member at once."""
        now = time.time() if now is None else now
        name = self.current.get("clan")
        if not name:
            self.current = {}
            return
        self.history.append({"clan": name, "joined": self.current.get("joined", 0.0), "left": now, "why": why})
        del self.history[:-HISTORY_KEPT]
        event = {"quiet": "left_quiet", "angry": "left_angry", "expelled": "expelled_me", "graduated": "graduated"}.get(why)
        if event:
            self.note(name, event)
        self.current, self.quiet_since = {}, 0.0
        if why != "graduated":
            self.join_after = max(self.join_after, now + JOIN_WAIT_S)
        if leader:
            self.create_after = max(self.create_after, now + CREATE_WAIT_S)
            self.charter, self.members_seen = {}, {}

    def gave(self, adena: int, now: float | None = None) -> None:
        if self.current:
            self.current["given"] = int(self.current.get("given", 0)) + int(adena)
            self.current["gave_at"] = time.time() if now is None else now

    def watch(self, others_online: int, now: float) -> float:
        """Note whether the clan is alive; for how long (seconds) nobody else has been online."""
        if others_online > 0:
            self.quiet_since = 0.0
            return 0.0
        if not self.quiet_since:
            self.quiet_since = now
        return now - self.quiet_since

    def saw_members(self, online: list[str], now: float) -> None:
        for name in online:
            self.members_seen[name] = now

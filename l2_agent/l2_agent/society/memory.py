"""
What an agent remembers of other players, kept over restarts in ``<STATE_DIR>/social/<agent>.json``:

* :class:`ConversationMemory` - the last lines with each player (theirs and its own);
* :class:`Relations` - its attitude to each player, -1 (enemy) to 1 (friend), moved by what happens between them, and a
  few facts ("хілить добре", "дав шоти").
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from ..config import STATE_DIR
from ..store import Record, open_store

SOCIAL_DIR = STATE_DIR / "social"
#: lines kept per player, facts kept per player
LINES_KEPT, FACTS_KEPT = 20, 10
#: how much an event moves the attitude
NUDGES = {"fought_together": 0.01, "healed_me": 0.03, "buffed_me": 0.02, "trade": 0.05, "gift": 0.15, "raised_me": 0.1, "recommended_me": 0.05, "thanks": 0.03,
          "greeting": 0.01, "party": 0.05, "clan": 0.05, "insult": -0.3, "refused": -0.05, "left_party": -0.02, "died_together": 0.02,
          # the market: a deal done, a partner who tried to cheat, one others say cheats, caught tricking oneself
          "deal": 0.05, "cheated_me": -0.4, "heard_scam": -0.15, "caught_me_tricking": -0.05}
#: an attitude this high makes a friend (invitations taken, called when online)
FRIEND_FROM = 0.3


def _clamp(x: float) -> float:
    return max(-1.0, min(1.0, x))


@dataclass
class Person:
    """One other player as the agent knows them."""

    attitude: float = 0.0
    facts: list[str] = field(default_factory=list)
    lines: list[dict] = field(default_factory=list)  # {"time", "who", "channel", "text"}
    met: float = 0.0
    seen: float = 0.0
    #: what the agent owes them thanks for (:class:`.recommend.Merit`): {"kind", "weight", "at"}
    merits: list[dict] = field(default_factory=list)
    #: when the agent last recommended them, and they the agent
    gave_rec: float = 0.0
    got_rec: float = 0.0


class SocialState:
    """The memory of one agent: people by name."""

    def __init__(self, agent: str, record: Record | None = None):
        self.agent = agent
        self.record = record or open_store().record("social", agent)
        self.people: dict[str, Person] = {}
        data = self.record.load()
        if data is not None:
            self.people = {k: Person(**v) for k, v in data.get("people", {}).items()}
        self.conversations = ConversationMemory(self)
        self.relations = Relations(self)

    def person(self, name: str) -> Person:
        p = self.people.get(name)
        if p is None:
            p = self.people[name] = Person(met=time.time())
        return p

    def save(self) -> None:
        self.record.save({"agent": self.agent, "people": {k: vars(v) for k, v in self.people.items()}})


class ConversationMemory:
    """The last lines with each player."""

    def __init__(self, state: SocialState):
        self.state = state

    def add(self, player: str, who: str, text: str, channel: str = "", now: float | None = None) -> None:
        """A line of ``who`` (the player or the agent itself) in the talk with ``player``."""
        p = self.state.person(player)
        now = time.time() if now is None else now
        p.lines.append({"time": now, "who": who, "channel": channel, "text": text})
        del p.lines[:-LINES_KEPT]
        p.seen = now

    def last(self, player: str, n: int = LINES_KEPT) -> list[dict]:
        p = self.state.people.get(player)
        return list(p.lines[-n:]) if p else []


class Relations:
    """The attitude to each player and what the agent knows of them."""

    def __init__(self, state: SocialState):
        self.state = state

    def attitude(self, player: str) -> float:
        p = self.state.people.get(player)
        return p.attitude if p else 0.0

    def note(self, player: str, event: str, fact: str = "") -> float:
        """Something happened with ``player`` (a key of :data:`NUDGES`); the new attitude."""
        p = self.state.person(player)
        p.attitude = round(_clamp(p.attitude + NUDGES.get(event, 0.0)), 3)
        if fact and fact not in p.facts:
            p.facts.append(fact)
            del p.facts[:-FACTS_KEPT]
        return p.attitude

    def friends(self) -> set[str]:
        return {k for k, p in self.state.people.items() if p.attitude >= FRIEND_FROM}

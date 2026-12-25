"""
A limit on the talk of the agents with each other (:class:`TalkGuard`). Two of them would answer each other's "ага" for
ever: people let a talk run out. What is about something (a party, a deal, a request) is not counted here.
"""

from __future__ import annotations

import random
from collections import defaultdict, deque

from .router import GREETING, NO, QUESTION, SMALLTALK, THANKS, YES

#: answers to one another within TALK_S, and how much less likely each next one is
MOST, TALK_S, NEXT = 4, 900.0, 0.6
#: all the small talk of one agent with other agents within HOUR_S
MOST_HOUR, HOUR_S = 20, 3600.0
#: kinds that end a talk: nothing is said to them once it runs
ENDS = {YES, NO, SMALLTALK, THANKS}


class TalkGuard:
    """Whether an agent answers another agent's line."""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self._pairs: dict[frozenset, deque] = defaultdict(lambda: deque(maxlen=MOST + 1))
        self._agents: dict[str, deque] = defaultdict(lambda: deque(maxlen=MOST_HOUR + 1))

    def allows(self, agent: str, speaker: str, kind: str, now: float) -> bool:
        said = [t for t in self._pairs.get(frozenset((agent, speaker)), ()) if now - t < TALK_S]
        if len(said) >= MOST or sum(1 for t in self._agents.get(agent, ()) if now - t < HOUR_S) >= MOST_HOUR:
            return False
        if said and kind in ENDS:
            return False
        if kind == GREETING and said:
            return False
        return kind == QUESTION and not said or self.rng.random() < NEXT ** len(said)

    def answered(self, agent: str, speaker: str, now: float) -> None:
        self._pairs[frozenset((agent, speaker))].append(now)
        self._agents[agent].append(now)

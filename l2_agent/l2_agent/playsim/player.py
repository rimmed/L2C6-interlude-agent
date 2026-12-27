"""One simulated player: the persona, the mood and the plan are the agent's own classes, only the body is simple."""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from ..aims import PlayerPlan, PlayerView
from ..aims.aim import Aims
from ..aims.contentment import Contentment
from ..aims.skills import draw, practise
from ..clan.leaning import ClanLeaning
from ..persona import Mood, Persona
from ..society.party_wish import PartyWish

#: the kinds of characters, how many of ten players have one, and a class of that kind
KINDS = {"fighter": (4, 2), "mystic": (2, 12), "healer": (1.2, 16), "tank": (1, 5), "dwarf": (1.8, 56)}


@dataclass
class SimPlayer:
    """A player with one character, and what became of it."""

    name: str
    persona: Persona
    kind: str
    exp: float
    level: int
    adena: float
    rng: random.Random
    clock: Callable[[], float]
    #: ``None``: it plays as the agents did before they had aims
    plan: PlayerPlan | None = None
    #: goods for sale in adena: loot, its own work, things bought to be sold again (and what those had cost)
    loot: float = 0.0
    work: float = 0.0
    wares: float = 0.0
    wares_cost: float = 0.0
    crafter: bool = False
    #: hours played with the second character, a dwarf
    twink: float = 0.0
    clan: "object | None" = None
    met: Counter = field(default_factory=Counter)
    friends: set[str] = field(default_factory=set)
    party: "object | None" = None
    invited: "object | None" = None
    #: when it began to look for a party
    seeks: float = 0.0
    online: bool = False
    ends: float = 0.0
    step: str = ""
    recent: list[str] = field(default_factory=list)
    vain: float = 0.0
    sat: bool = False
    #: the store left when it logged out: (what, worth, when)
    offline: float = 0.0
    gear_hours: float = 0.0
    hours: Counter = field(default_factory=Counter)
    events: Counter = field(default_factory=Counter)
    #: the hours of play and the contentment with the first aim, summed over the hours
    content: float = 0.0

    def __post_init__(self):
        self.wish = PartyWish(self.persona, self.rng)
        self.leaning = ClanLeaning.of(self.persona)
        self.skills = self.plan.skills if self.plan else draw(self.name)
        #: what it would want: known also of a player without a plan, so both can be judged alike
        self.aims = self.plan.aims if self.plan else Aims.of(self.persona, self.skills)
        self.first_aim = self.aims.names[0]
        self._content = self.plan.content if self.plan else Contentment()
        self.new_mood()

    def new_mood(self) -> None:
        now = self.clock()
        self.mood = Mood(self.persona, started=now, break_at=now, _updated=now, clock=self.clock)

    @property
    def played(self) -> float:
        return sum(self.hours.values())

    @property
    def class_id(self) -> int:
        return KINDS[self.kind][1]

    def view(self) -> PlayerView:
        return PlayerView(self.level, int(self.adena), self.crafter, self.kind == "dwarf", self.crafter and self.kind == "dwarf",
                          self.kind == "healer", self.clan is not None, self.clan is not None and self.clan.leader is self,
                          int(self.twink > 0), len(self.friends))

    def lift(self, step: str) -> float:
        return self.plan.lift(step) if self.plan else 0.0

    def note(self, event: str, amount: float = 1.0) -> None:
        self.events[event] += amount
        if self.plan:
            self.plan.note(event, amount)
        else:
            self._content.note(event, amount, self.aims.names)
            practise(self.skills, event, amount)

    def spent(self, step: str, hours: float) -> None:
        """Time went by with ``step``."""
        self.hours[step] += hours
        if self.plan:
            self.plan.played(hours, self.view())
        else:
            self._content.pass_time(hours, [], self.aims.names)
        self.content += hours * sum(w.weight * self.plan.content.of(w.aim) if self.plan else w.weight * self._content.of(w.aim)
                                    for w in self.aims.wanted)

    @property
    def contentment(self) -> float:
        """Over its time, with the aims it began with."""
        return self.content / self.played if self.played else 0.0

    def status(self, wares: float, shotless: bool) -> dict:
        """What the party wish reads of a character's status."""
        return {"level": self.level, "class_id": self.class_id, "market": {"wares": wares},
                "mood": {"boredom": self.mood.boredom, "fatigue": self.mood.fatigue}, "aims": {"party": self.lift("party")},
                "supplies": {"lacks": [{"what": "shots", "have": 0}] if shotless else []}}

"""
The plan of a player (:class:`PlayerPlan`): the only thing the rest of the agent sees of its aims. One file for all
characters of the player.

    persona + skills -> aims (weeks) -> goal (days) -> ways -> a lift for the steps that belong to them
                          ^                                        |
                          +---- contentment <---- events of the game

A lift is small beside a score: what must be done (a dead weapon, a due quest step) is done whatever the player wants.
"""

from __future__ import annotations

import json
import logging
import math
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import skills
from .aim import AIMS, Aims, Wanted
from .contentment import Contentment
from .goal import KINDS, Goal
from .view import PlayerView
from .way import WAYS, Way

log = logging.getLogger(__name__)

#: the most the aims add to the score of a step, or take away
LIFT = 0.25
#: a second way beside the first has this much of its weight
SECOND = 0.5
#: how sharply a player tells a good way from a worse one; the way under way counts for so much more
CHOICE_NOISE, KEEPS = 0.12, 0.15
#: hours of play a way is given before it is judged: the least patient and the most; an hour's contentment under which
#: a way is a failure
TRIAL_H, POOR = (2.0, 6.0), 0.08
#: a goal missed takes this much off the pull of its aim, one reached gives it back; a player gives an aim up when
#: another one pulls more (:meth:`Aims.of`)
FADE, FADE_MOST = 0.3, 1.5
#: reaching a goal is a joy of its own
REACHED = 0.5


@dataclass
class Tally:
    """What happened to the plan, for the reports."""

    reached: int = 0
    missed: int = 0
    ways: int = 0
    aims: int = 0


@dataclass
class PlayerPlan:
    """What one player wants and does for it. The time is the player's hours of play."""

    persona: object
    seed: str = ""
    aims: Aims = field(default_factory=Aims)
    skills: dict[str, float] = field(default_factory=dict)
    content: Contentment = field(default_factory=Contentment)
    goal: Goal | None = None
    #: the names of the ways taken: the first one is for tonight's aim
    ways: list[str] = field(default_factory=list)
    tonight: str = ""
    hours: float = 0.0
    way_since: float = 0.0
    faded: dict[str, float] = field(default_factory=dict)
    tally: Tally = field(default_factory=Tally)
    #: what the player keeps in mind for :class:`~.watch.PlanWatch`: players it was in a party with -> how often, the
    #: places it has been to, the things it made and bought (item ids)
    met: dict[str, int] = field(default_factory=dict)
    places: list[str] = field(default_factory=list)
    made: list[int] = field(default_factory=list)
    bought: list[int] = field(default_factory=list)
    path: Path | None = None
    rng: random.Random = field(default_factory=random.Random)

    # -- the file --------------------------------------------------------------------------------------------------------

    @classmethod
    def new(cls, persona, seed: str, path: Path | None = None, rng: random.Random | None = None) -> "PlayerPlan":
        known = skills.draw(seed)
        return cls(persona, seed, Aims.of(persona, known), known, path=path, rng=rng or random.Random())

    @classmethod
    def load(cls, path: Path, persona, seed: str, rng: random.Random | None = None) -> "PlayerPlan":
        plan = cls.new(persona, seed, path, rng)
        try:
            kept = json.loads(path.read_text(encoding="utf-8"))
            wanted = [Wanted(**w) for w in kept["aims"] if w["aim"] in AIMS]
            plan.aims = Aims(wanted) if wanted else plan.aims
            plan.skills.update(kept["skills"])
            plan.content = Contentment(**kept["content"])
            plan.goal = Goal(**kept["goal"]) if kept["goal"] and kept["goal"]["kind"] in KINDS else None
            plan.ways = [w for w in kept["ways"] if w in WAYS]
            plan.tonight = kept["tonight"] if kept["tonight"] in plan.aims.names else plan.aims.names[0]
            plan.hours, plan.way_since = kept["hours"], kept["way_since"]
            plan.faded, plan.tally = kept["faded"], Tally(**kept["tally"])
            plan.met, plan.places = kept.get("met", {}), kept.get("places", [])
            plan.made, plan.bought = kept.get("made", []), kept.get("bought", [])
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError):
            log.warning("%s is damaged: the player starts with new plans", path)
            return cls.new(persona, seed, path, rng)
        return plan

    def save(self) -> None:
        if self.path is None:
            return
        kept = {"aims": [asdict(w) for w in self.aims.wanted], "skills": self.skills, "content": asdict(self.content),
                "goal": asdict(self.goal) if self.goal else None, "ways": self.ways, "tonight": self.tonight,
                "hours": round(self.hours, 3), "way_since": round(self.way_since, 3), "faded": self.faded,
                "tally": asdict(self.tally),
                "met": self.met, "places": self.places, "made": self.made, "bought": self.bought}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(kept, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    # -- what the rest of the agent asks -----------------------------------------------------------------------------------

    def lift(self, step: str) -> float:
        """What the aims add to the score of ``step`` (a step of the character, or a wish as ``party``, ``clan``)."""
        total = sum(WAYS[name].lifts.get(step, 0.0) * (1.0 if i == 0 else SECOND) for i, name in enumerate(self.ways))
        return LIFT * min(max(total, -1.0), 1.0)

    def wants_twink(self) -> str:
        """The character the way under way needs and the player has not got."""
        return next((WAYS[w].twink for w in self.ways if WAYS[w].twink), "")

    def brief(self) -> str:
        """For the language model and the log, in the player's language."""
        said = [f"хоче {AIMS[self.tonight].title}" if self.tonight else ""]
        if self.goal:
            said.append(f"ціль: {KINDS[self.goal.kind].title} ({self.goal.share:.0%})")
        if self.ways:
            said.append("як: " + ", ".join(WAYS[w].title for w in self.ways))
        return "; ".join(s for s in said if s)

    # -- the evening ---------------------------------------------------------------------------------------------------------

    def begin(self, view: PlayerView) -> None:
        """The player sits down to play: what for tonight. A goal under way is taken up again more often than not."""
        weights = [w.weight * (1.5 - self.content.of(w.aim)) * (2.0 if self.goal and self.goal.aim == w.aim else 1.0)
                   for w in self.aims.wanted]
        self.tonight = self.rng.choices(self.aims.names, weights=weights)[0]
        if self.goal is None or self.goal.aim != self.tonight:
            self._set_goal(view)
        self._take_ways(view)
        self.save()

    def note(self, event: str, amount: float = 1.0) -> None:
        """Something happened that a player may care about."""
        self.content.note(event, amount, self.aims.names)
        skills.practise(self.skills, event, amount)
        if self.goal is not None:
            self.goal.note(event, amount)

    def played(self, hours: float, view: PlayerView) -> None:
        """So much time went by; whether the player goes on as it does."""
        self.hours += hours
        self.content.pass_time(hours, self.ways, self.aims.names)
        if self.goal is not None and self.goal.reached:
            self.tally.reached += 1
            aim = self.goal.aim
            self.content.level[aim] = self.content.of(aim) + REACHED * (1.0 - self.content.of(aim))
            self.faded[aim] = max(self.faded.get(aim, 0.0) - FADE, 0.0)
            self._set_goal(view)
            self._take_ways(view)
        elif self.goal is not None and self.hours > self.goal.until:
            self.tally.missed += 1
            aim = self.goal.aim
            self.faded[aim] = min(self.faded.get(aim, 0.0) + FADE, FADE_MOST)
            self._think_again()
            self._set_goal(view)
            self._take_ways(view)
        elif not self.ways or not WAYS[self.ways[0]].able(view) or self._tired_of_way():
            self._take_ways(view, leave=self.ways[0] if self.ways else "")

    # ------------------------------------------------------------------------------------------------------------------------

    @property
    def patience(self) -> float:
        return 0.6 * float(self.persona.conscientiousness) + 0.4 * float(self.persona.stability)

    def _tired_of_way(self) -> bool:
        """It had its time and little came of it."""
        trial = TRIAL_H[0] + (TRIAL_H[1] - TRIAL_H[0]) * self.patience
        return self.hours - self.way_since > trial and self.content.expected(self.ways[0], self.tonight) < POOR

    def _think_again(self) -> None:
        """After a goal missed: the aims may be others now."""
        before = self.aims.names
        self.aims = Aims.of(self.persona, self.skills, self.faded)
        if set(before) != set(self.aims.names):
            self.tally.aims += 1
        if self.tonight not in self.aims.names:
            self.tonight = self.aims.names[0]

    def _set_goal(self, view: PlayerView) -> None:
        last = self.goal.kind if self.goal else ""
        self.goal = Goal.new(self.tonight, view, self.hours, self.patience, self.rng, last)

    def _take_ways(self, view: PlayerView, leave: str = "") -> None:
        """A way for tonight's aim, and one beside it for the next aim when it goes together."""
        was = self.ways[0] if self.ways else ""
        first = self._pick(self.tonight, view, leave, was)
        ways = [first] if first else []
        others = [n for n in self.aims.names if n != self.tonight]
        if others:
            second = self._pick(others[0], view, leave, self.ways[1] if len(self.ways) > 1 else "")
            if second and second != first:
                ways.append(second)
        if was and first != was:
            self.tally.ways += 1
        if first != was:
            self.way_since = self.hours
        self.ways = ways

    def _pick(self, aim: str, view: PlayerView, leave: str, was: str) -> str:
        able = [w for w in WAYS.values() if aim in w.serves and w.able(view) and w.name != leave]
        if not able:
            return ""
        scores = [self._likes(w, aim) + (KEEPS if w.name == was else 0.0) for w in able]
        best = max(scores)
        return self.rng.choices(able, weights=[math.exp((s - best) / CHOICE_NOISE) for s in scores])[0].name

    def _likes(self, way: Way, aim: str) -> float:
        """How well it serves the aim and the goal, as the player has seen, and the other aims a little."""
        serves = way.serves[aim] * (0.6 if self.goal and self.goal.aim == aim and self.goal.kind in way.not_for else 1.0)
        other = sum(w.weight * way.serves.get(w.aim, 0.0) for w in self.aims.wanted if w.aim != aim)
        return 0.5 * serves + 0.6 * min(self.content.expected(way.name, aim), 1.0) + 0.2 * other

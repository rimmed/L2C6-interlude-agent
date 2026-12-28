"""
Why a monster is, or is not, the target: written down by the code that decides, at the place where it decides.

Nothing here has a say in the choice. While nobody watches (:attr:`Verdicts.on`) nothing is kept either.
"""

from __future__ import annotations

from dataclasses import dataclass, field

#: what became of a monster in the last choice
TAKEN, CANDIDATE, REFUSED = "taken", "candidate", "refused"
#: those who decide whom to go for, before there is a fight
PULLS = ("pull", "rooms")


@dataclass(frozen=True)
class Verdict:
    """What one part of the agent decided about one monster."""

    state: str
    #: a key of the page's words: ``floor``, ``field``, ``no_way``, ...
    why: str
    #: who decided: ``model``, ``pull``, ``fight``, ``rooms``, ``rules``
    by: str
    at: float
    #: the numbers behind it, e.g. ``{"n": 7, "most": 4}``
    numbers: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class Choice:
    """The last choice among several monsters."""

    by: str
    why: str
    target: int
    at: float
    #: (monster, its number), the best first; ``unit`` says of what: ``way``, ``loss`` (bars of HP) or ``share`` (the model's)
    ranked: tuple[tuple[int, float], ...] = ()
    unit: str = ""


class Verdicts:
    """The verdicts of one character, the latest on each monster."""

    def __init__(self):
        self.on = False
        self.of_mob: dict[int, Verdict] = {}
        self.choice: Choice | None = None
        #: the last choice of whom to go for: the fight that follows weighs its own monsters at once
        self.pull: Choice | None = None

    @classmethod
    def of(cls, session) -> Verdicts:
        """Those of a session."""
        found = getattr(session, "verdicts", None)
        if not isinstance(found, cls):
            found = session.verdicts = cls()
        return found

    def switch(self, on: bool) -> None:
        """Begin to keep them, or stop and forget."""
        if self.on and not on:
            self.of_mob, self.choice, self.pull = {}, None, None
        self.on = on

    def judge(self, mob: int, state: str, why: str, by: str, now: float, **numbers: float) -> None:
        """A verdict on a monster."""
        if self.on:
            self.of_mob[mob] = Verdict(state, why, by, now, numbers)

    def refuse(self, mob: int, why: str, by: str, now: float, **numbers: float) -> None:
        """The monster is left alone."""
        self.judge(mob, REFUSED, why, by, now, **numbers)

    def choose(self, by: str, target: int, why: str, now: float, ranked=(), unit: str = "") -> None:
        """One of several was taken (0: none): it and those it was weighed against."""
        if not self.on:
            return
        ranked = tuple((int(m), float(v)) for m, v in ranked)
        self.choice = Choice(by, why, target, now, ranked, unit)
        if by in PULLS:
            self.pull = self.choice
        for m, value in ranked:
            self.of_mob[m] = Verdict(TAKEN if m == target else CANDIDATE, why if m == target else "", by, now, {unit: value})
        if target and all(m != target for m, _ in ranked):
            self.of_mob[target] = Verdict(TAKEN, why, by, now)

    def keep_only(self, mobs) -> None:
        """Forget those that are gone."""
        self.of_mob = {m: v for m, v in self.of_mob.items() if m in mobs}

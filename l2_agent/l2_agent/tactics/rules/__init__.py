"""
The rules a tactic is built by. A rule belongs to one step, looks at the situation and at the answers before it, and

* offers an answer (:class:`Offer`),
* bans answers (:class:`Ban`): stronger than any offer,
* or weighs them (:class:`Weigh`): better or worse.

No rule names a class: it asks what the party can do. A new rule is a function in the file of its step (or in a new file
named in ``THEMES``) and a test of its own.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from ..facts.situation import Situation
from ..tactic import Step, Tactic

THEMES = ("gate", "amount", "place", "pull", "hit", "control", "limits")


@dataclass(frozen=True)
class Offer:
    """An answer; ``weight``: how much we like it before anything else is known."""

    value: object
    weight: float = 0.0


@dataclass(frozen=True)
class Ban:
    """No answer for which ``what`` holds."""

    what: Callable[[object], bool]


@dataclass(frozen=True)
class Weigh:
    """An answer for which ``what`` holds is so much better (below 0: worse)."""

    what: Callable[[object], bool]
    by: float


Effect = Offer | Ban | Weigh
Verdict = Effect | Iterable[Effect] | None


@dataclass(frozen=True)
class Rule:
    name: str
    step: Step
    ask: Callable[[Situation, Tactic], Verdict]

    def effects(self, s: Situation, draft: Tactic) -> list[Effect]:
        out = self.ask(s, draft)
        return [] if out is None else [out] if isinstance(out, (Offer, Ban, Weigh)) else list(out)


#: the rules of the files, in the order they are read
RULES: list[Rule] = []


def rule(step: Step, name: str):
    """Make a function a rule."""

    def made(ask: Callable[[Situation, Tactic], Verdict]) -> Rule:
        if any(r.name == name for r in RULES):
            raise ValueError(f"two rules are called {name!r}")
        RULES.append(Rule(name, step, ask))
        return RULES[-1]

    return made


@dataclass
class Option:
    value: object
    weight: float = 0.0
    why: tuple[str, ...] = ()


@dataclass
class Answers:
    """What the rules say to one question."""

    options: list[Option] = field(default_factory=list)
    #: (answer, the rule that banned it)
    banned: list[tuple[object, str]] = field(default_factory=list)


class RuleBook:
    """All the rules, asked step by step."""

    def __init__(self, rules: list[Rule] | None = None):
        if rules is None:
            for theme in THEMES:
                importlib.import_module(f"{__name__}.{theme}")
            rules = RULES
        self.rules = list(rules)

    def ask(self, step: Step, s: Situation, draft: Tactic) -> Answers:
        """The answers left, with the names of the rules behind them."""
        said = [(r.name, e) for r in self.rules if r.step == step for e in r.effects(s, draft)]
        options: dict[object, Option] = {}
        for name, e in said:
            if isinstance(e, Offer):
                o = options.setdefault(e.value, Option(e.value, e.weight))
                o.weight = max(o.weight, e.weight)
                o.why += (name,)
        out = Answers()
        for o in options.values():
            ban = next((name for name, e in said if isinstance(e, Ban) and e.what(o.value)), None)
            if ban is not None:
                out.banned.append((o.value, ban))
                continue
            for name, e in said:
                if isinstance(e, Weigh) and e.what(o.value):
                    o.weight += e.by
                    o.why += (name,)
            out.options.append(o)
        return out

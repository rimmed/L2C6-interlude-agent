"""Builds the tactics for a situation: the questions one after the other, every answer the rules leave."""

from __future__ import annotations

from dataclasses import dataclass, field

from .facts.situation import Situation
from .rules import RuleBook
from .tactic import Step, Tactic

#: so many drafts are carried to the next question, the best of each amount first
DRAFTS = 48


@dataclass
class Built:
    """The tactics, and what the rules would not have: (step, answer, rule)."""

    tactics: list[Tactic] = field(default_factory=list)
    banned: list[tuple[Step, object, str]] = field(default_factory=list)

    @property
    def refused(self) -> str:
        """The rule that forbade to begin, ``""`` when none did."""
        return next((name for step, _, name in self.banned if step == Step.GATE), "") if not self.tactics else ""


class TacticBuilder:
    """Asks the rule book step by step."""

    def __init__(self, book: RuleBook | None = None):
        self.book = book or RuleBook()

    def build(self, s: Situation) -> Built:
        out, drafts = Built(), [Tactic()]
        if not s.pack.count:
            return out
        for step in Step:
            following = []
            for draft in drafts:
                said = self.book.ask(step, s, draft)
                out.banned += [(step, value, name) for value, name in said.banned]
                following += [draft if step == Step.GATE else draft.answer(step, o.value, o.weight, o.why) for o in said.options]
            drafts = self._best(following)
        out.tactics = drafts
        return out

    @staticmethod
    def _best(drafts: list[Tactic]) -> list[Tactic]:
        """The best drafts, but of every amount: a big pull must not push the small ones out before the forecast."""
        if len(drafts) <= DRAFTS:
            return drafts
        groups: dict[object, list[Tactic]] = {}
        for d in sorted(drafts, key=lambda d: -d.weight):
            groups.setdefault(d.amount, []).append(d)
        out: list[Tactic] = []
        for rank in range(max(map(len, groups.values()))):
            out += [g[rank] for g in groups.values() if rank < len(g)]
        return out[:DRAFTS]

"""
How we mean to fight: whom to follow, whom to keep from harm, what comes first. Without a word the defaults of the party
and the persona hold; a player's word or the planner (LLM) moves the numbers, each within its limits. That a character
defends its own life is no number here: nobody can switch it off.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from .view import Ally

#: number -> (least, most) of what a wish may set
LIMITS = {"assist": (0.0, 1.0), "caution": (0.5, 2.0), "guard": (1.0, 3.0), "crowd": (2, 8)}
#: a healer is worth more than its HP: without it the others fall too
HEALER_WORTH = 1.6
ORDERS = ("quickest", "weakest", "strongest")
#: a named target counts this long, an ally named to be kept safe as well
FOCUS_S, GUARD_S = 60.0, 1800.0

MY_TARGET = re.compile(r"\b(бий(те)? (мою|мій|мого)|(мою|мій) (ціль|таргет)|асист(і|іть|уй|уйте)? (мені|мене)|асист на мене)\b")
GUARD = re.compile(r"\b(бережи|бережіть|захищай(те)?|прикрий(те)?|прикривай(те)?)\s+(?P<who>\w+)")
HEALER_WORDS = ("хіл", "прист", "біш")
ME_WORDS = ("мене",)


@dataclass(frozen=True)
class FightPlan:
    """The numbers of one fight."""

    #: how much the common target is worth over an equal one (0: everybody as it likes)
    assist: float = 0.5
    #: whose target is the common one, 0: that of the one in front
    follow: int = 0
    #: member -> how much its HP counts (1: as everybody's)
    guard: dict[int, float] = field(default_factory=dict)
    #: which of the monsters comes next when nothing else decides
    order: str = "quickest"
    #: whether to put monsters to sleep, from so many in the fight on
    control: bool = True
    crowd: int = 3
    #: how much a danger of death weighs: a careful player sees it sooner
    caution: float = 1.0
    #: a monster we were told to hit and until when
    focus: tuple[int, float] = (0, 0.0)

    @classmethod
    def default(cls, team: dict[int, Ally], persona=None) -> "FightPlan":
        """What a party does without a word."""
        guard = {a.object_id: HEALER_WORTH for a in team.values() if a.member.role == "healer"}
        if persona is None:
            return cls(guard=guard)
        return cls(guard=guard, assist=0.3 + 0.4 * persona.teamplay, caution=1.3 - 0.6 * persona.risk)

    def apply(self, wish: dict) -> "FightPlan":
        """The plan with a wish on it: unknown words are left out, the numbers held within :data:`LIMITS`."""
        new = {}
        for name in ("assist", "caution", "crowd"):
            value = wish.get(name)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                low, high = LIMITS[name]
                new[name] = type(low)(min(max(value, low), high))
        if wish.get("order") in ORDERS:
            new["order"] = wish["order"]
        if isinstance(wish.get("control"), bool):
            new["control"] = wish["control"]
        if isinstance(wish.get("follow"), int):
            new["follow"] = wish["follow"]
        if isinstance(wish.get("guard"), dict):
            low, high = LIMITS["guard"]
            new["guard"] = self.guard | {int(a): min(max(float(w), low), high) for a, w in wish["guard"].items()}
        if isinstance(wish.get("focus"), (tuple, list)) and len(wish["focus"]) == 2:
            new["focus"] = tuple(wish["focus"])
        return replace(self, **new)


def heard(text: str, speaker: int, names: dict[str, int], healers: list[int]) -> dict:
    """What a word of the party's asks of the plan, as a wish for :meth:`FightPlan.apply` (empty: nothing)."""
    text = text.lower()
    if "?" in text or re.search(r"\bне\s+(бий|бережи|асист)", text):
        return {}
    if MY_TARGET.search(text):
        return {"follow": speaker}
    named = GUARD.search(text)
    if named is None:
        return {}
    who = named.group("who")
    if who in ME_WORDS:
        return {"guard": {speaker: 2.0}}
    if who.startswith(HEALER_WORDS):
        return {"guard": {h: 2.5 for h in healers}} if healers else {}
    for name, oid in names.items():  # a name in the chat is cut short and bent: «бережи вексу»
        if len(who) >= 3 and name.lower().startswith(who[:4]):
            return {"guard": {oid: 2.0}}
    return {}

"""A tactic: six answers. Data only; who builds, rates and runs it is elsewhere."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import IntEnum

from .facts.place import Place


class Step(IntEnum):
    """The questions in the order they are asked; each sees the answers before it. ``GATE``: whether to begin at all."""

    GATE = 0
    AMOUNT = 1
    PLACE = 2
    PULL = 3
    HIT = 4
    CONTROL = 5
    LIMITS = 6


@dataclass(frozen=True)
class Amount:
    """How many at once; ``wild``: those that attack by themselves first."""

    count: int
    wild: bool = True


@dataclass(frozen=True)
class Pull:
    """
    How they come to the place: ``gather`` (one runs round them all), ``show`` (step into sight and back), ``strike``
    (go up to it and hit), ``shoot`` (from afar), ``servitor``. ``by``: who.
    """

    how: str
    by: int = 0
    skill: int = 0


@dataclass(frozen=True)
class Hit:
    """``one`` after the other, or ``all`` together."""

    how: str


@dataclass(frozen=True)
class Control:
    """What becomes of those we do not hit: ``none``, ``hold`` (on the one in front), ``sleep``, ``root``, ``stun``, ``kite``."""

    how: str
    by: int = 0
    skill: int = 0


@dataclass(frozen=True)
class Limits:
    """Shares: HP and MP to begin the next pull with, HP at which we go out."""

    begin_hp: float
    begin_mp: float
    leave_hp: float


@dataclass(frozen=True)
class Tactic:
    """The answers; a draft has ``None`` where the question was not asked yet."""

    amount: Amount | None = None
    place: Place | None = None
    pull: Pull | None = None
    hit: Hit | None = None
    control: Control | None = None
    limits: Limits | None = None
    #: what the rules make of it: above 0 better, below worse
    weight: float = 0.0
    #: the rules that offered or weighed the answers
    why: tuple[tuple[Step, str], ...] = field(default=(), compare=False)

    def answer(self, step: Step, value, weight: float, why: tuple[str, ...]) -> Tactic:
        return replace(self, **{step.name.lower(): value}, weight=self.weight + weight,
                       why=(*self.why, *((step, w) for w in why)))

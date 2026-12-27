"""
What a member owes its clan in time: the gatherings its leader calls (a hunt together, a raid, later a siege).

The leader puts a :class:`Duty` on the calendar and tells the clan chat; each member decides by its loyalty whether it
comes. The calendar is the member's own note of what it heard, so it works for a clan led by a real player too.
"""

from __future__ import annotations

from dataclasses import dataclass

from .leaning import ClanLeaning

KINDS = ("hunt", "raid", "siege", "meeting")
#: how much each kind of duty weighs for a member (a siege is not missed lightly)
WEIGHT = {"hunt": 0.45, "raid": 0.6, "siege": 0.9, "meeting": 0.3}
#: a duty is forgotten this long after it began
OVER_AFTER_S = 2 * 3600.0
#: a member sets out this long before the duty begins
SETS_OUT_S = 15 * 60.0


@dataclass
class Duty:
    """One gathering: what, when (epoch seconds), where (a place name) and who called it."""

    kind: str
    when: float
    place: str = ""
    by: str = ""


class ClanCalendar:
    """The duties one member knows of."""

    def __init__(self, leaning: ClanLeaning):
        self.leaning = leaning
        self.duties: list[Duty] = []
        self._decided: dict[tuple, bool] = {}

    def add(self, duty: Duty) -> None:
        if duty.kind not in KINDS:
            raise ValueError(f"no duty {duty.kind!r}")
        self.duties = [d for d in self.duties if (d.kind, d.when) != (duty.kind, duty.when)] + [duty]
        self.duties.sort(key=lambda d: d.when)

    def forget(self, now: float) -> None:
        self.duties = [d for d in self.duties if now - d.when < OVER_AFTER_S]

    def comes(self, duty: Duty, draw: float) -> bool:
        """Does the member come? ``draw``: its 0-1 mood of the day (drawn once per duty)."""
        key = (duty.kind, duty.when)
        if key not in self._decided:
            want = WEIGHT[duty.kind] * (0.4 + 1.2 * self.leaning.loyalty) + 0.2 * (self.leaning.affinity - 0.5)
            self._decided[key] = draw < max(0.05, min(0.98, want))
        return self._decided[key]

    def due(self, now: float, draw: float) -> Duty | None:
        """The duty the member should set out for now."""
        self.forget(now)
        for duty in self.duties:
            if duty.when - SETS_OUT_S <= now < duty.when + OVER_AFTER_S and self.comes(duty, draw):
                return duty
        return None

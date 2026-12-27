"""
What in a player's persona pulls it into a clan, makes it lead one and keeps it there.

No new traits: three leanings are weighed from the seven traits and seven motives of :class:`persona.Persona`. Each is
0-1 with 0.5 for a typical player; over many personas they spread with a deviation of about 0.09, so the thresholds
below cut the players into about a quarter loners, a quarter that look for a clan themselves, and a half that join
when somebody they like asks. About one in twenty founds a clan.

The weights are starting values, to be tuned on runs.
"""

from __future__ import annotations

from dataclasses import dataclass

AFFINITY = {"social": 0.30, "teamplay": 0.25, "extraversion": 0.20, "pvp": 0.10, "status": 0.10, "agreeableness": 0.05}
LEADERSHIP = {"status": 0.30, "extraversion": 0.25, "conscientiousness": 0.20, "teamplay": 0.15, "risk": 0.10}
LOYALTY = {"agreeableness": 0.30, "conscientiousness": 0.25, "stability": 0.25, "honesty": 0.20}
#: below this affinity a player stays alone; from SEEKS on it looks for a clan itself
SOLO_BELOW, SEEKS_FROM = 0.44, 0.56
#: a founder leads (leadership) and wants people around (affinity); an officer needs less of both
FOUNDER_LEADERSHIP, FOUNDER_AFFINITY = 0.65, 0.50
OFFICER_LEADERSHIP, OFFICER_AFFINITY = 0.57, 0.44
SOLO, OPEN, SEEKER = "solo", "open", "seeker"


def _weighed(values: dict[str, float], weights: dict[str, float]) -> float:
    return round(sum(w * float(values.get(k, 0.5)) for k, w in weights.items()), 3)


@dataclass(frozen=True)
class ClanLeaning:
    """The three leanings of one player."""

    #: how much it wants to be among its own people
    affinity: float = 0.5
    #: how much it wants to gather and lead them
    leadership: float = 0.5
    #: how long it stays when things go badly
    loyalty: float = 0.5

    @classmethod
    def of(cls, persona) -> "ClanLeaning":
        """From a :class:`persona.Persona`, or from anything with ``traits`` and ``motives``."""
        values = {**getattr(persona, "traits", {}), **getattr(persona, "motives", {})}
        return cls(_weighed(values, AFFINITY), _weighed(values, LEADERSHIP), _weighed(values, LOYALTY))

    def lifted(self, clan: float = 0.0, lead: float = 0.0) -> "ClanLeaning":
        """With what the player wants of the game now (the lifts of :class:`~l2_agent.aims.PlayerPlan`) on top."""
        def moved(value: float, by: float) -> float:
            return round(max(0.0, min(1.0, value + by)), 3)

        return ClanLeaning(moved(self.affinity, clan), moved(self.leadership, lead), self.loyalty)

    @property
    def kind(self) -> str:
        """``solo``: stays alone; ``open``: joins when asked by somebody it likes; ``seeker``: looks for a clan."""
        return SOLO if self.affinity < SOLO_BELOW else SEEKER if self.affinity >= SEEKS_FROM else OPEN

    @property
    def founder(self) -> bool:
        return self.leadership >= FOUNDER_LEADERSHIP and self.affinity >= FOUNDER_AFFINITY

    @property
    def officer(self) -> bool:
        return self.leadership >= OFFICER_LEADERSHIP and self.affinity >= OFFICER_AFFINITY

    def brief(self) -> dict:
        return {"affinity": self.affinity, "leadership": self.leadership, "loyalty": self.loyalty, "kind": self.kind,
                "founder": self.founder, "officer": self.officer}

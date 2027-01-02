"""
The aims: what a person may want of the game. An aim is drawn from the traits and motives of the persona
(:mod:`l2_agent.persona`), no new ones, and from what the player is good at; the events of the game satisfy it.

The weights are first guesses, to be tuned with :mod:`l2_agent.playsim` and on runs.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

#: the spread of a trait or motive over many personas (:meth:`Persona.draw`)
TRAIT_SPREAD = 0.2
#: how much being good at it adds to an aim, in the spreads of its pull, and the skill of a usual player
SKILL_PULL, SKILL_USUAL, SKILL_SPREAD = 0.35, 0.3, 0.15


@dataclass(frozen=True)
class Aim:
    """One thing to want."""

    name: str
    #: for the person who reads a report, and for the language model
    title: str
    #: trait or motive -> weight; a negative one pulls when the value is low
    weights: dict[str, float]
    #: event -> what one of it adds to the contentment with this aim (0-1)
    feeds: dict[str, float]
    #: the skill used for it, and whether it is the lack of it that pulls (an aim to learn)
    skill: str = ""
    learns: bool = False
    #: an aim that nothing in the game serves yet is given to nobody
    open: bool = True

    def pull(self, values: dict[str, float], skills: dict[str, float]) -> float:
        """How much it draws a player: 0 for a usual one, 1 for one of six, whatever the aim's weights are."""
        total = sum(w * (float(values.get(k, 0.5)) - 0.5) for k, w in self.weights.items())
        pull = total / (TRAIT_SPREAD * math.sqrt(sum(w * w for w in self.weights.values())))
        if self.skill:
            pull += (-1.0 if self.learns else 1.0) * SKILL_PULL * (skills.get(self.skill, SKILL_USUAL) - SKILL_USUAL) / SKILL_SPREAD
        return pull


FUN, TOGETHER, PEOPLE, TALKING, TRADE, CRAFT, GROWTH, WORLD, RENOWN, CONTEST = (
    "fun", "together", "people", "talking", "trade", "craft", "growth", "world", "renown", "contest")

AIMS: dict[str, Aim] = {a.name: a for a in (
    Aim(FUN, "гарно провести час",
        {"progress": -0.35, "conscientiousness": -0.3, "status": -0.2, "stability": 0.15},
        {"change": 0.12, "calm_hour": 0.25, "quest_done": 0.1, "talked": 0.03, "raid_killed": 0.2, "pet_got": 0.4, "died": -0.15}),
    Aim(TOGETHER, "грати разом", {"teamplay": 0.6, "agreeableness": 0.3, "social": 0.1},
        {"party_hour": 0.3, "met_again": 0.15, "helped": 0.05, "raid_killed": 0.3, "party_broke": -0.08}, skill="team"),
    Aim(PEOPLE, "бути серед людей", {"social": 0.6, "extraversion": 0.4},
        {"talked": 0.05, "friend": 0.25, "clan_joined": 0.4, "clan_hour": 0.08, "party_hour": 0.08}, skill="talk"),
    Aim(TALKING, "навчитися спілкуватися", {"social": 0.4, "extraversion": -0.4, "openness": 0.3},
        {"spoke_first": 0.08, "talked": 0.04, "party_asked": 0.12, "friend": 0.25, "haggled": 0.08},
        skill="talk", learns=True),
    Aim(TRADE, "торгувати", {"economy": 0.7, "risk": 0.25, "openness": 0.15},
        {"sold": 0.08, "bargain": 0.12, "haggled": 0.06, "resold": 0.15, "unsold": -0.05}, skill="trade"),
    Aim(CRAFT, "майструвати", {"economy": 0.45, "conscientiousness": 0.45, "exploration": -0.2},
        {"crafted": 0.06, "work_sold": 0.12, "work_worn": 0.2, "recipe": 0.2, "served": 0.15}, skill="craft"),
    Aim(GROWTH, "рости", {"progress": 0.8, "conscientiousness": 0.2},
        {"xp_share": 0.6, "level_up": 0.2, "gear": 0.2, "raid_killed": 0.15, "career": 0.4, "died": -0.08}, skill="fight"),
    Aim(WORLD, "побачити світ", {"exploration": 0.7, "openness": 0.3},
        {"quest_done": 0.2, "new_place": 0.2}),
    Aim(RENOWN, "стати кимось", {"status": 0.6, "extraversion": 0.25, "conscientiousness": 0.15},
        {"led_hour": 0.25, "clan_founded": 0.6, "clan_grew": 0.15, "work_worn": 0.1, "rare": 0.3, "raid_killed": 0.35}, skill="talk"),
    Aim(CONTEST, "змагатися", {"pvp": 0.7, "risk": 0.3}, {"won": 0.2}, skill="fight", open=False),
)}


@dataclass
class Wanted:
    """An aim of one player with its weight among the player's aims (they add up to 1)."""

    aim: str
    weight: float


@dataclass
class Aims:
    """One to three aims of a player: they stay for weeks."""

    wanted: list[Wanted] = field(default_factory=list)

    #: an aim this much weaker than the first is not one of the player's
    NEAR = 0.9
    MOST = 3

    @classmethod
    def of(cls, persona, skills: dict[str, float], less: dict[str, float] | None = None) -> "Aims":
        """``less``: aim -> how much its pull has faded, because nothing came of it."""
        values = {**persona.traits, **persona.motives}
        pulls = {a.name: a.pull(values, skills) - (less or {}).get(a.name, 0.0) for a in AIMS.values() if a.open}
        ranked = sorted(pulls, key=lambda n: -pulls[n])
        chosen = [n for n in ranked[:cls.MOST] if pulls[n] >= pulls[ranked[0]] - cls.NEAR]
        shares = [math.exp(pulls[n]) for n in chosen]
        return cls([Wanted(n, round(s / sum(shares), 3)) for n, s in zip(chosen, shares)])

    @property
    def names(self) -> list[str]:
        return [w.aim for w in self.wanted]

    def weight(self, aim: str) -> float:
        return next((w.weight for w in self.wanted if w.aim == aim), 0.0)

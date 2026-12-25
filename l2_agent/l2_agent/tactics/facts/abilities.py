"""
What the classes can do, from ``abilities.json`` (written by ``geo.abilities`` out of the datapack): the skills a tactic
is built on with their numbers at a character's level, HP and MP, the servitors.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

FILE = Path(__file__).with_name("abilities.json")


@dataclass(frozen=True)
class Ability:
    """One skill as a character of some level has it."""

    skill: int
    name: str
    #: taunt, stun, sleep, root, blow, spell, heal, buff, servitor, sweep (a normal attack that hits many)
    kind: str
    target: str = "one"
    power: float = 0.0
    mp: float = 0.0
    #: how far it is cast, how far around it works, how many it hits at least when so many are there
    reach: float = 0.0
    radius: float = 0.0
    targets: int = 1
    cast_s: float = 0.0
    reuse_s: float = 0.0
    lasts_s: float = 0.0
    #: how often it takes effect
    chance: float = 1.0
    magic: bool = False
    #: the weapons it needs one of
    using: frozenset[str] = frozenset()
    race: str = ""
    slot: str = ""
    #: a buff: stat -> what it multiplies it by; a servitor: its number
    raises: tuple[tuple[str, float], ...] = ()
    servitor: int = 0

    @property
    def area(self) -> bool:
        return self.targets > 1

    def usable(self, weapon: str, shield: bool) -> bool:
        return not self.using or weapon in self.using or shield and "SHIELD" in self.using


@dataclass(frozen=True)
class Servitor:
    level: int
    hp: float
    patk: float
    speed: float
    pdef: float


@lru_cache(maxsize=1)
def _table() -> dict:
    return json.loads(FILE.read_text())


def _ability(skill: int, level: int) -> Ability:
    s = _table()["skills"][str(skill)]
    row = s["at"][min(level, len(s["at"])) - 1]
    if s["kind"] == "servitor":
        return Ability(skill, s["name"], "servitor", servitor=row[0])
    if s["kind"] == "sweep":
        return Ability(skill, s["name"], "sweep", targets=row[0], using=frozenset(s["using"]))
    raises = tuple((stat, v[min(level, len(v)) - 1]) for stat, v in s.get("raises", {}).items())
    return Ability(skill, s["name"], s["kind"], s["target"], *row, s["targets"], s["cast"], s["reuse"], s["lasts"],
                   s["chance"] / 100 or 1.0, s["magic"], frozenset(s["using"]), s["race"], s["slot"], raises)


@lru_cache(maxsize=512)
def abilities(class_id: int, level: int) -> tuple[Ability, ...]:
    """What a character of the class has learnt by its level (nothing for an unknown class)."""
    known = _table()["classes"].get(str(class_id), {"skills": {}})
    out = []
    for skill, levels in known["skills"].items():
        have = [n for at, n in levels if at <= level]
        if have:
            out.append(_ability(int(skill), max(have)))
    return tuple(out)


def vitals(class_id: int, level: int) -> tuple[float, float]:
    """(HP, MP) of the class at a level, without gear and passive skills."""
    known = _table()["classes"].get(str(class_id))
    if known is None:
        return 40.0 * level, 15.0 * level
    at = min(max(level, 1), len(known["hp"])) - 1
    return float(known["hp"][at]), float(known["mp"][at])


def servitor(npc_id: int) -> Servitor | None:
    s = _table()["servitors"].get(str(npc_id))
    return Servitor(**s) if s else None


def class_name(class_id: int) -> str:
    return _table()["classes"].get(str(class_id), {}).get("name", "?")

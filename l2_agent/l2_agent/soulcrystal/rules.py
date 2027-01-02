"""
What the server makes of a soul crystal (``EnhanceYourWeapon``, ``LevelUpCrystalData.xml``, multisell 1005): plain values, read
from the knowledge service, one small book for an agent.
"""

from __future__ import annotations

from dataclasses import dataclass

#: the quest that gives a crystal of stage 0, and lets one grow: from this level, its NPCs (Jurek, Gideon, Winonin)
QUEST, LEVEL, MASTERS = 350, 40, (30115, 30194, 30856)
#: a crystal is used on a monster at this share of its HP or less, from this near; the skill it casts and what that takes
WEAK, REACH, CAST_MP, CAST_S = 0.5, 300.0, 26, 1.2
#: the page of the quest that gives each colour
COLOR_PAGE = {"red": "-09.htm", "green": "-10.htm", "blue": "-11.htm"}
#: the smiths of the towns work up to grade B, over this stage only bosses raise a crystal
TOWN_STAGES, FIELD_STAGE = 10, 10
#: how a player calls them
UA_COLORS = {"red": "червоний", "green": "зелений", "blue": "синій"}


@dataclass(frozen=True)
class Crystal:
    """A kind of crystal."""

    item_id: int
    color: str
    stage: int


@dataclass(frozen=True)
class Proc:
    """Something the weapon casts at times. ``when``: "crit" (on a critical blow) or "magic" (with a spell)."""

    when: str
    kind: str
    #: that it is cast, and that it then takes hold
    chance: float
    lands: float
    seconds: int = 0
    power: float = 0.0
    stats: tuple[tuple[str, str, float, str], ...] = ()


@dataclass(frozen=True)
class Ability:
    """One special ability one weapon can get, and what the smith asks for it."""

    weapon: int
    product: int
    crystal: int
    gem: int
    gems: int
    adena: int
    name: str
    #: (stat, "add" or "mul", value, when it holds: "", "hp60", "behind")
    stats: tuple[tuple[str, str, float, str], ...]
    procs: tuple[Proc, ...]
    #: the list of the Blacksmith of Mammon, "": any smith of a town does it
    mammon: str = ""

    @property
    def idle(self) -> bool:
        """It does nothing on this server (Light, Towering Blow...)."""
        return not self.stats and not self.procs


def ability(raw: dict) -> Ability:
    """An entry of the service's list."""
    def stats(rows) -> tuple:
        return tuple((s, op, float(v), when) for s, op, v, when in rows)

    return Ability(raw["weapon"], raw["product"], raw["crystal"], raw["gems"][0], raw["gems"][1], raw["adena"], raw["name"], stats(raw["stats"]),
                   tuple(Proc(p["when"], p["kind"], p["chance"], p["lands"], p["seconds"], p.get("power", 0.0), stats(p.get("stats", ())))
                         for p in raw["procs"]), raw.get("mammon", ""))


class SoulRules:
    """The book: crystals, monsters, smiths."""

    def __init__(self, raw: dict):
        self._ids = {color: tuple(ids) for color, ids in raw["crystals"].items()}
        self.crystals = {i: Crystal(i, color, n) for color, ids in self._ids.items() for n, i in enumerate(ids)}
        #: npc id -> it raises crystals up to this stage, and the chance of it
        self.monsters = {int(i): (int(most), percent / 100) for i, (most, percent) in raw["monsters"].items()}
        #: npc id -> the stages it raises, the chance, whether for the whole party
        self.bosses = {int(i): (tuple(stages), percent / 100, bool(whole)) for i, (stages, percent, whole) in raw["bosses"].items()}
        self.from_level, self.hours = tuple(raw["from_level"]), tuple(raw.get("hours") or ())
        self.smiths, self.mammon = frozenset(raw["smiths"]), int(raw["mammon"])
        self.trader = int(raw["trader"]["npc"])
        self.offers = {int(i): {int(k): int(n) for k, n in needs} for i, needs in raw["trader"]["offers"]}
        #: how many kinds of weapons take the crystal
        self.takers = {int(i): int(n) for i, n in raw["takers"].items()}

    def id_of(self, color: str, stage: int) -> int:
        return self._ids[color][stage]

    def next(self, item_id: int) -> int | None:
        """What the crystal grows into."""
        c = self.crystals[item_id]
        return self._ids[c.color][c.stage + 1] if c.stage + 1 < len(self._ids[c.color]) else None

    def raises(self, npc_id: int, item_id: int) -> float:
        """The chance that the monster's death makes the crystal grow."""
        most, chance = self.monsters.get(int(npc_id), (-1, 0.0))
        return chance if item_id in self.crystals and self.crystals[item_id].stage <= most else 0.0

    def carried(self, items: list[dict]) -> dict[int, int]:
        """The crystals among entries of a bag: item id -> how many."""
        out: dict[int, int] = {}
        for i in items:
            if i["item_id"] in self.crystals:
                out[i["item_id"]] = out.get(i["item_id"], 0) + int(i.get("count") or 1)
        return out

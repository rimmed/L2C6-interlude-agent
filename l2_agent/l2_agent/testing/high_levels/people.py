"""
Who plays on the levels 40-78: buyers of the four grades, two crafters for each of them, novices for the academies, and
the clans of the buyers. Only planned here; :mod:`.make` and :mod:`.clans` do it on the server.
"""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass, field, replace

from ...clan.charter import clan_name
from ...fleet import RACE_CLASSES
from ...market.places import MARKETS
from ...nicks import nick
from ...regions import BOW, race_of, trait_of
from .. import crowd
from .grants import Grant, grants
from .kit import ADENA, GRADES, PURSE, Kit, grade_for, weapon_of

#: accounts of this run only: the others (ptlr, pty, pt2c ...) are not touched
PREFIX = "pthl"
BUYERS = {"C": 25, "B": 25, "A": 25, "S": 20}
NOVICES, NOVICE_LEVELS = 12, (20, 39)
#: the crafters sell here, so here everybody begins, on a square this wide
TOWN, SQUARE = "Giran", 400
RACE_NAMES = dict(enumerate(RACE_CLASSES))
#: what the second classes become from level 76 on
THIRD = {2: 88, 3: 89, 5: 90, 6: 91, 8: 93, 9: 92, 12: 94, 13: 95, 14: 96, 16: 97, 17: 98, 20: 99, 21: 100, 23: 101, 24: 102,
         27: 103, 28: 104, 30: 105, 33: 106, 34: 107, 36: 108, 37: 109, 40: 110, 41: 111, 43: 112, 46: 113, 48: 114,
         51: 115, 52: 116, 55: 117, 57: 118}
THIRD_LEVEL = 76
HEALERS = (16, 30, 43)
#: in every grade: the healers, and who fights with what its crafters make (tanks and singers fight with one hand, of the
#: two-handed swords and the fists each class but one has no use)
ALWAYS = {"C": (*HEALERS, 46, 46, 46), "B": (*HEALERS, 48, 48, 48), "A": (*HEALERS, 5, 21), "S": (*HEALERS, 5, 21)}
#: a Warsmith is a crafter
CRAFTER = 57


@dataclass
class Veteran:
    """One character of level 40 and more."""

    account: str
    name: str
    class_id: int
    level: int
    town: str
    x: int
    y: int
    z: int
    grade: str
    adena: int
    #: the thing of a grade below that it wants to replace (``kit``), "": none
    weaker: str = ""
    #: a crafter: which of the two of its grade
    dwarf: int = 0
    #: has what this crafter of its grade lacks for sale
    sells: int = 0

    @property
    def race(self) -> str:
        return RACE_NAMES[race_of(self.class_id)]

    @property
    def mage(self) -> bool:
        return trait_of(self.class_id).mystic

    @property
    def kit(self) -> Kit:
        return Kit(self.class_id, self.grade, self.weaker)

    @property
    def grant(self) -> Grant | None:
        return grants()[self.grade, self.dwarf] if self.dwarf else None

    def things(self) -> dict[int, int]:
        """All it gets but the shots, which take what is left of the load."""
        out: dict[int, int] = {}
        for item_id in self.kit.worn():
            out[item_id] = out.get(item_id, 0) + 1
        more = [self.kit.supplies(), {ADENA: self.adena}]
        if self.grant is not None:
            more.append(self.grant.items)
        if self.sells:
            more.append(grants()[self.grade, self.sells].sold_by_others)
        for things in more:
            for item_id, count in things.items():
                out[item_id] = out.get(item_id, 0) + count
        return out


@dataclass
class ClanSeed:
    """A clan as it stands when the run begins."""

    name: str
    level: int
    leader: str  # account
    members: list[str] = field(default_factory=list)
    #: the leader's skill points: for the next level, for skills
    sp: int = 0
    reputation: int = 0
    #: adena and things (item id -> count) in the clan's warehouse: the leader puts them there
    bank: dict[int, int] = field(default_factory=dict)
    #: what the leader has with it: the items the clan's skills cost
    leader_has: dict[int, int] = field(default_factory=dict)


@dataclass(frozen=True)
class ClanPlan:
    """What a clan is to try, as levels of the people it needs for that."""

    level: int
    leader: tuple[int, int]
    #: so many of these levels, the others up to ``size`` of ``others``
    core: tuple[int, tuple[int, int]]
    others: tuple[int, int]
    size: int = 10
    sp: int = 0
    reputation: int = 0
    bank: dict = field(default_factory=dict)
    leader_has: dict = field(default_factory=dict)


CLANS = (
    ClanPlan(2, (58, 64), (5, (58, 64)), (52, 64), sp=350_000),  # Blood Marks of Dragon Valley for level 3
    ClanPlan(3, (50, 57), (5, (45, 57)), (40, 57), sp=1_000_000),  # quest 501 for level 4
    ClanPlan(4, (65, 75), (6, (61, 75)), (61, 75), sp=2_500_000),  # quest 503 for level 5
    ClanPlan(5, (76, 78), (6, (70, 78)), (66, 78), reputation=12_000, bank={ADENA: 30_000_000},
             leader_has=dict.fromkeys(range(8160, 8177), 10)),  # skills, alliances, a hall
)


def _names(accounts: list[str], used: set[str]) -> dict[str, str]:
    out = {}
    for account in accounts:
        name, tries = nick(account), 0
        while name.lower() in used:
            tries += 1
            name = nick(f"{account}/{tries}")
        used.add(name.lower())
        out[account] = name
    return out


def classes_of(grade: str, count: int, rng: random.Random) -> list[int]:
    """
    ``count`` classes for a grade, by level: those of ALWAYS, then no class twice before every one is there; the healers
    evenly over the levels, so that every party and clan finds one.
    """
    pool = [c for c in THIRD if c != CRAFTER and c not in ALWAYS[grade]]
    out = [*ALWAYS[grade], *rng.sample(pool, k=min(count - len(ALWAYS[grade]), len(pool)))][:count]
    out += rng.choices(pool, k=count - len(out))
    healers, rest = [c for c in out if c in HEALERS], [c for c in out if c not in HEALERS]
    rng.shuffle(healers)
    rng.shuffle(rest)
    out = rest
    for i, c in enumerate(healers):
        out.insert(int((i + 0.5) * count / len(healers)), c)
    return [THIRD[c] for c in out] if GRADES[grade].levels[0] >= THIRD_LEVEL else out


def buyers(rng: random.Random) -> list[Veteran]:
    """The buyers without account, name and place: levels evenly over the grade, half of them with half of the adena."""
    out = []
    for grade, count in BUYERS.items():
        low, high = GRADES[grade].levels
        lacks: dict[str, int] = {}
        for i, class_id in enumerate(classes_of(grade, count, rng)):
            # each of the crafted things finds buyers: what fewest lack so far, the weapon and the armor before the necklace
            weaker = min(Kit.may_lack(class_id, grade), key=lambda what: lacks.get(what, 0))
            lacks[weaker] = lacks.get(weaker, 0) + 1
            out.append(Veteran("", "", class_id, low + i * (high - low + 1) // count, TOWN, 0, 0, 0, grade,
                               PURSE[grade] // (1 + i % 2), weaker, sells=i + 1 if i < 2 else 0))
    return out


def plan(seed: int = 40, taken: set[str] | None = None, ground=None, taken_clans: set[str] | None = None,
         prefix: str = PREFIX) -> tuple[list[Veteran | crowd.Resident], list[ClanSeed]]:
    """Everybody and the clans; no name twice nor one of ``taken`` (in any case)."""
    rng = random.Random(seed)
    people = buyers(rng)
    people += [Veteran("", "", g.class_id, g.level, TOWN, 0, 0, 0, g.grade, PURSE[g.grade], dwarf=g.dwarf)
               for g in grants().values()]
    accounts = [f"{prefix}{i:03d}" for i in range(1, len(people) + 1)]
    used = {t.lower() for t in taken or ()}
    names = _names(accounts, used)
    for account, p in zip(accounts, people):
        assert grade_for(p.level) == p.grade, p
        p.account, p.name = account, names[account]
        p.x, p.y, p.z = crowd._place(MARKETS[p.town], rng, ground, SQUARE)
    novices = crowd.plan(NOVICES, prefix, seed, used, ground, NOVICE_LEVELS, len(people) + 1)
    return [*people, *novices], clans([p for p in people if not p.dwarf], rng, taken_clans or set())


def clans(people: list[Veteran], rng: random.Random, taken: set[str]) -> list[ClanSeed]:
    """The clans of :data:`CLANS`, everybody in one at most; a healer in each."""
    free, out = list(people), []

    def pick(levels: tuple[int, int], wish=lambda p: True) -> Veteran:
        fit = [p for p in free if levels[0] <= p.level <= levels[1]]
        chosen = rng.choice([p for p in fit if wish(p)] or fit)
        free.remove(chosen)
        return chosen

    def heals(p: Veteran) -> bool:
        return p.class_id in HEALERS or p.class_id in {THIRD[h] for h in HEALERS}

    for c in CLANS:
        leader = pick(c.leader, lambda p: not heals(p))
        core, levels = c.core
        members = [pick(levels) for _ in range(core)]
        if not any(map(heals, members)):
            members.append(pick(c.others, heals))
        members += [pick(c.others) for _ in range(c.size - 1 - len(members))]
        name = clan_name(rng, taken | {s.name for s in out})
        out.append(ClanSeed(name, c.level, leader.account, [m.account for m in members], c.sp, c.reputation,
                            dict(c.bank), dict(c.leader_has)))
    return out


def trial(people, seeds: list[ClanSeed]) -> tuple[list[Veteran], list[ClanSeed]]:
    """
    A few of the plan to try it with, who stay a part of it: the first clan's leader and three of its members, two buyers
    each of C and S, one more of B and A where the clan has none, and the first crafter of B. The clan is the same one, with
    fewer members: the whole plan goes on from there.
    """
    by = {p.account: p for p in people}
    seed = seeds[0]
    chosen = [by[seed.leader]]

    def wanted(p: Veteran) -> tuple:
        """First a kind nobody of the chosen is (healer, archer, caster), then a grade with fewer."""
        kinds = {_kind(q) for q in chosen}
        return _kind(p) in kinds, sum(q.grade == p.grade for q in chosen), p.account

    members = [by[a] for a in seed.members]
    for _ in range(3):
        chosen.append(min((p for p in members if p not in chosen), key=wanted))
    inside = [p.account for p in chosen[1:]]
    clanless = [p for p in people if isinstance(p, Veteran) and not p.dwarf
                and not any(p.account in (s.leader, *s.members) for s in seeds)]
    for grade in "CSBA":
        while sum(p.grade == grade for p in chosen) < (2 if grade in "CS" else 1):
            chosen.append(min((p for p in clanless if p.grade == grade and p not in chosen), key=wanted))
    chosen.append(next(p for p in people if getattr(p, "dwarf", 0) == 1 and p.grade == "B"))
    return sorted(chosen, key=lambda p: p.account), [replace(seed, members=inside)]


def _kind(p: Veteran) -> str:
    second = {v: k for k, v in THIRD.items()}.get(p.class_id, p.class_id)
    return "healer" if second in HEALERS else "archer" if weapon_of(second) == BOW else "caster" if p.mage else "fighter"


def dump(people, seeds) -> tuple[list[dict], list[dict]]:
    return [asdict(p) for p in people], [asdict(s) for s in seeds]


def load(people: list[dict], seeds: list[dict]) -> tuple[list[Veteran | crowd.Resident], list[ClanSeed]]:
    """The plan as it was written; JSON has the item ids as text."""
    def ids(things: dict) -> dict[int, int]:
        return {int(i): n for i, n in things.items()}

    return ([Veteran(**p) if "grade" in p else crowd.Resident(**p) for p in people],
            [ClanSeed(**{**s, "bank": ids(s["bank"]), "leader_has": ids(s["leader_has"])}) for s in seeds])

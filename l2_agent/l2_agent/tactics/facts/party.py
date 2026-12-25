"""
What a party can do, whoever is in it: how much it hits one monster and many, who stands in front and for how long, who
calls, holds, puts to sleep or heals. Nothing here asks for the name of a class: a member is its skills
(:mod:`abilities`) and its numbers.

Its own numbers a character knows; the others tell class, level, HP and the weapon in hand, the rest is an estimate from
the party logs (a character of level 46-51 in C grade gear), raised by the buffs the party has.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property

from ...roles import role_of
from ...rooms.comfort import SHOTS, SWING, Member
from ...rooms.table import Mob
from .abilities import Ability, abilities, class_name, servitor, vitals

#: per level without buffs: P. Atk. of a fighter and of a mystic, P. Def. in armour and in a robe, M. Atk. (party logs)
PATK, PATK_MYSTIC, PDEF, PDEF_ROBE, MATK, MATK_FIGHTER = 7.4, 5.1, 10.8, 8.0, 6.5, 2.5
#: attack speed and casting speed without buffs; what a shield adds to the defence of the one who carries it
SPEED, CASTING, SHIELD = 375.0, 350.0, 1.17
#: a tank hits less than a fighter, its gear is for defence
TANK_ATTACK = 0.8
#: more MP than this share of HP: a mystic
MYSTIC = 0.5
#: a skill's base casting speed; a spiritshot shortens a cast and doubles the force of a spell
BASE_CASTING, SHOT_CAST, SPELL, SHOT_SPELL = 333.0, 0.7, 91.0, 2.0
#: a healer's time goes into heals this much: it looks, turns, stands up (estimate)
HEALS_FOR = 0.3
#: a caster's time goes into spells this much: it turns, runs up, is interrupted (estimate)
CASTS_FOR = 0.75
#: a supporter without spells of attack strikes with its weapon now and then (the Warcryer of the log 20004: 0.4)
STRIKES_FOR = 0.4
#: a spell one lives on gives at least so much power for a point of MP (the life drains of the supporters give less)
POWER_FOR_MP = 0.7
#: buffs that last less than this are danced or sung again and again: so many of one member at once
SHORT_S, DANCES = 300.0, 3
#: a servitor this many levels below its master is of no use in front
PET_BEHIND = 8
#: each further monster under a sweeping blow gets less
SWEEP_FIRST, SWEEP_NEXT = 0.85, 1 / 1.15
#: a tactic may leave the one in front with this share of HP at least when the rules guess what it survives
SURVIVES = 0.2


@dataclass(frozen=True)
class Fighter:
    """One of the party, or a servitor."""

    member: Member
    class_id: int = 0
    abilities: tuple[Ability, ...] = ()
    weapon: str = ""
    max_mp: float = 0.0
    matk: float = 0.0
    casting: float = CASTING
    mystic: bool = False
    pet: Fighter | None = None
    is_pet: bool = False

    @property
    def object_id(self) -> int:
        return self.member.object_id

    @property
    def name(self) -> str:
        return "servitor" if self.is_pet else class_name(self.class_id)

    @property
    def healer(self) -> bool:
        return self.member.role == "healer"

    @property
    def tank(self) -> bool:
        return self.member.role == "tank"

    @property
    def shoots(self) -> bool:
        return self.weapon == "BOW"

    @property
    def sturdy(self) -> bool:
        """It can stand in front."""
        return not (self.healer or self.shoots or self.casts)

    def has(self, kind: str, area: bool | None = None) -> Ability | None:
        """The strongest usable skill of a kind (of one target, of many, of any)."""
        fit = [a for a in self.abilities if a.kind == kind and (area is None or a.area == area) and not a.race
               and a.usable(self.weapon, self.tank)]
        return max(fit, key=lambda a: (a.targets, a.power, a.reach), default=None)

    def cast_s(self, a: Ability) -> float:
        return a.cast_s * BASE_CASTING / self.casting * SHOT_CAST if a.magic else a.cast_s

    def reuse_s(self, a: Ability) -> float:
        return max(a.reuse_s * (BASE_CASTING / self.casting if a.magic else 1.0), self.cast_s(a), 0.5)

    def blow(self, a: Ability, m: Mob) -> float:
        """What one use of a damage skill takes off a monster."""
        if a.kind == "spell":
            return SPELL * self.matk ** 0.5 * SHOT_SPELL * a.power / max(m.mdef or m.pdef * 0.8, 1.0)
        return SWING * (self.member.patk * SHOTS + a.power) / max(m.pdef, 1)

    @property
    def casts(self) -> bool:
        """It lives on its spells, not on a weapon."""
        return self.mystic and not self.healer and any(self._rotation)

    @cached_property
    def _rotation(self) -> list[Ability]:
        """The spells at one target, the best for its time first."""
        single = [a for a in self.abilities if a.kind == "spell" and not a.area and not a.race and a.reach >= 400
                  and a.power >= POWER_FOR_MP * a.mp]
        single.sort(key=lambda a: -a.power / max(self.cast_s(a), 0.5))
        # the old spells of the first class are left alone
        return [a for a in single if single and a.power >= 0.4 * single[0].power]

    def single(self, m: Mob) -> tuple[float, float]:
        """(damage, MP) a second at one monster."""
        if self.healer:
            return 0.0, 0.0
        if not self.casts:
            return self.member.hurts(m) * (STRIKES_FOR if self.mystic else 1.0), 0.0
        left, damage, mp = CASTS_FOR, 0.0, 0.0
        for a in self._rotation:
            share = min(self.cast_s(a) / self.reuse_s(a), left)
            each = share / max(self.cast_s(a), 0.5)
            damage, mp, left = damage + each * self.blow(a, m), mp + each * a.mp, left - share
            if left <= 0.01:
                break
        return damage, mp

    def many(self, m: Mob, n: int) -> tuple[float, float, float]:
        """
        ``n`` gathered monsters: (damage a second at the one all hit, at all of them together, MP a second). The skills
        that hit many are used as often as they are ready, the time between goes on as ever.
        """
        one, mp = self.single(m)
        spread = 0.0
        sweep = self.has("sweep")
        if sweep is not None and one:
            shares, last = 1.0, SWEEP_FIRST
            for _ in range(min(n, sweep.targets) - 1):
                shares, last = shares + last, last * SWEEP_NEXT
            spread, one = one * shares, 0.0
        busy = 0.0
        for a in sorted((a for a in self.abilities if a.kind in ("blow", "spell", "stun") and a.area and a.power and not a.race
                         and a.usable(self.weapon, self.tank) and (a.kind == "spell") == self.casts),
                        key=lambda a: -a.power):
            if busy > 0.6 or self.healer:
                break
            every = self.reuse_s(a)
            spread += self.blow(a, m) * min(n, a.targets) / every
            mp += a.mp / every
            busy += self.cast_s(a) / every
        return one * (1 - busy), spread, mp

    @property
    def heal(self) -> tuple[float, float]:
        """(HP a second for another, HP for a point of MP)."""
        fit = [a for a in self.abilities if a.kind == "heal" and a.target in ("one", "party") and a.magic]
        if not fit or not self.mystic or self.casts:
            return 0.0, 1.0
        best = max(fit, key=lambda a: a.power / self.reuse_s(a))
        rate = sum(sorted((a.power / max(self.reuse_s(a), 2.0) for a in fit), reverse=True)[:2])
        return rate * HEALS_FOR, best.power / max(best.mp, 1.0)

    @property
    def mends_pet(self) -> tuple[float, float]:
        """The same for its own servitor."""
        fit = [a for a in self.abilities if a.kind == "heal" and a.target == "servitor"]
        if not fit:
            return 0.0, 1.0
        a = max(fit, key=lambda a: a.power)
        return a.power / self.reuse_s(a) * HEALS_FOR, a.power / max(a.mp, 1.0)


@dataclass(frozen=True)
class Seat:
    """What is known of a member before a fight: 0 for what is not."""

    class_id: int
    level: int
    object_id: int = 0
    weapon: str = ""
    max_hp: float = 0.0
    max_mp: float = 0.0
    #: with the buffs it has: only of oneself
    patk: float = 0.0
    speed: float = 0.0
    pdef: float = 0.0
    matk: float = 0.0
    casting: float = 0.0


def _raised(who: Seat, givers: list[Seat], pet: bool = False) -> dict[str, float]:
    """Stat -> what the buffs of the party multiply it by: one of a slot, a few of those that are danced again and again."""
    slots: dict[str, Ability] = {}
    worth = lambda a: max(v for _, v in a.raises)
    for g in givers:
        own, short = g is who and not pet, []
        for a in abilities(g.class_id, g.level):
            if a.kind != "buff" or a.target == "self" and not own or pet and a.target != "one" or not a.usable(g.weapon, False):
                continue
            if a.lasts_s < SHORT_S:
                short.append(a)
            elif a.slot not in slots or worth(a) > worth(slots[a.slot]):
                slots[a.slot] = a
        for a in sorted(short, key=lambda a: -worth(a))[:DANCES]:
            slots.setdefault(a.slot, a)
    out: dict[str, float] = {}
    for a in slots.values():
        for stat, v in a.raises:
            out[stat] = out.get(stat, 1.0) * v
    return out


def _fighter(seat: Seat, seats: list[Seat]) -> Fighter:
    more, known = _raised(seat, seats), abilities(seat.class_id, seat.level)
    get = lambda stat: more.get(stat, 1.0)
    hp, mp = vitals(seat.class_id, seat.level)
    mystic, role, n = mp > MYSTIC * hp, role_of(seat.class_id), seat.level
    role = "dps" if role == "spoiler" else role
    hp = seat.max_hp or hp * get("maxHp")
    tank = role == "tank"
    patk = seat.patk or n * (PATK_MYSTIC if mystic else PATK) * (TANK_ATTACK if tank else 1.0) * get("pAtk")
    pdef = seat.pdef or n * (PDEF_ROBE if mystic else PDEF) * (SHIELD if tank else 1.0) * get("pDef")
    member = Member(seat.object_id, n, role, hp, hp, patk, seat.speed or SPEED * get("pAtkSpd"), pdef)
    pet, best = None, None
    for a in known:
        s = servitor(a.servitor) if a.kind == "servitor" else None
        if s is not None and s.level >= n - PET_BEHIND and (best is None or s.hp * s.patk > best.hp * best.patk):
            best = s
    if best is not None:
        up = _raised(seat, seats, pet=True)
        pet = Fighter(Member(-seat.object_id, best.level, "dps", best.hp * up.get("maxHp", 1.0), best.hp * up.get("maxHp", 1.0),
                             best.patk * up.get("pAtk", 1.0), best.speed * up.get("pAtkSpd", 1.0), best.pdef * up.get("pDef", 1.0)),
                      is_pet=True)
    return Fighter(member, seat.class_id, known, seat.weapon, seat.max_mp or mp,
                   seat.matk or n * (MATK if mystic else MATK_FIGHTER) * get("mAtk"),
                   seat.casting or CASTING * get("mAtkSpd"), mystic, pet)


@dataclass(frozen=True)
class PartyProfile:
    """The party as a whole."""

    fighters: tuple[Fighter, ...]

    @classmethod
    def of(cls, seats: list[Seat]) -> PartyProfile:
        seats = [s if s.object_id else Seat(**{**vars(s), "object_id": i + 1}) for i, s in enumerate(seats)]
        return cls(tuple(_fighter(s, seats) for s in seats))

    @property
    def everyone(self) -> list[Fighter]:
        """The members and their servitors."""
        return [*self.fighters, *(f.pet for f in self.fighters if f.pet is not None)]

    @cached_property
    def front(self) -> Fighter:
        """Who the monsters are on: a tank, the toughest who fights hand to hand, a servitor, the toughest of all."""
        tough = lambda f: f.member.max_hp * f.member.pdef
        for group in ([f for f in self.fighters if f.tank], [f for f in self.fighters if f.sturdy and not f.mystic],
                      [f for f in self.everyone if f.is_pet], [f for f in self.fighters if f.sturdy],
                      [f for f in self.fighters if not f.healer]):
            if group:
                return max(group, key=tough)
        return max(self.fighters, key=tough)

    def who(self, kind: str, area: bool | None = None) -> tuple[Fighter, Ability] | None:
        """Who has the best skill of a kind."""
        found = [(f, a) for f in self.fighters if (a := f.has(kind, area)) is not None]
        return max(found, key=lambda x: (x[1].targets, x[1].lasts_s * x[1].chance, x[0] is self.front), default=None)

    @property
    def shooters(self) -> list[Fighter]:
        """Who hits from afar."""
        return [f for f in self.fighters if f.shoots or f.casts]

    @cached_property
    def hits_at_once(self) -> int:
        """So many monsters the blows of one of us reach together."""
        reach = [a.targets for f in self.fighters if not f.healer for k in ("sweep", "blow", "spell")
                 if (a := f.has(k, True)) is not None and (k != "spell" or f.casts)]
        return max(reach, default=1)

    @cached_property
    def heals(self) -> tuple[float, float]:
        """(HP a second for the one in front, HP for a point of MP)."""
        found = [f.heal for f in self.fighters if f is not self.front]
        found += [f.mends_pet for f in self.fighters if f.pet is not None and f.pet is self.front]
        rate = sum(r for r, _ in found)
        return rate, sum(r * e for r, e in found) / rate if rate else 1.0

    @cached_property
    def healing_mp(self) -> float:
        """MP of those who heal the one in front."""
        front = self.front
        return sum(f.max_mp for f in self.fighters if f is not front and f.heal[0] or f.pet is front and f.mends_pet[0])

    def single(self, m: Mob) -> float:
        """Damage a second at one monster."""
        return sum(f.single(m)[0] for f in self.everyone)

    def many(self, m: Mob, n: int) -> tuple[float, float]:
        """(damage a second at the one all hit, at ``n`` gathered ones together)."""
        found = [f.many(m, n) for f in self.everyone]
        return sum(f[0] for f in found), sum(f[1] for f in found)

    def survives(self, mobs: list[Mob]) -> bool:
        """A first guess whether the one in front outlives so many at once; the forecast tells it better."""
        if not mobs:
            return True
        kind, n = mobs[0], len(mobs)
        one, all_ = self.many(kind, n) if self.hits_at_once >= 3 and n >= 3 else (self.single(kind), 0.0)
        over = sum(m.hp for m in mobs) / max(one + all_, 0.1)
        blows = sum(self.front.member.takes(m) for m in mobs)
        # one after the other: half of them on average; together: all of them to the end
        blows *= 0.5 * (1 + 1 / n) if not all_ else 1.0 - 0.4 * one / (one + all_)
        hp = self.front.member.max_hp * (1 - SURVIVES)
        return blows * over <= hp + self.heals[0] * over

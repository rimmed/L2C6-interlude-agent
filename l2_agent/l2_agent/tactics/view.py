"""
The fight as one character sees it: the monsters in it, who hits whom, how long each stands.

:class:`View` is a picture of one moment and knows nothing of a session: the choice of the target is worked out on it,
in the game as well as over a log (``testing/target_replay.py``). :class:`FightView` keeps what the packets tell of the
blows and takes the pictures.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

from l2_client import packets
from l2_client.packets import GameServerPacket as G
from l2_client.tools.data import npc_data, skill_data

from ..raid.book import kind as raid_kind
from ..roles import heals, role_of, taunts as turns
from ..rooms.comfort import Member
from ..rooms.table import Mob, mob
from ..servitors import owners
from .menders import mender

#: a blow counts for so long: the monster is in the fight, and on the one it hit
FIGHT_S, ON_S = 8.0, 6.0
#: the target of another player counts this long after it chose it
TARGET_S = 60.0
#: a sleeper wakes by itself after about this long at the latest
SLEEP_S = 30.0
#: running, units a second; what a blow reaches
RUN, REACH = 120.0, 80.0
#: what the potions of another player give it a second: whether it has any is not known (a Greater one gives 50)
OTHERS_DRINK = 25.0
#: a monster that heals the others is worth going for within this distance: no run through the next pack
MENDER_FAR = 600.0
#: what the CON of the monsters (43, but for few) makes of their HP in the templates
HP_BY_CON = 1.58


@dataclass(frozen=True)
class Foe:
    """A monster of the fight."""

    object_id: int
    kind: Mob
    #: HP left, as a number
    hp: float
    #: which of us it hits (0: nobody yet) and who of us has hit it
    on: int = 0
    by: frozenset[int] = frozenset()
    #: how far it is from each of us
    far: dict[int, float] = field(default_factory=dict)
    asleep: bool = False
    #: no way to it a moment ago
    barred: bool = False

    @property
    def fought(self) -> bool:
        return bool(self.on or self.by)


@dataclass(frozen=True)
class Ally:
    """One of us."""

    member: Member
    target: int = 0
    mp: float = 1.0
    #: seconds until it can turn a monster to itself (Aggression), ``None``: never
    taunts: float | None = None
    #: HP a second its healing potions give while it drinks (of the others an estimate)
    drinks: float = 0.0

    @property
    def object_id(self) -> int:
        return self.member.object_id

    @property
    def hp(self) -> float:
        return self.member.hp

    @property
    def share(self) -> float:
        return self.member.hp / max(self.member.max_hp, 1.0)


@dataclass(frozen=True)
class View:
    """The fight at one moment."""

    now: float
    me: int
    allies: dict[int, Ally]
    foes: dict[int, Foe]
    #: who leads the fight: the tank, without one the leader, if that is no fighter the strongest one
    front: int
    #: what the fights so far made of the formulas: damage done, damage taken
    deals: float = 1.0
    hurts: float = 1.0

    def on(self, ally: int) -> list[Foe]:
        return [f for f in self.foes.values() if f.on == ally]

    def power(self, ally: int, foe: Foe) -> float:
        """Its damage a second to a monster."""
        return self.allies[ally].member.hurts(foe.kind) * self.deals

    def blow(self, foe: Foe, ally: int) -> float:
        """What a monster does to one of us a second."""
        return self.allies[ally].member.takes(foe.kind) * self.hurts

    def mends(self, by: Foe, foe: Foe) -> float:
        """HP a second one monster gives another by its heals: its leader most of all; 0 when we would not get at it."""
        kind = mender(by.kind.npc_id)
        if kind is None or by is foe or by.asleep or by.barred or by.far.get(self.me, 0.0) > MENDER_FAR:
            return 0.0
        apart = max((abs(d - foe.far[a]) for a, d in by.far.items() if a in foe.far), default=0.0)  # at the least
        return kind.gives(foe.kind.npc_id) if apart <= kind.reach else 0.0

    def time_to_kill(self, foe: Foe, who) -> float:
        power = sum(self.power(a, foe) for a in who if a in self.allies)
        return foe.hp / power if power > 0 else math.inf

    @property
    def shared(self) -> int:
        """What the one in front fights, 0: nothing yet."""
        front = self.allies.get(self.front)
        foe = self.foes.get(front.target) if front is not None else None
        return foe.object_id if foe is not None and foe.fought else 0


def front_of(allies: dict[int, Ally], leader: int = 0) -> int:
    """Who leads a fight: the same answer for everybody who sees the same party."""
    here = [a for a in allies.values() if a.hp > 0]
    tanks = sorted(a.object_id for a in here if a.member.role == "tank")
    if tanks:
        return tanks[0]
    if any(a.object_id == leader and a.member.role != "healer" for a in here):
        return leader
    fighters = [a for a in here if a.member.role != "healer"] or here
    # the others tell neither P. Atk. nor weapon: level and HP, which everybody sees the same
    return min(fighters, key=lambda a: (-a.member.level, -a.member.max_hp, a.object_id)).object_id if fighters else 0


def taken_for(foes: dict[int, Foe], front: int) -> dict[int, Foe]:
    """A monster we hit that has shown no target yet hits back: the one in front if it struck it, else the nearest who did."""
    out = {}
    for oid, f in foes.items():
        if not f.on and f.by and not f.asleep:
            f = replace(f, on=front if front in f.by else min(f.by, key=lambda a: (f.far.get(a, math.inf), a)))
        out[oid] = f
    return out


def puts_to_sleep(skill: int) -> bool:
    skill_data.load_skill_data()
    attrs = skill_data.skill_attrs(skill)
    return attrs is not None and "Sleep" in attrs.effects


def roots(skill: int) -> bool:
    skill_data.load_skill_data()
    attrs = skill_data.skill_attrs(skill)
    return attrs is not None and "Root" in attrs.effects


class FightView:
    """What a session tells of the fight."""

    def __init__(self, session):
        self.session = session
        #: monster -> (which of us it hit, when)
        self.on_us: dict[int, tuple[int, float]] = {}
        #: monster -> who of us hit it -> when
        self.hit: dict[int, dict[int, float]] = {}
        self._sleeps: dict[int, float] = {}
        #: monster -> (who of us cast hate on it last, when)
        self.turned: dict[int, tuple[int, float]] = {}
        #: who fights with soulshots (:class:`..rooms.shots.ShotWatch`), ``None``: not known, taken for granted
        self.shots = None
        #: monster -> what the others took off it since its HP was last told (the server tells that of our target only)
        self._taken: dict[int, float] = {}
        self._told: dict[int, tuple[float, float]] = {}
        self._looked_at = 0.0
        #: monster -> when it was first seen in a picture (for the journal)
        self.since: dict[int, float] = {}

    # -- the packets ------------------------------------------------------------------------------------------------

    def listen(self, body: bytes, now: float) -> None:
        """Session listener: who hits whom."""
        if body[0] == G.ATTACK:
            attack = packets.parse_attack(body)
            if attack:
                self.blow(attack["attacker_id"], [h[0] for h in attack["hits"]], now)
        elif body[0] == G.MAGIC_SKILL_USE:
            cast = packets.parse_magic_skill_use(body)
            if cast and cast["caster_id"] != cast["target_id"]:
                self.blow(cast["caster_id"], [cast["target_id"]], now)
                if cast["caster_id"] in self.us() and turns(cast["skill_id"]):
                    self.turned[cast["target_id"]] = (cast["caster_id"], now)
                if self._known(cast["target_id"]) and puts_to_sleep(cast["skill_id"]):
                    self._sleeps[cast["target_id"]] = now + SLEEP_S

    def _known(self, oid: int) -> bool:
        s = self.session
        return oid in s.npcs or oid in s.char.radar.entries or oid in s.world._ignored_entries

    def us(self) -> set[int]:
        party = getattr(self.session, "party", None)
        return {self.session.char.object_id, *(party.members if party is not None else ())}

    def blow(self, attacker: int, targets: list[int], now: float) -> None:
        """A blow or a cast; what a servitor of us does and suffers counts as its owner's: so we defend it too."""
        us, whose = self.us(), owners(self.session)
        attacker = whose.get(attacker, attacker)
        for t in dict.fromkeys(whose.get(t, t) for t in targets):
            if attacker in us and self._known(t):
                self.hit.setdefault(t, {})[attacker] = now
                self._sleeps.pop(t, None)
            elif t in us and self._known(attacker):
                self.on_us[attacker] = (t, now)
                self._sleeps.pop(attacker, None)

    def forget(self, now: float) -> None:
        """A killed monster is over at once, one nobody fights any more after a while."""
        npcs = self.session.npcs
        gone = lambda m: m not in npcs or npcs[m].dead
        self.on_us = {m: v for m, v in self.on_us.items() if now - v[1] <= FIGHT_S and not gone(m)}
        self.hit = {m: kept for m, by in self.hit.items() if not gone(m)
                    and (kept := {a: at for a, at in by.items() if now - at <= FIGHT_S})}
        self._sleeps = {m: t for m, t in self._sleeps.items() if t > now and not gone(m)}
        for kept in (self.since, self._taken, self._told, self.turned):
            for m in [m for m in kept if gone(m)]:
                del kept[m]

    def engaged(self, now: float) -> set[int]:
        """The monsters of the fight."""
        radar = self.session.char.radar.entries
        return set(self.on_us) | set(self.hit) | {m for m, e in radar.items() if e.get("attacking_me_until", 0.0) > now}

    def asleep(self, foe: int, now: float) -> bool:
        return self._sleeps.get(foe, 0.0) > now

    # -- the picture ------------------------------------------------------------------------------------------------

    def look(self, now: float, extra: set[int] = frozenset(), barred=(), leader: int = 0, taunts: float | None = None,
             facts: tuple[float, float] = (1.0, 1.0), drinks: float = 0.0) -> View:
        """
        The fight now. ``extra``: monsters that are to be in it as well (the pull, one we were told to hit); ``barred``:
        no way to them; ``taunts``: when the character itself can turn a monster; ``drinks``: what its potions give a second.
        """
        self.forget(now)
        s = self.session
        me = s.char.object_id
        allies = self._allies(now, taunts, drinks)
        places = {me: s.position[:2], **{a: p for a in allies if a != me and (p := self._place(a)) is not None}}
        passed, self._looked_at = min(now - self._looked_at, 2.0), now
        foes = {}
        for oid in self.engaged(now) | set(extra):
            entry = s.char.radar.entries.get(oid) or s.world._ignored_entries.get(oid)
            npc = s.npcs.get(oid)
            if entry is None or npc is None or npc.dead:
                continue
            kind = _kind(entry, npc)
            on, at = self.on_us.get(oid, (0, 0.0))
            track = s.tracker.tracks.get(oid)
            if track is not None and track.follows in allies:
                on = track.follows  # it has turned and is on its way
            elif entry.get("attacking_me_until", 0.0) > now and (not on or now - at > 2.0):
                on = me
            elif now - at > ON_S:
                on = 0
            told = (entry.get("cur_hp", 0), entry.get("max_hp", 0))
            if self._told.get(oid) != told:
                self._told[oid], self._taken[oid] = told, 0.0
            if oid != s.world.target_id:
                self._taken[oid] = self._taken.get(oid, 0.0) + passed * facts[0] * sum(
                    allies[a].member.hurts(kind) for a, t in self.hit.get(oid, {}).items() if a in allies and now - t <= 2.5)
            left = max(kind.hp * _left(entry) - self._taken.get(oid, 0.0), kind.hp * 0.03)
            foes[oid] = Foe(oid, kind, left, on, frozenset(self.hit.get(oid, ())),
                            {a: math.dist(p, (entry["x"], entry["y"])) for a, p in places.items()},
                            self.asleep(oid, now), oid in barred)
            self.since.setdefault(oid, now)
        front = front_of(allies, leader)
        return View(now, me, allies, taken_for(foes, front), front, *facts)

    def _place(self, oid: int) -> tuple[float, float] | None:
        s = self.session
        if oid in s.players:
            return s.players[oid]
        pos = s.party.members.get(oid, {}).get("pos")
        return tuple(pos[:2]) if pos else None

    def _allies(self, now: float, taunts: float | None, drinks: float) -> dict[int, Ally]:
        s = self.session
        c = s.char
        role = lambda class_id: "dps" if (r := role_of(class_id or 0)) == "spoiler" else r
        level = getattr(c, "level", 0) or 1
        share = lambda a, b: a / b if b else 1.0
        out = {c.object_id: Ally(Member(c.object_id, level, role(getattr(c, "class_id", 0)), max(c.cur_hp, 0), max(c.max_hp, 1),
                                        getattr(c, "p_atk", 0) or 0, getattr(c, "p_atk_spd", 0) or 0, getattr(c, "p_def", 0) or 0,
                                        self._shoots(c.object_id)),
                                 s.world.target_id, share(c.cur_mp, c.max_mp), taunts, drinks)}
        party = getattr(s, "party", None)
        for oid, m in (party.members if party is not None else {}).items():
            place = self._place(oid)
            known = m.get("max_hp", 0) > 0
            if known and m.get("cur_hp", 1) <= 0 or place is None or s.distance(*place) > 2500:
                continue
            chosen, at = s.player_targets.get(oid, (0, 0.0))
            mp = share(m.get("cur_mp", 1), m.get("max_mp", 0))
            what = "healer" if heals(m) else role(m.get("class_id"))
            hp, most = (m.get("cur_hp", 1), m["max_hp"]) if known else (1000.0, 1000.0)
            out[oid] = Ally(Member(oid, m.get("level") or level, what, hp, most, shots=self._shoots(oid)),
                            chosen if now - at <= TARGET_S else self._hits(oid), mp,
                            1.0 if what == "tank" and mp > 0.05 else None, OTHERS_DRINK)
        return out

    def _shoots(self, ally: int) -> bool:
        return self.shots is None or self.shots.of(ally)

    def _hits(self, ally: int) -> int:
        """What another one hit last: its choice of a target was not seen."""
        last = [(by[ally], m) for m, by in self.hit.items() if ally in by]
        return max(last)[1] if last else 0


def _left(entry: dict) -> float:
    most = entry.get("max_hp") or 0
    return max(min(entry.get("cur_hp", most) / most, 1.0), 0.01) if most else 1.0


def _kind(entry: dict, npc) -> Mob:
    npc_id = entry.get("npc_id") or getattr(npc, "npc_id", 0) or 0
    known = mob(npc_id) or (raid_kind(npc_id) if npc_data.is_raid(npc_id) else None)
    if known is not None:
        return known
    kind = npc_data.get_monster_template(npc_id)
    return guess(entry.get("level") or 1, npc_id, kind.max_hp * HP_BY_CON if kind is not None else 0)


def guess(level: int, npc_id: int = 0, hp: float = 0) -> Mob:
    """A monster outside of the dungeons' table, by its level (the curves of that table)."""
    by = max(level, 1) / 20
    return Mob(npc_id, "", level, int(hp or 2165 * by ** 1.55), int(60 * by ** 2.6), int(95 * by ** 1.2), 278, 0, 0)

"""
What a party did, from its ``playeraction`` log: a place for every character and monster at any time.

The log has a place only where something happened (a step, a blow, a cast). Between two lines a character stands and then
runs, or runs and then stands, at an ordinary speed along the straight line: after an order to go somewhere it leaves at
once, else it arrives with the next line.
"""

from __future__ import annotations

import bisect
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from l2_NN.tools import playeraction_v2 as v2

#: a run, units a second: of a character with a run buff, of a monster
RUN, MOB_RUN = 170.0, 130.0
#: farther than this at once, or faster than this, is a teleport
JUMP, JUMP_SPEED = 1500.0, 400.0
#: after these the character goes at once
ORDERS = frozenset({"MOVE", "ATTACK", "SKILL", "PICKUP"})
#: a monster seen after its death within so long is still the corpse
CORPSE_S = 3.0
#: a whole degree of bearing is this part of the distance
DEGREE = 1 / 57

_SPOT = r"(-?\d+),(-?\d+),(-?\d+)"
_ARRIVAL = re.compile("-> " + _SPOT)
_DEATH = re.compile("@" + _SPOT + r" killer (.*?)(?:\[|$)")
_REF = re.compile(r"(?:<-|->|^)\s*([^#\[\]<>]*?)#(\d+)\((\d+) ")


@dataclass(frozen=True)
class Event:
    """A kill, a death or a return to life, of the character ``who``."""

    t: float
    kind: str  # kill, died, revived
    who: str
    what: str = ""
    target: int | None = None


@dataclass(frozen=True)
class State:
    """HP and MP (shares) of a character and whether it sits."""

    hp: float
    mp: float
    sits: bool


class Track:
    """A line of places in time: ``at`` tells where it was in between."""

    def __init__(self) -> None:
        self.times: list[float] = []
        self.places: list[tuple[float, float, float]] = []
        self._ordered = False

    def add(self, t: float, x: float, y: float, z: float, event: str = "", speed: float = RUN) -> None:
        """The next place; ``event``: the line it comes from."""
        if self.times:
            t = max(t, self.times[-1])
            before = self.places[-1]
            far, dt = math.dist(before[:2], (x, y)), t - self.times[-1]
            if event == "TELEPORT" or far > max(JUMP, dt * JUMP_SPEED):
                self._put(t, before)
            elif far >= 2:
                run = min(dt, far / speed)
                if self._ordered:
                    self._put(self.times[-1] + run, (x, y, z))
                else:
                    self._put(t - run, before)
        self._put(t, (x, y, z))
        self._ordered = event in ORDERS

    def _put(self, t: float, place: tuple[float, float, float]) -> None:
        self.times.append(t)
        self.places.append(place)

    def at(self, t: float) -> tuple[float, float, float] | None:
        """Where it was; ``None`` before the first place, the last place after the end."""
        i = bisect.bisect_right(self.times, t)
        if i == 0:
            return None
        if i == len(self.times):
            return self.places[-1]
        t0, t1 = self.times[i - 1], self.times[i]
        a, b = self.places[i - 1], self.places[i]
        share = (t - t0) / (t1 - t0)
        return tuple(p + (q - p) * share for p, q in zip(a, b, strict=True))

    def since(self, t0: float, t: float) -> list[tuple[float, float, float, float]]:
        """The way from ``t0`` to ``t``: (time, x, y, z) of every turn, the place at ``t`` last."""
        here = self.at(t)
        if here is None:
            return []
        a, b = bisect.bisect_left(self.times, t0), bisect.bisect_right(self.times, t)
        return [(s, *p) for s, p in zip(self.times[a:b], self.places[a:b], strict=True)] + [(t, *here)]


@dataclass
class MobLife:
    """A monster from where it was first seen to its death (or the last look at it)."""

    oid: int
    born: float
    track: Track = field(default_factory=Track)
    #: (time, share), where it changed
    hp: list[tuple[float, float]] = field(default_factory=list)
    seen: float = 0.0
    died: float | None = None
    #: how exact the kept place is (units)
    error: float = 0.0

    @property
    def end(self) -> float:
        return self.seen if self.died is None else self.died

    def look(self, t: float, x: float, y: float, z: float, far: float, hp: float) -> None:
        """A character ``far`` away saw it. The bearing is a whole degree, so a small move seen from afar is none."""
        error = far * DEGREE
        if self.track.times:
            moved = math.dist(self.track.places[-1][:2], (x, y))
        else:
            moved = math.inf
        if moved > 16 + error + 0.6 * self.error or (error < 0.5 * self.error and moved > 3):
            self.track.add(t, x, y, z, speed=MOB_RUN)
            self.error = error
        if not self.hp or self.hp[-1][1] != hp:
            self.hp.append((t, hp))
        self.seen = t

    def hp_at(self, t: float) -> float:
        i = bisect.bisect_right(self.hp, t, key=lambda p: p[0])
        return self.hp[max(i - 1, 0)][1]


class _Last:
    """Values in time; ``at``: the last one before a time."""

    def __init__(self) -> None:
        self.times: list[float] = []
        self.values: list = []

    def add(self, t: float, value) -> None:
        self.times.append(t)
        self.values.append(value)

    def at(self, t: float, within: float = math.inf):
        i = bisect.bisect_right(self.times, t)
        return self.values[i - 1] if i and t - self.times[i - 1] < within else None


class PartyLog:
    """The characters, the monsters and the events of a log. ``names``: only these characters, in this order."""

    def __init__(self, names: list[str] | None = None):
        self.names: list[str] = list(names or [])
        self._only = frozenset(self.names)
        self.tracks: dict[str, Track] = defaultdict(Track)
        self.mobs: list[MobLife] = []
        self.events: list[Event] = []
        self.classes: dict[str, int] = {}
        self._states: dict[str, _Last] = defaultdict(_Last)
        #: character -> the monster it strikes, monster -> the character it struck
        self._targets: dict[str, _Last] = defaultdict(_Last)
        self._blows: dict[int, _Last] = defaultdict(_Last)
        self._alive: dict[int, MobLife] = {}
        self.start = self.end = 0.0

    @classmethod
    def load(cls, path: Path | str, names: list[str] | None = None) -> PartyLog:
        """Read a log file; its times are UTC."""
        log = cls(names)
        with open(path, encoding="utf-8", errors="replace") as f:
            log.read(f)
        missing = [n for n in log.names if n not in log.tracks]
        if missing:
            raise ValueError(f"no place of {', '.join(missing)} in {path}")
        if not log.tracks:
            raise ValueError(f"no character with a place in {path} (format 2 is needed: convert_playeraction_log.py)")
        return log

    def read(self, lines) -> None:
        """Take the lines in: a server's log is in the order of time, but for a few lines of the same moment."""
        for line in lines:
            m = v2.LINE.match(line.rstrip("\n"))
            if m is None or m["event"] not in v2.EVENTS or not m["rest"]:
                continue
            if self._only and m["character"] not in self._only:
                continue
            t = datetime.strptime(f"{m['date']} {m['time']}", "%Y.%m.%d %H:%M:%S.%f").replace(tzinfo=UTC).timestamp()
            self._line(t, m["character"], m["event"], m["rest"])

    def _line(self, t: float, who: str, event: str, rest: str) -> None:
        payload, blocks = v2.split_tail(rest)
        if event == "STATS" and (m := re.search(r"\bcls (\d+)", payload)):
            self.classes[who] = int(m[1])
        elif event == "DIED":
            m = _DEATH.search(payload)
            self.events.append(Event(t, "died", who, m[4].strip() if m else ""))
        elif event == "REVIVED":
            self.events.append(Event(t, "revived", who))
        elif event == "TELEPORT" and (m := _ARRIVAL.search(payload)):
            self._walk(t, who, *map(int, m.groups()), event)
        me = v2.parse_me(blocks["me"]) if "me" in blocks else {}
        if "x" not in me:
            return
        self._walk(t, who, me["x"], me["y"], me["z"], event)
        if me.get("max_hp"):
            mp = me["mp"] / me["max_mp"] if me.get("max_mp") else 0.0
            self._states[who].add(t, State(me["hp"] / me["max_hp"], mp, me["sit"]))
        if m := _REF.search(payload):
            self._deed(t, who, event, m[1].strip(), int(m[2]))
        if blocks.get("env"):
            self._look(t, me, blocks["env"])

    def _walk(self, t: float, who: str, x: int, y: int, z: int, event: str) -> None:
        if who not in self.names:
            self.names.append(who)
        self.tracks[who].add(t, x, y, z, event)
        self.start = min(self.start or t, t)
        self.end = max(self.end, t)

    def _deed(self, t: float, who: str, event: str, name: str, oid: int) -> None:
        if event in ("ATTACK", "DMG", "SKILL"):
            self._targets[who].add(t, oid)
        elif event == "HIT":
            self._blows[oid].add(t, who)
        elif event == "KILL":
            self.events.append(Event(t, "kill", who, name, oid))
            if oid in self._alive and self._alive[oid].died is None:
                self._alive[oid].died = t

    def _look(self, t: float, me: dict, env: str) -> None:
        """The monsters' places from their distance and bearing (0 north, 90 east) as this character saw them."""
        for mob in v2.parse_env(env)["monsters"]:
            oid, far, bearing = mob["object_id"], mob["distance"], mob["bearing"]
            if oid is None or far is None or bearing is None:
                continue
            life, hp = self._alive.get(oid), 1.0 if mob["hp_pct"] is None else mob["hp_pct"] / 100
            if hp <= 0:
                if life is not None and life.died is None:
                    life.died = t
                continue
            if life is not None and life.died is not None:
                if t - life.died < CORPSE_S:
                    continue
                life = None  # the server gives a monster that is born again its old id
            if life is None:
                life = self._alive[oid] = MobLife(oid, t)
                self.mobs.append(life)
            a = math.radians(bearing)
            life.look(t, me["x"] + far * math.sin(a), me["y"] - far * math.cos(a), me["z"], far, hp)

    # ------------------------------------------------------------------
    # What is asked of it
    # ------------------------------------------------------------------

    def state(self, who: str, t: float) -> State | None:
        return self._states[who].at(t)

    def target(self, who: str, t: float, within: float = 3.0) -> int | None:
        """The monster (its id) the character went for in the last seconds."""
        return self._targets[who].at(t, within)

    def strikes(self, oid: int, t: float, within: float = 4.0) -> bool:
        """Whether a monster struck one of the party in the last seconds."""
        return oid in self._blows and self._blows[oid].at(t, within) is not None

    def dead(self, who: str, t: float) -> bool:
        last = None
        for e in self.events:
            if e.t > t:
                break
            if e.who == who and e.kind != "kill":
                last = e.kind
        return last == "died"

    def kills(self, who: str, t0: float, t: float) -> int:
        return sum(e.kind == "kill" and e.who == who and t0 <= e.t <= t for e in self.events)

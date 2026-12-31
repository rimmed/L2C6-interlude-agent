"""
The forecast of the tactics against the fights of the party logs: for every fight its monsters, how many of them were on
us at once, how long one took, how low the HP of the one in front went, beside what :class:`TacticForecast` says for the
same party and as many of the same monsters.

    python -m l2_agent.testing.forecast_check playeraction20003.log [...] [--from 09:12:00 --to 10:05:26]

The logs know the real numbers of all members (``STATS``), so this judges the formulas, not the guesses about the gear.
"""

from __future__ import annotations

import argparse
import collections
import re
import statistics
from dataclasses import dataclass, field

from ..roles import role_of
from ..rooms.table import Mob, mob
from ..tactics.facts.pack import PackProfile
from ..tactics.facts.party import PartyProfile, Seat
from ..tactics.facts.place import Place, RoomPlace
from ..tactics.facts.situation import Situation
from ..tactics.forecast import DEALT, HURT, TacticForecast
from ..tactics.tactic import Amount, Control, Hit, Pull, Tactic
from .books import open_books

LINE = re.compile(r"^\S+ (\d\d):(\d\d):(\d\d\.\d+) (\S+) ([A-Z]+) ?(.*)")
ENV = re.compile(r"(\d+)#(\d+) L(\d+) d\d+ hp(\d+) a\d+( me)?(?: by:(\S+))?")
ME = re.compile(r"\| me L(\d+) hp (\d+)/(\d+) mp (\d+)/(\d+)")
STATS = re.compile(r"L(\d+) .*?patk (\d+) matk (\d+) pdef (\d+) .*?aspd ([\d.]+) cspd (\d+) .*?cls (\d+)")
ON = re.compile(r"#(\d+)\((\d+) L(\d+)\)")
#: without a blow for so long a fight is over; a monster counts so long after it was last on us
QUIET_S, FRESH_S = 6.0, 5.0


@dataclass
class Fight:
    began: float
    last: float
    kinds: collections.Counter = field(default_factory=collections.Counter)
    seen: set[int] = field(default_factory=set)
    kills: int = 0
    dealt: float = 0.0
    #: member -> damage taken
    taken: collections.Counter = field(default_factory=collections.Counter)
    low: dict[str, float] = field(default_factory=dict)
    start: dict[str, float] = field(default_factory=dict)
    mob_s: float = 0.0
    busy_s: float = 0.0
    seats: dict[str, Seat] = field(default_factory=dict)
    died: bool = False

    @property
    def together(self) -> float:
        return self.mob_s / max(self.busy_s, 0.1)

    @property
    def seconds(self) -> float:
        return max(self.last - self.began, 1.0)


def fights(path: str, begin: float = 0.0, end: float = 1e9) -> list[Fight]:
    """The fights of a log, those with a kill."""
    seats: dict[str, Seat] = {}
    hp: dict[str, float] = {}
    on: dict[int, float] = {}
    out, now, fight = [], 0.0, None
    with open(path, errors="replace") as lines:
        for line in lines:
            m = LINE.match(line)
            if m is None:
                continue
            before, now = now, int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
            name, event, rest = m[4], m[5], m[6]
            if event == "STATS" and (s := STATS.search(rest)) is not None:
                old = seats.get(name)
                seats[name] = Seat(int(s[7]), int(s[1]), old.object_id if old else len(seats) + 1, "", old.max_hp if old else 0.0,
                                   old.max_mp if old else 0.0, float(s[2]), float(s[5]), float(s[4]), float(s[3]), float(s[6]))
                continue
            if (s := ME.search(rest)) is not None and name in seats:
                hp[name] = float(s[2]) / max(float(s[3]), 1.0)
                seats[name] = Seat(**{**vars(seats[name]), "max_hp": float(s[3]), "max_mp": float(s[5])})
            if not begin <= now <= end:
                continue
            if fight is not None and now - fight.last > QUIET_S:
                out.append(fight)
                fight = None
            env = rest.split("| env ", 1)[1] if "| env " in rest else ""
            for e in ENV.finditer(env):
                if e[4] == "0":
                    on.pop(int(e[2]), None)
                elif e[5]:
                    on[int(e[2])] = now
            target = ON.search(rest.split(" | ", 1)[0]) if event in ("DMG", "HIT", "KILL") else None
            if target is not None:
                oid = int(target[1])
                if fight is None:
                    fight = Fight(now, now)
                    before = now
                    on = {k: v for k, v in on.items() if now - v < 1.0}
                fight.last = now
                fight.seats = dict(seats)
                if oid not in fight.seen:
                    fight.seen.add(oid)
                    fight.kinds[int(target[2])] += 1
                amount = float(rest.split(" ", 1)[0]) if event != "KILL" and rest.split(" ", 1)[0].isdigit() else 0.0
                if event == "KILL":
                    fight.kills += 1
                    on.pop(oid, None)
                elif event == "DMG":
                    fight.dealt += amount
                else:
                    fight.taken[name] += amount
                    on[oid] = now
            if fight is None:
                continue
            if event == "DIED":
                fight.died = True
            for n, share in hp.items():
                fight.start.setdefault(n, share)
                fight.low[n] = min(fight.low.get(n, 1.0), share)
            alive = sum(1 for at in on.values() if now - at < FRESH_S)
            if alive:
                fight.mob_s += alive * min(now - before, 1.0)
                fight.busy_s += min(now - before, 1.0)
    if fight is not None:
        out.append(fight)
    return [f for f in out if f.kills and f.taken]


def forecast(f: Fight, book: TacticForecast) -> tuple[float, float, float, float, str] | None:
    """(seconds for one, the least HP, damage a second, taken a second, who was in front) by the formulas."""
    front = max(f.taken, key=lambda n: f.taken[n])
    if front not in f.seats:
        return None
    # who the monsters were on stood in front, whatever its class
    here = sorted(f.seats, key=lambda n: n != front)
    party = PartyProfile.of([f.seats[n] for n in here])
    lead = next(x for x in party.fighters if x.object_id == f.seats[front].object_id)
    object.__setattr__(party, "front", lead)
    mobs: list[tuple[Mob, int]] = [(m, n) for i, n in f.kinds.items() if (m := mob(i)) is not None]
    if not mobs:
        return None
    n = max(f.together, 1.0)
    s = Situation(party, RoomPlace.plain(), PackProfile(tuple(mobs)))
    t = Tactic(Amount(round(n)), Place("inside"), Pull("strike", lead.object_id), Hit("one"), Control("hold", lead.object_id))
    c = book.course(s, t, n)
    kind = s.pack.take(1)[0]
    return c.seconds / n, c.low - 1.0 + f.start[front], party.single(kind), lead.member.takes(kind) * n, front


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("logs", nargs="+")
    p.add_argument("--from", dest="begin", default="00:00:00")
    p.add_argument("--to", dest="end", default="24:00:00")
    p.add_argument("--dealt", type=float, default=DEALT)
    p.add_argument("--hurt", type=float, default=HURT)
    args = p.parse_args()
    open_books()
    clock = lambda t: sum(float(x) * k for x, k in zip(t.split(":"), (3600, 60, 1)))
    book, mid = TacticForecast(args.dealt, args.hurt), statistics.median
    for path in args.logs:
        found = fights(path, clock(args.begin), clock(args.end))
        rows = [(f, r) for f in found if (r := forecast(f, book)) is not None]
        print(f"\n{path}: {len(found)} fights, {sum(f.kills for f in found)} kills, with deaths {sum(f.died for f in found)}")
        dealt = sum(f.dealt for f, _ in rows) / sum(r[2] * f.seconds for f, r in rows)
        hurt = sum(f.taken[r[4]] for f, r in rows) / sum(r[3] * f.seconds for f, r in rows)
        print(f"  damage done {dealt:.2f} of the formula, taken by the one in front {hurt:.2f}")
        for low, high in ((1, 1.5), (1.5, 2.5), (2.5, 3.5), (3.5, 99)):
            some = [(f, r) for f, r in rows if low <= max(f.together, 1.0) < high]
            if some:
                print(f"  {low}-{high} at once: {len(some):3} fights, one in {mid(f.seconds / f.kills for f, _ in some):3.0f} s "
                      f"(said {mid(r[0] for _, r in some):3.0f}), HP down to {mid(f.low[r[4]] for f, r in some):4.0%} "
                      f"from {mid(f.start[r[4]] for f, r in some):4.0%} (said {mid(r[1] for _, r in some):4.0%}), "
                      f"front {collections.Counter(role_of(f.seats[r[4]].class_id) for f, r in some).most_common(2)}")


if __name__ == "__main__":
    main()

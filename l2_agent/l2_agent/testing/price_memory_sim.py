"""
An offline simulation of the agents' price memory (:class:`l2_agent.market.prices.PriceBook`), no server: what each
rule of forgetting does over days of a market.

Hundreds of agents of different personas, levels and hunting spots play their daily sessions: they hunt (loot from
their spot fills the bag), walk the market (stores seen, trade chat heard), sell and buy (own deals, unsold asks), level
up and move to other spots. The true price of each item drifts, some jump, new items come out. Every agent keeps its own
price book; the simulation measures, for the old rule ("freshness") and the new one ("relevance"):

    a  error    how far the agent's value of an item relevant to it is from the true price (median |v/true - 1|)
    b  kept     the share of relevant items it ever saw a price of that are still in its memory
    c  forget   hours an irrelevant item stays after it was last seen; the share of evictions that hit relevant items
    d  react    hours until the value of a relevant item is within 15% of its true price after a jump
    e  spread   the agents' values of one item differ (the coefficient of variation; no shared price)
    f  full     agents at their capacity, relevant items evicted by the capacity per agent and day

``python -m l2_agent.testing.price_memory_sim --report table.md`` runs the sweep (the half-life, the
forgetting threshold, the capacity, the relevance weights; several seeds) and writes its table; the findings are in ``docs/price_memory_sim.md``.

Simplifications (all estimates of how players behave): the book forgets once an hour of play, not on every sighting;
the market is one pool of stores; a store's ask is 1.0-1.3 of the true price, a buy store pays 0.6-0.9, chat 0.8-1.3.
"""

from __future__ import annotations

import argparse
import math
import random
import statistics
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from ..market import prices as prices_mod
from ..market.prices import PriceBook
from ..market.relevance import WEIGHTS, Context, Relevance, grade_for

HOUR = 3600.0
#: relevant = at least this relevance (held, wanted, its spot or a trader's material; the grade or a deal alone is not)
RELEVANT = 0.3
#: a value this close to the true price has caught up with a jump
CAUGHT_UP = 0.15


# -- the world --------------------------------------------------------------------------------------------------------

@dataclass
class Item:
    """One item of the market."""

    item_id: int
    name: str
    ref: int  # the datapack's reference price
    grade: str | None
    material: bool
    kind: str  # material, gear, consumable
    born: int = 0  # the day it comes out


class Catalogue:
    """The items of the simulation, from the datapack (the parquet; no server)."""

    def __init__(self, rng: random.Random, n_materials: int = 60, n_gear: int = 70, n_new: int = 30):
        from ..knowledge import Knowledge
        items = Knowledge().items
        items = items[~items.index.duplicated()]
        mats = items[(items.etcitem_type == "MATERIAL") & items.price.between(20, 30000)]
        gear = items[items.crystal_type.isin(list("DCBAS")) & (items.price > 1000) & items.bodypart.notna()]
        shots = items[items.name.str.contains("Soulshot|Spiritshot", na=False) & items.crystal_type.isin(list("DCBAS"))
                      & ~items.name.str.contains("Beast|Blessed", na=False)]
        self.items: dict[int, Item] = {}
        for item_id in rng.sample(sorted(mats.index), min(n_materials, len(mats))):
            r = items.loc[item_id]
            self.items[item_id] = Item(item_id, r["name"], int(r.price), None, True, "material")
        for grade in "DCBAS":
            pool = sorted(gear[gear.crystal_type == grade].index)
            for item_id in rng.sample(pool, min(n_gear, len(pool))):
                r = items.loc[item_id]
                self.items[item_id] = Item(item_id, r["name"], int(r.price), grade, False, "gear")
        for item_id in shots.index:
            r = items.loc[item_id]
            self.items[item_id] = Item(item_id, r["name"], max(int(r.price), 1), r.crystal_type, False, "consumable")
        new = rng.sample([i for i, it in self.items.items() if it.kind != "consumable"], n_new)
        for item_id in new:  # come out on day 3-6 (a patch, a new recipe in fashion)
            self.items[item_id].born = rng.randint(3, 6)
        self.by_grade = {g: [i for i, it in self.items.items() if it.grade == g and it.kind == "gear"] for g in "DCBAS"}
        self.materials = [i for i, it in self.items.items() if it.material]
        self.shots = {g: [i for i, it in self.items.items() if it.grade == g and it.kind == "consumable"]
                      for g in "DCBAS"}

    def item_price(self, item_id: int) -> int:
        it = self.items.get(item_id)
        return it.ref if it else 1


class Prices:
    """The true market price of each item: a slow random walk, some jumps."""

    def __init__(self, cat: Catalogue, rng: random.Random, days: int, jumps: int = 30, drift_day: float = 0.03):
        self.cat, self.rng, self.drift = cat, rng, drift_day
        self.level = {i: it.ref * rng.uniform(0.7, 1.1) for i, it in cat.items.items()}
        candidates = [i for i, it in cat.items.items() if it.born == 0]
        #: (hour, item, factor)
        self.jumps = sorted((rng.randint(48, max(49, days * 24 - 72)), i, rng.choice((0.5, 0.6, 1.6, 1.8)))
                            for i in rng.sample(candidates, jumps))

    def hour(self, h: int) -> list[tuple[int, float]]:
        """Move an hour on; the jumps of this hour."""
        step = self.drift / math.sqrt(24)
        for i in self.level:
            self.level[i] *= math.exp(self.rng.gauss(0, step))
        out = []
        for jh, i, f in self.jumps:
            if jh == h:
                self.level[i] *= f
                out.append((i, f))
        return out

    def __getitem__(self, item_id: int) -> float:
        return self.level[item_id]


@dataclass
class Spot:
    """A hunting spot: its level and what its monsters drop."""

    level: int
    loot: list[int]


def make_spots(cat: Catalogue, rng: random.Random, n: int = 40) -> list[Spot]:
    spots = []
    for _ in range(n):
        level = rng.randint(8, 76)
        loot = rng.sample(cat.materials, rng.randint(6, 10))
        grade = grade_for(level)
        if grade:
            loot += rng.sample(cat.by_grade[grade], min(4, len(cat.by_grade[grade])))
        spots.append(Spot(level, loot))
    return spots


# -- the agents --------------------------------------------------------------------------------------------------------

class SimBook(PriceBook):
    """
    A price book that forgets when told (once an hour of play), and tells what it forgot and why. ``value_mode`` tries
    other ways of valuing (proposals, not in the agents' code):

    * ``base``: the book's own (the seen prices over the reference by the confidence, a sum of the weights);
    * ``recent``: the confidence from the count of the sightings of the last RECENT_H hours, not the weights' sum;
    * ``consensus``: two or more sightings of the last RECENT_H hours that agree (within AGREE of their median) are
      the value at CONSENSUS_TRUST over the reference;
    * ``consensus_fast``: the same over the last 12 hours, trusted fully;
    * ``last_market``: what was seen and forgotten stays the guess instead of the reference (the last market mean).
    """

    value_mode = "base"
    RECENT_H, AGREE, CONSENSUS_TRUST = 24.0, 0.15, 0.9

    def _recent(self, item_id: int, now: float, hours: float | None = None) -> list[float]:
        hours = self.RECENT_H if hours is None else hours
        return [r.price * (prices_mod.ASK_DISCOUNT if r.kind == "ask" else 1.0) for r in self.seen.get(int(item_id), [])
                if r.kind in ("ask", "deal", "chat") and now - r.time <= hours * HOUR]

    def value(self, item_id: int, now: float | None = None) -> float:
        mode = self.value_mode
        if mode == "base":
            return PriceBook.value(self, item_id, now)
        guess = max(self.reference(item_id) * prices_mod.UNSEEN_MARKET, self.npc_buys(item_id))
        if mode == "last_market":
            last = getattr(self, "_last", {}).get(int(item_id))
            seen = self.market(item_id, now=now)
            if seen is not None:
                self.__dict__.setdefault("_last", {})[int(item_id)] = seen
            elif last is not None:
                return max(last, self.npc_buys(item_id))
            return PriceBook.value(self, item_id, now) if seen is not None else guess
        recent = self._recent(item_id, now)
        if mode == "recent":
            seen = self.market(item_id, now=now)
            if seen is None:
                return guess
            trust = 1.0 - math.exp(-len(recent) / 1.5)
            return max(trust * seen + (1.0 - trust) * guess, self.npc_buys(item_id))
        if mode == "consensus_fast":  # the consensus of the last 12 h, trusted fully
            recent = self._recent(item_id, now, 12.0)
            mode, trust = "consensus", 1.0
        else:
            trust = self.CONSENSUS_TRUST
        if mode == "consensus" and len(recent) >= 2:
            mid = statistics.median(recent)
            agree = [x for x in recent if abs(x / mid - 1) <= self.AGREE]
            if len(agree) >= 2:
                return max(trust * statistics.mean(agree) + (1 - trust) * guess,
                           self.npc_buys(item_id))
        return PriceBook.value(self, item_id, now)

    def forget(self, now=None):  # see() calls it on every sighting: here the hour's tick does
        pass

    def tick(self, now: float) -> tuple[list[int], list[int]]:
        """Forget; the items gone under the threshold and those evicted by the capacity."""
        before = {i: list(rows) for i, rows in self.seen.items()}
        PriceBook.forget(self, now)
        faded, evicted = [], []
        for i, rows in before.items():
            if i in self.seen:
                continue
            if all(self.weight(i, r, now) < prices_mod.FORGET_WEIGHT for r in rows):
                faded.append(i)
            else:
                evicted.append(i)
        return faded, evicted


@dataclass
class Agent:
    """One player: its persona, its spot, its own price book."""

    name: str
    traits: dict
    level: int
    spot: Spot
    book: SimBook
    ctx: Context
    online_from: int  # the hour of the day its session starts
    online_h: int
    held: dict[int, int] = field(default_factory=dict)
    ever: set[int] = field(default_factory=set)  # items it ever saw a price of
    seen_n: dict[int, int] = field(default_factory=dict)  # sightings of each item so far
    last_seen: dict[int, float] = field(default_factory=dict)


# -- one run ---------------------------------------------------------------------------------------------------------

@dataclass
class Config:
    """The rules of forgetting of one run."""

    mode: str = "relevance"
    half_life_h: float = 24.0
    forget_weight: float = 0.05
    capacity: tuple[int, int] = (50, 150)
    weights: dict | None = None
    label: str = ""
    value_mode: str = "base"


def run(cfg: Config, seed: int, agents_n: int = 300, days: int = 10) -> dict:
    """One simulation; the metrics a-f."""
    prices_mod.HALF_LIFE_S = cfg.half_life_h * HOUR
    prices_mod.FORGET_WEIGHT = cfg.forget_weight
    prices_mod.CAPACITY = cfg.capacity
    rng = random.Random(seed)
    cat = Catalogue(random.Random(seed))
    true = Prices(cat, rng, days)
    spots = make_spots(cat, rng)
    def grade_of(i):
        return cat.items[i].grade if i in cat.items else None

    def is_material(i):
        return i in cat.items and cat.items[i].material

    rel = Relevance(grade_of, is_material, {**WEIGHTS, **(cfg.weights or {})})  # what the books keep by
    truth = Relevance(grade_of, is_material)  # what the metrics call relevant: the same for every run
    agents = []
    for n in range(agents_n):
        traits = {k: rng.uniform(0.1, 0.95) for k in ("conscientiousness", "economy", "risk", "honesty")}
        if rng.random() < 0.08:  # the traders
            traits["economy"] = rng.uniform(0.8, 0.95)
        memory = 0.6 * traits["conscientiousness"] + 0.4 * traits["economy"]
        level = rng.randint(8, 70)
        ctx = Context(level=level, hoard=0.5 * (1 - traits["risk"]) + 0.5 * traits["conscientiousness"],
                      trader=traits["economy"] >= 0.8)
        book = SimBook(cat, traits["economy"], traits["honesty"], memory=memory, seed=f"a{n}",
                       importance_mode=cfg.mode)
        book.value_mode = cfg.value_mode
        a = Agent(f"a{n}", traits, level, _spot_for(spots, level, rng), book, ctx, rng.randrange(24),
                  rng.randint(2, 6))
        book.relevance = (lambda a: lambda i, deal: rel.score(i, a.ctx, deal))(a)
        _refresh(a, cat)
        agents.append(a)

    m = {"err": [], "err_moved": [], "kept": [], "stay_h": [], "evict_rel": 0, "evict_all": 0, "faded": 0, "full": [],
         "evict_rel_per_day": 0, "react": [], "react_missed": 0, "react_seen": [], "react_seen_missed": 0, "spread": []}
    pending: list[tuple[Agent, int, int, int]] = []  # (agent, item, hour of the jump, sightings before it)
    t0 = 1_000_000.0
    for h in range(days * 24):
        now = t0 + h * HOUR
        day = h // 24
        for item_id, _f in true.hour(h):
            pending += [(a, item_id, h, a.seen_n.get(item_id, 0)) for a in agents
                        if truth.score(item_id, a.ctx) >= RELEVANT]
        market = [i for i, it in cat.items.items() if it.born <= day]
        for a in agents:
            if (h - a.online_from) % 24 >= a.online_h:
                continue
            if rng.random() < 0.3:
                _town_hour(a, cat, true, market, rng, now)
            else:
                _hunt_hour(a, rng)
            _refresh(a, cat)
            faded, evicted = a.book.tick(now)
            m["faded"] += len(faded)
            m["evict_all"] += len(evicted)
            for i in faded + evicted:
                r = truth.score(i, a.ctx)
                if i in evicted and r >= RELEVANT:
                    m["evict_rel"] += 1
                if r == 0 and i in a.last_seen:
                    m["stay_h"].append((now - a.last_seen[i]) / HOUR)
        still = []
        for a, i, jh, n0 in pending:  # the reaction to a jump: hourly, up to 72 h
            saw = a.seen_n.get(i, 0) - n0 >= 2  # it saw the new price twice: it could know
            if abs(a.book.value(i, now) / true[i] - 1) <= CAUGHT_UP:
                m["react"].append(h - jh)
                if saw:
                    m["react_seen"].append(h - jh)
            elif h - jh >= 72:
                m["react_missed"] += 1
                m["react_seen_missed"] += saw
            else:
                still.append((a, i, jh, n0))
        pending = still
        if h % 24 == 23 and day >= 2:
            _daily(agents, cat, true, truth, rng, now, m)
        if h % 24 == 23 and rng.random() < 1.0:  # levels and spots move on
            for a in agents:
                if rng.random() < 0.15:
                    a.level = min(a.level + rng.randint(1, 3), 78)
                    a.ctx.level = a.level
                    if a.level > a.spot.level + 5:
                        a.spot = _spot_for(spots, a.level, rng)
    m["react_missed"] += len(pending)
    m["react_seen_missed"] += sum(a.seen_n.get(i, 0) - n0 >= 2 for a, i, _, n0 in pending)
    days_n = days * agents_n
    return {
        "a_err": statistics.median(m["err"]) if m["err"] else float("nan"),
        "a_err_p90": _q(m["err"], 0.9),
        "a_err_moved": statistics.median(m["err_moved"]) if m["err_moved"] else float("nan"),
        "b_kept": statistics.mean(m["kept"]) if m["kept"] else float("nan"),
        "c_stay_h": statistics.median(m["stay_h"]) if m["stay_h"] else float("nan"),
        "c_evict_rel_share": m["evict_rel"] / max(m["evict_all"] + m["faded"], 1),
        "d_react_h": statistics.median(m["react"]) if m["react"] else float("nan"),
        "d_react_72h": len(m["react"]) / max(len(m["react"]) + m["react_missed"], 1),
        "d_seen_72h": len(m["react_seen"]) / max(len(m["react_seen"]) + m["react_seen_missed"], 1),
        "e_spread": statistics.median(m["spread"]) if m["spread"] else float("nan"),
        "f_full": statistics.mean(m["full"]) if m["full"] else float("nan"),
        "f_evict_rel_day": m["evict_rel"] / days_n,
        "f_evict_day": m["evict_all"] / days_n,
    }


def _q(xs, q):
    if not xs:
        return float("nan")
    xs = sorted(xs)
    return xs[min(int(q * len(xs)), len(xs) - 1)]


def _spot_for(spots, level, rng):
    near = [s for s in spots if abs(s.level - level) <= 6] or spots
    return rng.choice(near)


def _refresh(a: Agent, cat: Catalogue) -> None:
    """What it has, wants and hunts now."""
    grade = grade_for(a.level)
    wanted = set()
    if grade:
        wanted |= set(cat.shots[grade][:2])
        nxt = "DCBAS"[min("DCBAS".index(grade) + 1, 4)]
        wanted |= set(cat.by_grade[nxt][:3]) if a.level % 10 >= 7 else set(cat.by_grade[grade][:2])
    a.ctx.held = {i for i, n in a.held.items() if n > 0}
    a.ctx.wanted = wanted
    a.ctx.spot = set(a.spot.loot)


def _hunt_hour(a: Agent, rng: random.Random) -> None:
    for _ in range(rng.randint(2, 5)):
        i = rng.choice(a.spot.loot)
        a.held[i] = a.held.get(i, 0) + rng.randint(1, 5)


def _see(a: Agent, i: int, price: int, kind: str, now: float) -> None:
    a.book.see(i, max(int(price), 1), kind, now=now)
    a.ever.add(i)
    a.seen_n[i] = a.seen_n.get(i, 0) + 1
    a.last_seen[i] = now


def _town_hour(a: Agent, cat: Catalogue, true: Prices, market: list[int], rng: random.Random, now: float) -> None:
    """Stores walked past, trade chat heard, own goods sold, wants bought."""
    mine = [i for i in (a.ctx.held | a.ctx.wanted) if i in market]
    for _ in range(rng.randint(10, 25)):  # stores: some looked up on purpose, the rest walked past
        i = rng.choice(mine) if mine and rng.random() < 0.4 else rng.choice(market)
        if rng.random() < 0.75:
            _see(a, i, true[i] * rng.uniform(1.0, 1.3), "ask", now)
        else:
            _see(a, i, true[i] * rng.uniform(0.6, 0.9), "bid", now)
    for _ in range(rng.randint(2, 8)):  # WTS / WTB in the trade chat
        i = rng.choice(market)
        _see(a, i, true[i] * rng.uniform(0.8, 1.3), "chat", now)
    for i in sorted(a.ctx.held)[:4]:  # its loot, at its own ask
        ask = a.book.ask(i, now)
        if ask <= true[i] * 1.15:
            _see(a, i, ask, "deal", now)
            a.held[i] = 0
        elif rng.random() < 0.5:
            a.book.unsold(i, ask, now)
    for i in a.ctx.wanted:
        if i in true.level and a.book.most(i, now) >= true[i] * 0.95 and rng.random() < 0.3:
            _see(a, i, true[i], "deal", now)


def _daily(agents, cat, true, rel, rng, now, m) -> None:
    """The end of a day: errors, kept shares, the spread, the full memories."""
    values: dict[int, list[float]] = {}
    for a in agents:
        a.book.tick(now)
        relevant = [i for i in a.ever if i in true.level and rel.score(i, a.ctx) >= RELEVANT]
        if relevant:
            m["kept"].append(sum(i in a.book.seen for i in relevant) / len(relevant))
            for i in rng.sample(relevant, min(10, len(relevant))):
                v = a.book.value(i, now)
                m["err"].append(abs(v / true[i] - 1))
                if abs(true[i] / cat.items[i].ref - 1) > 0.25:  # where the reference price is no help
                    m["err_moved"].append(abs(v / true[i] - 1))
                if i in a.book.seen:
                    values.setdefault(i, []).append(v / true[i])
        m["full"].append(len(a.book.seen) >= 0.95 * a.book.capacity)
    for vs in values.values():
        if len(vs) >= 5:
            m["spread"].append(statistics.pstdev(vs) / statistics.mean(vs))


# -- the sweep and the report -------------------------------------------------------------------------------------------

def value_configs() -> list[Config]:
    """The ways of valuing (``--values``), with the new rule of forgetting."""
    return [Config("relevance", value_mode=v, label=f"value: {v}") for v in ("base", "recent", "consensus",
                                                                              "consensus_fast", "last_market")]


def sweep_configs() -> list[Config]:
    out = []
    for mode in ("freshness", "relevance"):
        out.append(Config(mode, label="база"))
        for hl in (12.0, 48.0):
            out.append(Config(mode, half_life_h=hl, label=f"half-life {hl:.0f} год"))
        for fw in (0.02, 0.1):
            out.append(Config(mode, forget_weight=fw, label=f"поріг {fw}"))
        for cap in ((25, 75), (100, 300)):
            out.append(Config(mode, capacity=cap, label=f"місткість {cap[0]}–{cap[1]}"))
    out += [Config("relevance", half_life_h=36.0, forget_weight=0.1, label="half-life 36 год, поріг 0.1"),
            Config("relevance", weights={"held": 0.7, "wanted": 0.4, "spot": 0.2}, label="ваги: сумка 0.7"),
            Config("relevance", weights={"spot": 0.5}, label="ваги: спот 0.5"),
            Config("relevance", weights={"trader_floor": 0.0}, label="ваги: без підлоги трейдера"),
            Config("relevance", weights={"grade": 0.4, "own_deal": 0.4}, label="ваги: грейд і угода 0.4")]
    return out


def _job(args):
    cfg, seed, agents_n, days = args
    t = time.time()
    out = run(cfg, seed, agents_n, days)
    return cfg.mode, cfg.label, seed, out, time.time() - t


COLUMNS = [("a_err", "a похибка", "{:.1%}"), ("a_err_p90", "a p90", "{:.0%}"),
           ("a_err_moved", "a похибка, ціна зсунулась", "{:.1%}"), ("b_kept", "b збережено", "{:.0%}"),
           ("c_stay_h", "c нерелев., год", "{:.0f}"), ("c_evict_rel_share", "c релев. серед забутих", "{:.1%}"),
           ("d_react_h", "d реакція, год", "{:.0f}"), ("d_react_72h", "d за 72 год", "{:.0%}"),
           ("d_seen_72h", "d за 72 год, бачив ≥2", "{:.0%}"),
           ("e_spread", "e розкид", "{:.1%}"), ("f_full", "f повні", "{:.0%}"),
           ("f_evict_rel_day", "f релев. витіснено/день", "{:.2f}")]


def table(rows: list[tuple[str, str, dict]]) -> str:
    head = "| режим | варіант | " + " | ".join(c[1] for c in COLUMNS) + " |"
    lines = [head, "|" + "---|" * (len(COLUMNS) + 2)]
    for mode, label, r in rows:
        cells = []
        for key, _, fmt in COLUMNS:
            mean, sd = r[key]
            cells.append(fmt.format(mean) + (f" ±{fmt.format(sd).rstrip('%')}" if sd and not math.isnan(sd) else ""))
        lines.append(f"| {mode} | {label} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--agents", type=int, default=300)
    ap.add_argument("--days", type=int, default=10)
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--quick", action="store_true", help="only the two base runs")
    ap.add_argument("--values", action="store_true", help="compare the ways of valuing (value_mode)")
    ap.add_argument("--report", type=Path)
    args = ap.parse_args()
    configs = sweep_configs()
    if args.values:
        configs = value_configs()
    if args.quick:
        configs = [c for c in configs if c.label == "база"]
    jobs = [(c, s, args.agents, args.days) for c in configs for s in range(1, args.seeds + 1)]
    results: dict[tuple[str, str], list[dict]] = {}
    started = time.time()
    with ProcessPoolExecutor(args.workers) as ex:
        for mode, label, seed, out, took in ex.map(_job, jobs):
            results.setdefault((mode, label), []).append(out)
            print(f"{mode:9} {label:28} seed {seed}: " + ", ".join(f"{k}={v:.3f}" for k, v in out.items())
                  + f"  ({took:.0f} s)", flush=True)
    rows = []
    for c in configs:
        runs = results[(c.mode, c.label)]
        agg = {}
        for key, _, _ in COLUMNS:
            xs = [r[key] for r in runs if not math.isnan(r[key])]
            agg[key] = (statistics.mean(xs) if xs else float("nan"), statistics.pstdev(xs) if len(xs) > 1 else 0.0)
        rows.append((c.mode, c.label, agg))
    text = table(rows)
    print(text)
    print(f"{len(jobs)} runs, {time.time() - started:.0f} s")
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text + "\n")


if __name__ == "__main__":
    main()

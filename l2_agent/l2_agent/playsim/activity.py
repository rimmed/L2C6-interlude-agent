"""
What a simulated player can do. The score of an activity is the agent's own (:mod:`l2_agent.likes`) with the lift of the
player's aims; how long it takes and what comes of it is the world's.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .. import likes
from ..aims.exp import level_of, share
from ..persona import clamp
from .player import SimPlayer
from .world import SimWorld


@dataclass(frozen=True)
class Activity:
    """One thing a simulated player can do."""

    step: str
    #: how much the player likes it now; ``None``: it cannot
    score: Callable[[SimPlayer, SimWorld], float | None]
    minutes: Callable[[SimPlayer, SimWorld], float]
    done: Callable[[SimPlayer, SimWorld, float], None]
    #: the agent of today cannot do it yet: only a plan leads there
    new: bool = False


def _minute(p: SimPlayer, w: SimWorld) -> float:
    """What a minute of the player's hunting brings, in adena: what other gains are held against."""
    return w.rates.of(p.level)["solo_adena"] / 60.0


def _fight(p: SimPlayer, w: SimWorld, hours: float, how: str) -> None:
    band, skill = w.rates.of(p.level), 0.85 + 0.5 * p.skills["fight"]
    exp = band[f"{how}_xp"] * hours * skill
    p.note("xp_share", share(p.level, exp))
    p.exp += exp
    if (level := level_of(p.exp)) > p.level:
        p.note("level_up", level - p.level)
        p.level = level
    got = band[f"{how}_adena"] * hours * skill
    p.loot += got * w.rates.guess.goods_share * (1.0 + 2.0 * p.lift("gather"))
    p.adena += got * (1.0 - w.rates.guess.goods_share)
    w.hunted(hours)
    p.note("hunt_hour", hours)
    p.gear_hours += hours
    if p.gear_hours >= w.rates.guess.gear_hours * (1.0 - p.lift("gear")):
        p.gear_hours = 0.0
        p.adena *= 0.5
        p.note("gear")
    if w.rng.random() < band[f"{how}_deaths"] * hours * (0.6 + 0.8 * p.persona.risk):
        p.mood.died()
        p.wish.died(w.now)
        p.note("died")
    elif p.mood.boredom < 0.6:
        p.note("calm_hour", hours)


def _hunt(p, w, hours):
    _fight(p, w, hours, "solo")


def _quest(p, w, hours):
    _fight(p, w, hours * 0.5, "solo")
    if w.rng.random() < w.rates.of(p.level)["quest_done"]:
        p.note("quest_done")


def _travel(p, w, _hours):
    if w.rng.random() < 0.6:
        p.note("new_place")


def _browse(p, w, _hours):
    low, skill = w.rates.guess.bargain
    if w.rng.random() < (low + skill * p.skills["trade"]) * 4.0 * p.lift("resell") and p.wares < p.adena:
        cost = p.adena * w.rng.uniform(0.05, 0.25)
        loss, most = w.rates.guess.profit
        worth = cost * (1.0 + loss + (most - loss) * p.skills["trade"] * w.rng.uniform(0.4, 1.6))
        p.adena -= cost
        p.wares, p.wares_cost = p.wares + worth, p.wares_cost + cost
        p.note("bargain")
        if w.rng.random() < p.skills["talk"]:
            p.note("haggled")


def _sold(p: SimPlayer, w: SimWorld, hours: float, chance: float, most: float) -> float:
    """What a store sold: loot nobody wants, wares bought to be sold, a crafter's work."""
    total = 0.0
    if p.loot > 0.0 and w.rng.random() < chance * (0.6 + 1.3 * p.skills["trade"]) * (1.0 + 8.0 * p.lift("gather")):
        got = min(p.loot, most * w.rng.uniform(0.5, 1.5))
        p.loot -= got
        total += got
        p.note("sold")
        p.note("trade_adena", got)
    if p.wares > 0.0 and w.rng.random() < w.rates.guess.resale * max(hours, 0.5) * (0.5 + p.skills["trade"]):
        profit = p.wares - p.wares_cost
        total += p.wares
        p.wares = p.wares_cost = 0.0
        p.note("sold")
        p.note("resold", 1.0 if profit > 0 else 0.0)
        p.note("trade_adena", max(profit, 0.0))
    if (got := w.buy_work(p, hours)) > 0.0:
        total += got
        p.note("sold")
        p.note("work_sold")
        p.note("trade_adena", got * 0.1)
    p.adena += total
    return total


def _sell(p, w, hours):
    p.sat = True
    band = w.rates.of(p.level)
    if _sold(p, w, hours, band["sells"], band["sale_adena"]):
        p.vain = 0.0
    else:
        p.vain += 1.0
        p.note("unsold")


def come_back(p: SimPlayer, w: SimWorld) -> None:
    """The store left at the last logout: what it sold meanwhile."""
    if p.offline:
        hours = min((w.now - p.offline) / 3600.0, 12.0)
        band = w.rates.of(p.level)
        _sold(p, w, hours, band["offline_sells"] * min(hours / 2.5, 2.0), band["offline_adena"])
        p.offline = 0.0


def _npc(p, w, _hours):
    p.adena += p.loot * 0.5
    p.loot = 0.0


def _craft(p, w, _hours):
    runs = 1.0 + p.skills["craft"]
    worth = min(17_000.0 * runs, p.adena * 0.4)
    p.adena -= worth * 0.9
    p.work += worth
    p.sat = False
    p.note("crafted", runs)
    if w.rng.random() < 0.1:
        p.note("work_worn")


def _serve(p, w, hours):
    for _ in range(w._count(w.rates.guess.customers * hours * (0.5 + p.skills["craft"]))):
        p.adena += w.rates.guess.customer_pays * _minute(p, w)
        p.note("served")
        p.note("talked")


def _twink(p, w, hours):
    p.twink += hours
    if p.twink >= w.rates.guess.twink_hours and not p.crafter:
        p.crafter = True
        p.note("became_crafter")
        p.note("recipe")


def _talk(p, w, hours):
    w.talk(p, hours, w.rates.guess.talks[1])


def _help(p, w, hours):
    p.note("helped", 3.0 * hours)
    w.talk(p, hours, w.rates.guess.talks[1] * 0.7)


def _shelf(p: SimPlayer) -> float:
    return min(p.work / 20_000.0, 1.0)


def _craft_likes(p, w):
    if not p.crafter or p.work >= 40_000.0 or p.adena < 5000.0:
        return None
    return likes.craft(p.persona, w.rates.of(p.level)["craft_gain"], _minute(p, w), p.sat)


def _sell_likes(p, w):
    goods = p.loot + p.work + p.wares
    if goods < 3000.0:
        return None
    band = w.rates.of(p.level)
    hoped = band["sells"] * band["sale_adena"] + 0.5 * p.work + 0.3 * p.wares
    return likes.sell(p.persona, hoped, _minute(p, w), _shelf(p), p.vain, p.crafter and p.sat and p.work < 40_000.0)


def _drawn(low: float, high: float) -> Callable[[SimPlayer, SimWorld], float]:
    return lambda p, w: w.rng.uniform(low, high)


ACTIVITIES: tuple[Activity, ...] = (
    Activity("hunt", lambda p, w: likes.hunt(p.persona, p.mood.boredom),
             lambda p, w: w.rates.of(p.level)["hunt_min"] * w.rng.uniform(0.6, 1.6), _hunt),
    # the way to the giver takes off the score what it does in the game, a third on the average
    Activity("quest", lambda p, w: 0.8 * likes.quest(p.persona, p.step == "quest"),
             lambda p, w: w.rates.of(p.level)["quest_min"] * w.rng.uniform(0.5, 2.0), _quest),
    Activity("market_sell", _sell_likes, lambda p, w: w.rates.of(p.level)["sell_min"] * w.rng.uniform(0.6, 1.8), _sell),
    Activity("craft", _craft_likes, lambda p, w: w.rates.of(p.level)["craft_min"] * w.rng.uniform(1.0, 4.0), _craft),
    Activity("browse_shops", lambda p, w: likes.browse(p.persona), _drawn(1.0, 5.0), _browse),
    Activity("npc_sell", lambda p, w: likes.npc_sell(p.loot * 0.5, _minute(p, w)) if p.loot > 2000.0 else None,
             _drawn(0.5, 2.0), _npc),
    Activity("travel", lambda p, w: 0.25 + 0.2 * p.persona.openness, _drawn(4.0, 15.0), _travel, new=True),
    Activity("talk", lambda p, w: 0.2 + 0.25 * p.persona.social, _drawn(4.0, 15.0), _talk, new=True),
    Activity("help", lambda p, w: 0.15 + 0.25 * p.persona.agreeableness, _drawn(4.0, 12.0), _help, new=True),
    Activity("craft_service", lambda p, w: 0.25 + 0.2 * p.persona.economy if p.crafter else None, _drawn(10.0, 30.0),
             _serve, new=True),
    Activity("twink", lambda p, w: 0.45 if p.plan and p.plan.wants_twink() and not p.crafter else None, _drawn(30.0, 90.0),
             _twink, new=True),
)


@dataclass(frozen=True)
class Scored:
    """An activity and how much the player likes it now."""

    activity: Activity
    score: float


def options(p: SimPlayer, w: SimWorld) -> list[Scored]:
    """What the player could do, the best first."""
    out = []
    for a in ACTIVITIES:
        if a.new and p.plan is None:
            continue
        score = a.score(p, w)
        if score is not None:
            out.append(Scored(a, clamp(score + p.lift(a.step) + (likes.INERTIA if a.step == p.step else 0.0))))
    return sorted(out, key=lambda o: -o.score)


def party_time(p: SimPlayer, w: SimWorld, hours: float) -> None:
    _fight(p, w, hours, "party")
    p.note("party_hour", hours)
    if p.party.leader is p:
        p.note("led_hour", hours)
    w.talk(p, hours, w.rates.guess.talks[0], p.party.members)

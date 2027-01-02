"""
The ways: how a player may get what it wants. A way is open to whoever has what it takes, says which aims it serves and
makes the steps that belong to it more likely. A dwarf that crafts is one of the ways, not an aim.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from . import aim as a
from .view import PlayerView


def _always(_view: PlayerView) -> bool:
    return True


@dataclass(frozen=True)
class Way:
    """One way; the lifts are shares of the most a way may add to a score (:data:`plan.LIFT`)."""

    name: str
    title: str
    #: aim -> how well the way serves it (0-1)
    serves: dict[str, float]
    #: step or wish -> how much more likely (-1 to 1)
    lifts: dict[str, float]
    able: Callable[[PlayerView], bool] = _always
    #: the character it needs that the player may not have yet: ``crafter``, ``fighter``, ``healer``
    twink: str = ""
    #: goals it does not help with, though it serves the aim
    not_for: frozenset[str] = field(default_factory=frozenset)


WAYS: dict[str, Way] = {w.name: w for w in (
    Way("roam", "грати без плану: трохи всього", {a.FUN: 0.9, a.WORLD: 0.3},
        {"quest": 0.4, "browse_shops": 0.3, "talk": 0.4, "travel": 0.4, "hunt": -0.2, "party": -0.2}),
    Way("solo_hunt", "полювати самому", {a.GROWTH: 0.7, a.FUN: 0.4}, {"hunt": 0.8, "career": 0.5, "gear": 0.4, "party": -0.8}),
    Way("party_hunt", "качатися в паті", {a.GROWTH: 0.8, a.TOGETHER: 0.8, a.PEOPLE: 0.5, a.TALKING: 0.4},
        {"party": 0.8, "gear": 0.3, "talk": 0.2}),
    Way("steady_party", "триматися тих самих людей", {a.TOGETHER: 1.0, a.PEOPLE: 0.7},
        {"party": 1.0, "friends": 1.0, "talk": 0.4, "market_sell": -0.3}, lambda v: v.friends > 0),
    Way("lead_party", "збирати й водити паті", {a.RENOWN: 0.8, a.TOGETHER: 0.6, a.TALKING: 0.6},
        {"party": 0.8, "lead": 1.0, "talk": 0.3}, lambda v: v.level >= 15, not_for=frozenset({"own_clan"})),
    Way("raids", "ходити на рейд-босів", {a.RENOWN: 0.8, a.TOGETHER: 0.7, a.GROWTH: 0.5, a.FUN: 0.4},
        {"raid": 1.0, "party": 0.4, "gear": 0.3, "talk": 0.2}, lambda v: v.raids, not_for=frozenset({"own_clan"})),
    Way("join_clan", "знайти собі клан", {a.PEOPLE: 0.9, a.TOGETHER: 0.6, a.TALKING: 0.4},
        {"clan": 1.0, "talk": 0.6, "party": 0.4}, lambda v: v.level >= 10 and not v.clan),
    Way("clan_life", "жити життям клану", {a.PEOPLE: 0.9, a.TOGETHER: 0.7, a.RENOWN: 0.4},
        {"clan": 1.0, "party": 0.5, "talk": 0.5}, lambda v: v.clan, not_for=frozenset({"clan", "own_clan"})),
    Way("lead_clan", "заснувати клан і вести його", {a.RENOWN: 1.0, a.PEOPLE: 0.5},
        {"clan": 1.0, "lead": 0.8, "talk": 0.6, "hunt": 0.2}, lambda v: v.level >= 20 and (v.leader or not v.clan)),
    Way("pet", "завести й ростити улюбленця", {a.FUN: 0.6, a.WORLD: 0.4, a.RENOWN: 0.2}, {"pet": 1.0, "quest": 0.2, "party": -0.2},
        lambda v: v.pets, not_for=frozenset({"own_clan"})),
    Way("help", "допомагати новачкам", {a.PEOPLE: 0.6, a.TALKING: 0.7, a.FUN: 0.3}, {"help": 1.0, "talk": 0.7}),
    Way("small_talk", "говорити з людьми в місті", {a.TALKING: 0.8, a.PEOPLE: 0.6, a.FUN: 0.4},
        {"talk": 1.0, "browse_shops": 0.3, "hunt": -0.2, "party": -0.3}),
    Way("sell_loot", "продавати здобич у своїй крамниці", {a.TRADE: 0.7, a.GROWTH: 0.2},
        {"market_sell": 0.5, "market_trip": 0.8, "offline_shop": 1.0, "npc_sell": -0.4, "hunt": 0.2, "party": -0.5}),
    Way("resell", "купувати дешевше, продавати дорожче", {a.TRADE: 1.0, a.TALKING: 0.3},
        {"shop_buy": 1.0, "browse_shops": 0.8, "market_sell": 0.5, "market_trip": 0.6, "offline_shop": 1.0, "resell": 1.0,
         "party": -0.6}, lambda v: v.wealth > 0.5),
    Way("gather", "добувати те, що інші шукають", {a.TRADE: 0.7, a.WORLD: 0.4, a.CRAFT: 0.3},
        {"gather": 1.0, "hunt": 0.5, "market_sell": 0.2, "offline_shop": 0.8, "party": -0.4}),
    Way("craft_sale", "робити речі на продаж", {a.CRAFT: 1.0, a.TRADE: 0.8},
        {"craft": 1.0, "market_sell": 0.2, "market_buy": 0.6, "offline_shop": 1.0, "recipe": 0.5, "party": -0.5},
        lambda v: v.crafter),
    Way("craft_service", "крафтити з матеріалів клієнта", {a.CRAFT: 0.8, a.PEOPLE: 0.4, a.TRADE: 0.5},
        {"craft_service": 1.0, "talk": 0.4, "recipe": 0.6, "party": -0.5}, lambda v: v.crafter),
    Way("craft_own", "крафтити для своїх", {a.CRAFT: 0.6, a.TOGETHER: 0.5, a.GROWTH: 0.3},
        {"craft": 0.8, "handover": 1.0, "help": 0.4}, lambda v: v.crafter and (v.clan or v.friends > 0 or v.twinks > 0)),
    Way("raise_crafter", "завести собі гнома-крафтера", {a.CRAFT: 0.9, a.TRADE: 0.4},
        {"twink": 1.0, "hunt": 0.4, "party": -0.4}, lambda v: not v.crafter, twink="crafter"),
    Way("quests", "проходити квести", {a.WORLD: 1.0, a.FUN: 0.6, a.GROWTH: 0.4}, {"quest": 1.0, "career": 0.5, "travel": 0.4, "party": -0.6}),
    Way("explore", "ходити в нові місця", {a.WORLD: 0.9, a.FUN: 0.5}, {"travel": 1.0, "quest": 0.3, "hunt": 0.1, "party": -0.6}),
)}

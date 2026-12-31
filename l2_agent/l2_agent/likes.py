"""
How much a player likes a step, from its persona, its mood and what the step brings: the part of the choice that needs
no game. :class:`character.Character` asks here, and so does the simulator (:mod:`l2_agent.playsim`).
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence

from .persona import clamp

#: options this far below the best are not considered
SPREAD = 0.25
#: the step under way gets this much on top, so the player does not waver
INERTIA = 0.06
#: how much who became a crafter likes to work for sale, whatever it brings: at 0.35 the one crafter of a run of 230
#: agents (2026-12-26) left it for quests and hunting each time, and no store of the world had shots
CRAFT_LIKED = 0.5
#: ... and how much everybody likes to sit in a store of its own, and to go to a market for it. At 0.3 and 0.2 quests
#: and hunting won nearly always: 230 agents opened 15 stores in 75 minutes (2026-12-26). Goods that found no buyer
#: are not put up again (:class:`~.market.demand.DemandMemory`), so nobody sits there for nothing all day
SELL_LIKED, TRIP_LIKED = 0.5, 0.4
#: ... and how much more a crafter with a full shelf: it made the goods to sell them. Three of six crafters made
#: 2600-3000 soulshots each on 2026-12-26 and opened no store in 3.5 hours: at 0.51 it lost to a quest of 0.64
WARES_LIKED = 0.25
#: ... and how much it likes to sit in a craft store for others: under its own work, over a stroll through the stores
SERVE_LIKED = 0.45
#: the goods for its piece are all there and the crafter sits here; ... in another town
ORDER_LIKED, ORDER_AWAY = 0.9, 0.8
#: ... and how much less anybody likes it after each stay that sold nothing: 129 of 143 stays of 2026-12-27 did not,
#: and the next one began a minute or two later: 41 % of the time alone went by in stores
VAIN_FACTOR = 0.45
#: after a stay in its store a crafter likes to work so much more, and to sit down again so much less, until it did
CRAFT_AFTER_SALE = 0.2


def squash(gain: float, minute: float) -> float:
    """0 to 1: half for what ten minutes of play bring."""
    return max(gain, 0.0) / (max(gain, 0.0) + minute * 10.0)


def hunt(persona, bored: float) -> float:
    return 0.42 + 0.22 * persona.progress - 0.3 * bored


def quest(persona, started: bool) -> float:
    return 0.55 + 0.2 * persona.conscientiousness if started else 0.42 + 0.3 * persona.exploration


def travel(persona, over: float) -> float:
    """``over``: the levels since it could leave its first region."""
    return clamp(0.35 + 0.12 * over + 0.2 * persona.openness)


def browse(persona) -> float:
    return 0.2 + 0.25 * persona.economy + 0.15 * persona.openness


def bargain(persona) -> float:
    return 0.4 + 0.2 * persona.economy


def craft(persona, gain: float, minute: float, sat: bool) -> float:
    """Work for sale; ``sat``: it was in its store since it worked last."""
    return clamp(CRAFT_LIKED + 0.4 * squash(gain, minute) + 0.25 * persona.economy + CRAFT_AFTER_SALE * sat)


def sell(persona, gain: float, minute: float, wares: float = 0.0, vain: float = 0.0, rest: bool = False) -> float:
    """
    A stay in its own store. ``wares``: how full the shelf of a crafter is; ``vain``: the stays that sold nothing;
    ``rest``: a crafter with an order that has sat already.
    """
    liked = clamp(SELL_LIKED + 0.5 * squash(gain, minute) + 0.15 * (persona.economy - 0.5) + WARES_LIKED * wares)
    if rest:  # with a full shelf the work and the store are both at 1: it would sit down again
        liked -= CRAFT_AFTER_SALE
    return liked * VAIN_FACTOR ** (vain * (1.0 - wares))


def serve(persona, gain: float, minute: float, wares: float = 0.0, vain: float = 0.0) -> float:
    """
    A stay in a craft store, for the fees of others. With goods of its own work on the shelf (``wares``) it sells them first:
    a character has one store at a time, and the market lives on what the crafters sell.
    """
    liked = clamp(SERVE_LIKED + 0.4 * squash(gain, minute) + 0.15 * (persona.economy - 0.5))
    return liked * (1.0 - 0.5 * wares) * VAIN_FACTOR ** vain


def order(persona, use: str, saves: float, minute: float, here: bool) -> float:
    """
    All the goods for a thing are there and a crafter makes it: for the character itself hardly anything comes before it, in
    another town (not ``here``) a little less; a thing to sell is trade like any other.
    """
    liked = ORDER_LIKED if use != "sale" else TRIP_LIKED + 0.5 * squash(saves, minute) + 0.2 * (persona.economy - 0.5)
    return clamp(liked if here else liked * ORDER_AWAY)


def trip(persona, gain: float, minute: float) -> float:
    return clamp(TRIP_LIKED + 0.5 * squash(gain, minute) + 0.2 * (persona.economy - 0.5))


def offline_shop(persona) -> float:
    return clamp(0.6 + 0.3 * persona.economy)


def npc_sell(adena: float, minute: float) -> float:
    return clamp(0.2 + 0.4 * min(adena / (minute * 5.0), 1.0))


def pick(options: Sequence, noise: float, rng: random.Random):
    """One of ``options`` (each with a ``score``, the best first): mostly the best, now and then one a little worse."""
    best = [o for o in options if o.score >= options[0].score - SPREAD]
    weights = [math.exp((o.score - best[0].score) / noise) for o in best]
    return rng.choices(best, weights=weights)[0]

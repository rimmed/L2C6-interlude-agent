"""
How many recommendations a day the rules of :mod:`l2_agent.society.recommend` come to, without a server:

    python -m l2_agent.testing.recs_sim [--players 410] [--days 30]

The personas are those of the live agents (drawn from ``aden001`` ...), the decision is :class:`RecWish` itself. What happens to
them is GUESSED (:data:`DEEDS`: how often a day; a party meets friends again), so the numbers are estimates to choose the weights
by, not a measure.
"""

from __future__ import annotations

import argparse
import random
import statistics

from ..persona import Persona
from ..society.memory import NUDGES, Person
from ..society.recommend import AGAIN_S, DAY_S, KEY_MEMBER, MOOD, RecWish, credit, owes

#: deeds of others for one agent a day, a guess
DEEDS = {"raised": 0.15, "healed": 0.2, "buffed": 0.7, "gift": 0.3, "deal": 2.0, "crafted": 0.5}
#: parties of half an hour and more a day, how many others are in one, of these known from before; raids and Rifts a day
PARTIES, MATES, KNOWN, RAIDS = 3.0, 5, 0.5, 0.3
NUDGE = {"raised": "raised_me", "healed": "healed_me", "buffed": "buffed_me", "gift": "gift", "deal": "deal", "party": "party"}
GIVES, LOSES = 9, 3


def often(rng: random.Random, mean: float) -> int:
    return sum(rng.random() < mean / 20 for _ in range(20))


def simulate(players: int = 410, days: int = 30, seed: int = 1) -> dict:
    rng = random.Random(seed)
    personas = [Persona.draw(f"aden{i + 1:03}") for i in range(players)]
    knows: list[dict[int, Person]] = [{} for _ in range(players)]
    have, given = [0] * players, [0] * players
    reasons: dict[str, int] = {}
    for day in range(days):
        left = [GIVES] * players
        have = [max(0, h - LOSES) for h in have]
        for i, p in enumerate(personas):
            deeds: list[tuple[int, str, float]] = []
            others = [j for j in range(players) if j != i]
            for kind, mean in DEEDS.items():
                deeds += [(rng.choice(others), kind, 0.0) for _ in range(often(rng, mean))]
            for _ in range(often(rng, PARTIES)):
                friends = list(knows[i])
                mates = {rng.choice(friends) if friends and rng.random() < KNOWN else rng.choice(others) for _ in range(MATES)}
                deeds += [(j, "party", KEY_MEMBER if n < 2 else 0.0) for n, j in enumerate(mates)]
                if rng.random() < RAIDS / PARTIES:
                    deeds += [(j, "raid", 0.0) for j in mates]
            for n, (j, kind, more) in enumerate(deeds):
                now = (day + 1 + (n + 1) / (len(deeds) + 1) * 0.5) * DAY_S
                person = knows[i].setdefault(j, Person())
                credit(person, kind, now, more)
                person.attitude = min(1.0, person.attitude + NUDGES.get(NUDGE.get(kind, ""), 0.0))
                wish = RecWish(owes(person, now), person.attitude, p.agreeableness, p.extraversion, p.conscientiousness,
                               p.honesty, 40, left[i], now - person.gave_rec if person.gave_rec else AGAIN_S)
                if wish.remembers(rng) and wish.wants(mood=rng.uniform(-MOOD, MOOD)) and have[j] < 255:
                    person.gave_rec, person.merits = now, []
                    left[i] -= 1
                    given[i] += 1
                    have[j] += 1
                    reasons[kind] = reasons.get(kind, 0) + 1
    daily = sorted(g / days for g in given)
    return {"a day": round(statistics.mean(daily), 2), "median": round(statistics.median(daily), 2),
            "most": round(daily[-1], 2), "almost never": round(sum(d < 0.1 for d in daily) / players, 2),
            "has 30": round(sum(h >= 30 for h in have) / players, 2), "full": sum(h >= 255 for h in have),
            "for": dict(sorted(reasons.items(), key=lambda kv: -kv[1]))}


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m l2_agent.testing.recs_sim", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--players", type=int, default=410)
    p.add_argument("--days", type=int, default=30)
    args = p.parse_args()
    for name, value in simulate(args.players, args.days).items():
        print(f"{name:13} {value}")


if __name__ == "__main__":
    main()

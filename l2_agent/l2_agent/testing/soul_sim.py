"""
What a crowd of players would do about special abilities, without a server: each persona holds a usual weapon of its class and
level, and the real :class:`~l2_agent.soulcrystal.choice.SaChoice` decides whether it wants an ability and which, so which crystal::

    python -m l2_agent.testing.soul_sim --players 800

Beside it the same players as if nobody ever fought another player, to see what those fights change.
"""

from __future__ import annotations

import argparse
import os
import random
from collections import Counter
from types import SimpleNamespace

from ..gear import ARROWS, GearRater, grade_of
from ..knowledge import Knowledge
from ..persona import Persona
from ..regions import BOW, DAGGER, weapon_kind
from ..soulcrystal.choice import SaChoice
from ..soulcrystal.price import CrystalPrice
from ..soulcrystal.rules import SoulRules, ability
from ..soulcrystal.worth import SaWorth

#: who plays what: a class of the second profession (its id); the share of each is about even
CLASSES = {"Gladiator": 2, "Warlord": 3, "Paladin": 5, "Treasure Hunter": 8, "Hawkeye": 9, "Sorcerer": 12, "Bishop": 16, "Destroyer": 46,
           "Tyrant": 48, "Spellhowler": 40, "Bounty Hunter": 55}
#: critical blows of 1000 with such a weapon in such hands, as the window shows them
CRITICAL = {DAGGER: 190, BOW: 170}
#: who has changed to the grade within so many levels has the use of an ability for long
EARLY = 8
LEVELS = {"C": (40, 51), "B": (52, 60)}


def weapons_of(knowledge, grade: str) -> dict[str, list[int]]:
    """Class -> the weapons of the grade it would hold that take an ability at a smith of a town."""
    book = knowledge.soul_book(SoulRules)
    rows = []
    for item_id in {v.weapon for i in range(1, 9300) for v in knowledge.soul_variants(i, ability) if not v.mammon}:
        row = knowledge.item(item_id)
        if row is not None and grade_of(row) == grade:
            rows.append(row)
    out = {}
    for name, class_id in CLASSES.items():
        char = SimpleNamespace(items=[], level=LEVELS[grade][1], class_id=class_id, skills=[])
        rater = GearRater(SimpleNamespace(char=char, knowledge=knowledge))
        able = []
        for row in rows:  # with arrows in the bag, and the weapon itself: otherwise it suits nobody
            char.items = [{"item_id": i, "object_id": i, "count": 1} for i in (row["item_id"], *ARROWS.values())]
            if rater.suits(row) and (rater.mage or weapon_kind(row) in rater.own_weapons()):
                able.append((rater.strength(row), int(row["item_id"])))
        out[name] = [i for _, i in sorted(able, reverse=True)[:5]]
    return out if book is not None else {}


def player(knowledge, name: str, class_id: int, weapon: int, level: int, peace: bool = False):
    """(persona, choice) of one player with the weapon in its hand, enough adena and the crystals at their usual price."""
    persona = Persona.draw(name)
    items = [{"item_id": weapon, "object_id": 1, "count": 1, "equipped": 1}, *({"item_id": i, "object_id": i, "count": 500} for i in ARROWS.values())]
    char = SimpleNamespace(items=items, level=level, class_id=class_id, skills=[], critical=CRITICAL.get(weapon_kind(knowledge.item(weapon)), 85))
    session = SimpleNamespace(char=char, knowledge=knowledge, adena=5_000_000)
    value = lambda item_id: knowledge.item_price(item_id) * 0.8  # noqa: E731
    book = lambda: knowledge.soul_book(SoulRules)  # noqa: E731
    rater = GearRater(session)
    worth = SaWorth(session, rater, persona, value, name)
    if peace:
        worth.pvp_share = lambda: 0.0
    return persona, SaChoice(session, rater, worth, CrystalPrice(book, value), book)


def crowd(knowledge, grade: str, players: int) -> dict:
    """What ``players`` personas want: by class, by colour, and how many want another ability because of the fights with players."""
    arms, out = weapons_of(knowledge, grade), {"wants": Counter(), "of": Counter(), "abilities": {}, "crystals": Counter(), "other": 0, "early": [0, 0], "share": []}
    for n in range(players):
        name, rng = f"sim{n}", random.Random(n)
        kind = rng.choice([c for c in CLASSES if arms[c]])
        weapon, level = rng.choice(arms[kind]), rng.randint(*LEVELS[grade])
        _, choice = player(knowledge, name, CLASSES[kind], weapon, level)
        out["of"][kind] += 1
        out["share"].append(choice.worth.pvp_share())
        plan = choice.plan()
        if level < LEVELS[grade][0] + EARLY:
            out["early"][0] += plan is not None
            out["early"][1] += 1
        if plan is None:
            continue
        out["wants"][kind] += 1
        out["abilities"].setdefault(kind, Counter())[plan.ability.name] += 1
        c = choice.rules().crystals[plan.ability.crystal]
        out["crystals"][f"{c.color} {c.stage}"] += 1
        calm = player(knowledge, name, CLASSES[kind], weapon, level, peace=True)[1].plan()
        out["other"] += calm is None or calm.ability.product != plan.ability.product
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--players", type=int, default=800)
    args = p.parse_args()
    os.environ.setdefault("L2_KB", "local")
    knowledge = Knowledge()
    for grade in LEVELS:
        r = crowd(knowledge, grade, args.players)
        wants = sum(r["wants"].values())
        print(f"{grade}: {wants / args.players:.0%} want an ability ({r['early'][0] / max(r['early'][1], 1):.0%} in the first {EARLY} levels of the grade), {r['other'] / max(wants, 1):.0%} of them another one (or one at all) only for the fights "
              f"with players, whose share is {sum(r['share']) / len(r['share']):.0%} on average")
        print("   crystals: " + ", ".join(f"{k} {n / max(wants, 1):.0%}" for k, n in r["crystals"].most_common()))
        for kind, n in r["of"].items():
            print(f"   {kind:16} {r['wants'][kind] / n:4.0%}  " + ", ".join(f"{a} {c}" for a, c in r["abilities"].get(kind, Counter()).most_common(5)))


if __name__ == "__main__":
    main()

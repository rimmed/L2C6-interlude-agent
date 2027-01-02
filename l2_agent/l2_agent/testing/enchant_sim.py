"""
What a crowd of players does with its enchant scrolls, without a server: each persona gets the same gear and the same scrolls
and the real :class:`~l2_agent.enchant.desk.EnchantDesk` decides; the server's part is the dice of :mod:`l2_agent.enchant.rules`::

    python -m l2_agent.testing.enchant_sim --players 1000
"""

from __future__ import annotations

import argparse
import os
import random
from collections import Counter
from types import SimpleNamespace

from ..enchant import rules
from ..enchant.choice import EnchantChoice
from ..enchant.desk import EnchantDesk
from ..enchant.enchanter import BROKEN, RAISED, RESET
from ..enchant.taste import RiskTaste
from ..enchant.wish import ScrollWish
from ..gear import GRADE_LEVEL, GearRater
from ..knowledge import Knowledge
from ..persona import Mood, Persona

#: grade -> a fighter's usual weapon, body, gloves, boots, helmet, a ring of the grade
KITS = {"D": (2499, 352, 2447, 2423, 2411, 881), "C": (135, 356, 2460, 2436, 2414, 886), "B": (79, 2384, 5712, 5736, 2417, 895)}
HUMAN_FIGHTER_2ND = 2


class Table:
    """The server's part: a scroll is used up and the dice fall."""

    def __init__(self, session, rng: random.Random):
        self.session, self.rng = session, rng
        self.refused: set[int] = set()

    def read(self, scroll: dict, piece: dict) -> str:
        items, kind = self.session.char.items, rules.SCROLLS[scroll["item_id"]]
        items.remove(scroll)
        if self.rng.random() < rules.chance(kind, self.session.knowledge.item(piece["item_id"]), piece["enchant"]):
            piece["enchant"] += 1
            return RAISED
        if kind.fails == rules.RESETS:
            piece["enchant"] = 0
            return RESET
        items.remove(piece)
        return BROKEN


def player(knowledge, name: str, grade: str, weapon_scrolls: int, armor_scrolls: int, level: int | None = None):
    """(persona, session, desk, wish) of one player with the kit of ``grade`` and a second weapon."""
    persona, rng = Persona.draw(name), random.Random(name)
    entry = lambda oid, item_id, worn: {"object_id": oid, "item_id": item_id, "count": 1, "enchant": 0, "equipped": int(worn)}  # noqa: E731
    items = [entry(n, i, True) for n, i in enumerate(KITS[grade], 1)] + [entry(50, KITS[grade][0], False)]
    items += [entry(100 + n, rules.PLAIN[grade][0], False) for n in range(weapon_scrolls)]
    items += [entry(200 + n, rules.PLAIN[grade][1], False) for n in range(armor_scrolls)]
    char = SimpleNamespace(items=items, level=level or GRADE_LEVEL[grade] + 4, class_id=HUMAN_FIGHTER_2ND, skills=[])
    session = SimpleNamespace(char=char, knowledge=knowledge, adena=300_000, idle=lambda _s: None,
                              item_count=lambda i: sum(e["item_id"] == i for e in char.items))
    value = lambda item_id: knowledge.item_price(item_id) * 0.8  # noqa: E731
    choice = EnchantChoice(session, GearRater(session), RiskTaste(persona, Mood(persona), seed=name), value)
    wish = ScrollWish(choice)
    return persona, session, EnchantDesk(session, choice, Table(session, rng), wish, rng=rng), wish


def crowd(knowledge, grade: str, players: int, weapon_scrolls: int = 8, armor_scrolls: int = 12) -> dict:
    """What ``players`` personas made of their scrolls."""
    out = {"weapon": Counter(), "armor": Counter(), "read": Counter(), "broken": Counter(), "kept": Counter(), "wants": Counter()}
    for n in range(players):
        persona, session, desk, wish = player(knowledge, f"sim{n}", grade, weapon_scrolls, armor_scrolls)
        out["wants"][tuple(sorted(wish.wants()))] += 1
        while desk.options(True):
            had = len(session.char.items)
            desk.run("read")
            if len(session.char.items) == had:
                break
        broke = desk.taste.broken
        plus = [(e["enchant"], knowledge.item(e["item_id"])["type"]) for e in session.char.items if e["equipped"]]
        out["weapon"][max((p for p, t in plus if t == "Weapon"), default=-1)] += 1
        out["armor"][max((p for p, t in plus if t == "Armor"), default=-1)] += 1
        for kind, item_id, had in (("weapon", rules.PLAIN[grade][0], weapon_scrolls), ("armor", rules.PLAIN[grade][1], armor_scrolls)):
            out["read"][kind] += had - session.item_count(item_id)
            out["kept"][kind] += min(wish.keeps().get(item_id, 0), session.item_count(item_id))
        out["broken"][min(broke, 3)] += 1
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--players", type=int, default=1000)
    args = p.parse_args()
    os.environ.setdefault("L2_KB", "local")
    knowledge, n = Knowledge(), args.players
    for grade in KITS:
        r = crowd(knowledge, grade, n)
        share = lambda c: ", ".join(f"{k:+d} {v / n:.0%}" for k, v in sorted(c.items()))  # noqa: E731
        print(f"{grade}: weapon scrolls read {r['read']['weapon'] / n / 8:.0%}, armor {r['read']['armor'] / n / 12:.0%}; "
              f"kept {r['kept']['weapon'] / n:.1f} / {r['kept']['armor'] / n:.1f}")
        print(f"   best weapon: {share(r['weapon'])}\n   best armor:  {share(r['armor'])}")
        print(f"   pieces broken: {share(r['broken'])}; would buy: {r['wants'].most_common(4)}")


if __name__ == "__main__":
    main()

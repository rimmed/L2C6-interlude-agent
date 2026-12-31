"""
The raid bosses of some levels with what a full party may expect of them: whether it can take the boss, how long the fight
is, what falls. The strength is counted for one party of nine and for two, five levels above the boss (the drop is whole
up to there), the tank on healing potions.

    python -m l2_agent.testing.raid_table [--from 20 --to 39] [--out table.md]
"""

from __future__ import annotations

import argparse
from pathlib import Path

from l2_client.tools.data import item_data

from ..raid.book import Boss, boss, bosses
from ..raid.forecast import GREATER_POTION, POTION, RaidForecast
from ..tactics.facts.party import PartyProfile
from .books import open_books
from .tactic_table import WEAPONS, seats

ABOVE = 5
YOUNG = "Human Knight + Cleric + Elven Oracle + Warrior + Rogue + Assassin + Orc Shaman + Orc Raider + Elven Scout"
GROWN = "Paladin + Bishop + Elven Elder + Prophet + Gladiator + Hawkeye + Phantom Ranger + Treasure Hunter + Sorcerer"
WEAPON = {**WEAPONS, "Rogue": "BOW", "Assassin": "DAGGER", "Elven Scout": "BOW"}


def forecast(boss: Boss, above: int = ABOVE, parties: int = 1, potion: float = POTION) -> RaidForecast:
    level = boss.level + above
    line = GROWN if level >= 40 else YOUNG
    return RaidForecast.of(PartyProfile.of(seats(" + ".join([line] * parties), level, WEAPON)), boss, potion)


def verdict(boss: Boss) -> str:
    if forecast(boss).fits:
        return "одне паті"
    if forecast(boss, potion=GREATER_POTION).fits:
        return "одне паті, великі зілля"
    return "два паті" if forecast(boss, parties=2).fits else "більше двох"


def table(least: int, most: int, name) -> str:
    out = ["| Рівень | Бос | Сили | Бій, хв | Напруга | Охорона | Дроп (шанс) |", "|---|---|---|---|---|---|---|"]
    for b in sorted(map(boss, bosses(least, most)), key=lambda b: (b.level, b.name)):
        f = forecast(b)
        drops = sorted(b.drops, key=lambda d: -d.chance)
        falls = ", ".join(f"{name(d.item_id)}{f' x{d.count:.0f}' if d.count > 1 else ''} {d.chance:.0%}" for d in drops)
        out.append(f"| {b.level} | {b.name} | {verdict(b)} | {f.fight_s / 60:.0f} | {f.strain:.0%} | "
                   f"{sum(n for _, n in b.guards)} | {falls} |")
    return "\n".join(out)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--from", dest="least", type=int, default=20)
    p.add_argument("--to", dest="most", type=int, default=39)
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    item_data.load_item_data()
    open_books()
    text = table(a.least, a.most, item_data.get_item_name)
    a.out.write_text(text + "\n") if a.out else print(text)


if __name__ == "__main__":
    main()

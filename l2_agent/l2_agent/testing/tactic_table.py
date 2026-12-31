"""
The tactics the rules build for the party sets of the project, in a small room, a large room and in a field: a table to
be looked through before anything of it reaches the game, and again after every change of the rules.

    python -m l2_agent.testing.tactic_table [--why Б4] [--out table.md]

The members are of level 48 in C grade gear with the buffs of the party; the weapons are the usual ones of the classes
(what a member holds is seen in the game). The monsters of the field come from the datapack.
"""

from __future__ import annotations

import argparse
import time
from functools import lru_cache

from ..rooms.table import Mob, dungeons, mob
from ..tactics.director import Choice, TacticDirector
from ..tactics.facts.abilities import abilities, class_name
from ..tactics.facts.pack import PackProfile
from ..tactics.facts.party import PartyProfile, Seat
from ..tactics.facts.place import FieldPlace, RoomPlace
from ..tactics.facts.situation import Situation
from .books import open_books

LEVEL = 48
#: notes/Набори паті.md of the project
SETS = {
    "Б1": "Bishop + Paladin", "Б2": "Prophet + Destroyer", "Б3": "Shillien Elder + Phantom Ranger",
    "Б4": "Warcryer + Shillien Knight + Blade Dancer", "Б5": "Bishop + Temple Knight + Hawkeye",
    "Б6": "Overlord + Tyrant + Bounty Hunter", "Б7": "Bishop + Paladin + Gladiator + Blade Dancer",
    "Б8": "Shillien Elder + Shillien Knight + Abyss Walker + Phantom Ranger",
    "Б9": "Bishop + Prophet + Dark Avenger + Warlord + Treasure Hunter",
    "Б10": "Elven Elder + Sword Singer + Temple Knight + Silver Ranger + Plainswalker",
    "М1": "Elven Elder + Spellsinger", "М2": "Shillien Elder + Spellhowler", "М3": "Bishop + Necromancer",
    "М4": "Prophet + Paladin + Sorcerer", "М5": "Shillien Elder + Spellhowler + Sorcerer",
    "М6": "Elven Elder + Temple Knight + Spellsinger", "М7": "Bishop + Dark Avenger + Sorcerer + Necromancer",
    "М8": "Elven Elder + Temple Knight + Spellsinger + Sorcerer",
    "М9": "Bishop + Elven Elder + Paladin + Sorcerer + Spellsinger",
    "М10": "Shillien Elder + Prophet + Shillien Knight + Spellhowler + Necromancer",
    "С1": "Prophet + Warlock", "С2": "Elven Elder + Elemental Summoner", "С3": "Shillien Elder + Phantom Summoner",
    "С4": "Bishop + Paladin + Warlock", "С5": "Elven Elder + Temple Knight + Elemental Summoner",
    "С6": "Warcryer + Shillien Knight + Phantom Summoner", "С7": "Bishop + Dark Avenger + Warlock + Necromancer",
    "С8": "Shillien Elder + Shillien Knight + Phantom Summoner + Spellhowler",
    "С9": "Bishop + Prophet + Paladin + Warlock + Elemental Summoner",
    "С10": "Elven Elder + Sword Singer + Temple Knight + Elemental Summoner + Phantom Summoner",
}
#: what is in the hand, by the skills of the class: the first of these it has skills for
WEAPONS = {"Destroyer": "SWORD", "Bounty Hunter": "BLUNT", "Warlord": "POLE", "Gladiator": "DUAL", "Blade Dancer": "DUAL",
           "Tyrant": "DUALFIST", "Hawkeye": "BOW", "Silver Ranger": "BOW", "Phantom Ranger": "BOW", "Treasure Hunter": "DAGGER",
           "Plainswalker": "DAGGER", "Abyss Walker": "DAGGER"}


@lru_cache(maxsize=1)
def _classes() -> dict[str, int]:
    same = lambda n: n.replace(" ", "").lower()
    return {same(class_name(i)): i for i in range(119)}


def seats(line: str, level: int = LEVEL, weapons: dict[str, str] = WEAPONS) -> list[Seat]:
    """``Bishop + Paladin`` as members."""
    out = []
    for i, name in enumerate(line.split(" + ")):
        class_id = _classes()[name.replace(" ", "").lower()]
        assert abilities(class_id, level), name
        out.append(Seat(class_id, level, i + 1, weapons.get(name, "SWORD")))
    return out


def room(dungeon: str, count: int, level: float) -> PackProfile:
    """The spawn area of a dungeon with so many monsters whose level is the nearest."""
    found = []
    for s in dungeons()[dungeon].spawns:
        if s.count == count:
            mobs = tuple((m, n) for i, n in s.npcs if (m := mob(i)) is not None)
            found.append(PackProfile(mobs, float(s.respawn[0])))
    return min(found, key=lambda p: (abs(p.level - level), -p.wild))


def places(level: float = LEVEL - 2) -> dict[str, tuple[PackProfile, object]]:
    return {"Кімната на 4": (room("CatacombOfTheBranded", 4, level), RoomPlace.plain()),
            "Кімната на 8": (room("CatacombOfTheBranded", 8, level), RoomPlace.plain()),
            "Поле": (PackProfile(FIELD, 60.0), FieldPlace())}


#: a group of a field: Trisalim Tarantulas, which attack, and Trisalim Spiders, which do not, as ``geo.dungeons.monsters``
#: gives them; one has a fourth of the HP of a monster of the catacombs
FIELD = ((Mob(20561, "Trisalim Tarantula", 46, 1943, 366, 271, 278, 1000, 300, 182), 2),
         (Mob(20560, "Trisalim Spider", 45, 1870, 415, 217, 278, 0, 300, 176), 2))

AMOUNT = {1: "по одному"}
PLACE = {"inside": "на місці", "corner": "у кутку", "corridor": "у коридорі", "apart": "осторонь"}
PULL = {"gather": "збирає", "show": "показується й відходить", "strike": "б'є першим", "shoot": "стріляє здалеку", "servitor": "пет приводить"}
CONTROL = {"none": "", "hold": "тримає решту", "sleep": "присипляє зайвих", "root": "приковує зайвих", "stun": "глушить групу",
           "kite": "відходить і стріляє"}


def words(s: Situation, c: Choice) -> str:
    """A tactic as one would say it."""
    if c.tactic is None:
        return f"Відмова: {c.refused}"
    t, r = c.tactic, c.rating
    name = lambda oid: next(f.name for f in s.party.everyone if f.object_id == oid)
    n = t.amount.count
    much = "усіх разом" if n == s.pack.count and n > 1 else AMOUNT.get(n, f"по {n}")
    out = [much, PLACE[t.place.kind], PULL[t.pull.how] if t.pull.how == "servitor" else f"{name(t.pull.by)} {PULL[t.pull.how]}"]
    if t.hit.how == "all":
        out.append("удар по площі")
    if t.control.how != "none":
        out.append(f"{name(t.control.by)} {CONTROL[t.control.how]}")
    return f"{', '.join(out)}. HP {r.low:.0%}, {r.kills_min:.1f}/хв"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--why", default="", help="the journal of one set")
    p.add_argument("--out", default="")
    args = p.parse_args()
    open_books()
    director, rows, took = TacticDirector(), [], []
    where = places()
    for name, line in SETS.items():
        if args.why and name != args.why:
            continue
        party, cells = PartyProfile.of(seats(line)), []
        for title, (pack, place) in where.items():
            s = Situation(party, place, pack)
            began = time.perf_counter()
            c = director.choose(s)
            took.append(time.perf_counter() - began)
            cells.append(words(s, c))
            if args.why:
                print(f"\n{title}: {pack.count} мобів, агресивних {pack.wild}, рівень {pack.level:.0f}")
                print("\n".join("  " + x for x in c.journal()))
                for score, t, r in c.others[:6]:
                    print(f"    {score:5.2f} {words(s, Choice(t, r))} | {r.line()}")
        rows.append(f"| {name} | {line} | " + " | ".join(cells) + " |")
    text = "\n".join([f"| № | Склад | {' | '.join(where)} |", "|---" * (2 + len(where)) + "|", *rows])
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    if not args.why:
        print(text)
    print(f"\n{sum(took) / len(took) * 1000:.0f} ms a situation, {max(took) * 1000:.0f} at most")


if __name__ == "__main__":
    main()

"""
Which recipes dwarves of all levels keep, on servers of all levels, with the items, recipes and merchants of the game:
``python -m tests.recipe_bench`` from ``l2_agent/`` prints a table. No server, no knowledge service.

A crowd of players of the server's level asks in the chat for what players of their level and purse wear. The dwarf
hears some of it, chooses its recipes (:class:`l2_agent.craft.shelf.RecipeShelf`), and its book is then judged by what
the whole crowd would buy. How often players buy and how much they carry are estimates.
"""

from __future__ import annotations

import argparse
import logging
import random
import re
import shutil
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent.craft import CraftCircle, Recipe
from l2_agent.craft.circle import ANY
from l2_agent.gear import _slot
from l2_agent.store import file_record
from tests.test_crafter import CrafterCase, _row

DATA = Path(__file__).parents[2] / "L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data"
GRADES = ("D", "C", "B", "A", "S")
#: the level each grade of gear is worn from
WORN_FROM = {"D": 20, "C": 40, "B": 52, "A": 61, "S": 76}
#: Create Item and Crystallize: the level each skill level is learned at
CREATE_AT, CRYSTALLIZE_AT = (5, 20, 28, 36, 43, 49, 55, 62, 70), (20, 40, 52, 60, 70)
#: the shots of each grade, soulshots, spiritshots and blessed spiritshots: no merchant has them
SHOTS = {"D": (1463, 2510, 3948), "C": (1464, 2511, 3949), "B": (1465, 2512, 3950), "A": (1466, 2513, 3951),
         "S": (1467, 2514, 3952)}
#: where the dwarf stands: the merchants with the most to sell
GIRAN = (82480, 149087, -3464)
SHOT_IDS = frozenset(i for ids in SHOTS.values() for i in ids)
#: adena a player of the level carries for gear (estimate); each has between a third and three times that
PURSE = ((20, 150e3), (40, 1.5e6), (52, 5e6), (61, 15e6), (76, 60e6), (81, 80e6))
#: the players one dwarf sells to, and the pieces of gear one of them buys a day (estimates)
CUSTOMERS, PIECES_A_DAY = 300, 0.5
#: of what is asked for in the chat so much is shots
ASKS_SHOTS = 0.3


def grade_at(level: int) -> str | None:
    """The best grade a player of ``level`` wears."""
    return next((g for g in reversed(GRADES) if level >= WORN_FROM[g]), None)


class Datapack:
    """The items, the recipes and the merchants of the game, as the knowledge service gives them."""

    @cached_property
    def items(self) -> dict[int, dict]:
        out = {}
        for path in (DATA / "stats/items").glob("*.xml"):
            for item in ET.parse(path).getroot().iter("item"):
                sets = {s.get("name"): s.get("val") for s in item.iter("set")}
                n = int(item.get("id"))
                out[n] = _row(n, item.get("name"), item.get("type"), etc=sets.get("etcitem_type"),
                              price=float(sets.get("price", 0)), grade=sets.get("crystal_type"),
                              crystals=int(sets.get("crystal_count", 0)), bodypart=sets.get("bodypart"))
        return out

    @cached_property
    def recipe_rows(self) -> dict[int, dict]:
        out = {}
        for r in ET.parse(DATA / "Recipes.xml").getroot().iter("item"):
            made, uses = r.find("production"), {s.get("name"): int(s.get("value") or s.get("val") or 0)
                                                for s in r.iter("statUse")}
            out[int(r.get("id"))] = {
                "id": int(r.get("id")), "item_id": int(r.get("recipeId")), "name": r.get("name"),
                "level": int(r.get("craftLevel")), "dwarven": r.get("type") == "dwarven",
                "success_rate": int(r.get("successRate")), "product_id": int(made.get("id")),
                "product_count": int(made.get("count")), "mp": uses.get("MP", 0), "hp": 0,
                "ingredients": [{"item_id": int(i.get("id")), "count": int(i.get("count"))}
                                for i in r.findall("ingredient")]}
        return out

    @cached_property
    def _recipes_by(self) -> dict[tuple[str, int], list[dict]]:
        out: dict[tuple[str, int], list[dict]] = {}
        for r in self.recipe_rows.values():
            for key in ("id", "item_id", "product_id"):
                out.setdefault((key, r[key]), []).append(r)
        return out

    @cached_property
    def _merchants(self) -> dict[int, list[dict]]:
        """Merchant -> what it sells, the shots of a grade aside: a server with the default shops."""
        out: dict[int, list[dict]] = {}
        for path in (DATA / "buylists").glob("*.xml"):
            root = ET.parse(path).getroot()
            rows = [{"item_id": int(i.get("id")), "price": float(i.get("price")) if i.get("price") else None}
                    for i in root.iter("item") if int(i.get("id")) not in SHOT_IDS]
            for npc in root.iter("npc"):
                out.setdefault(int(npc.text), []).extend(rows)
        return out

    @cached_property
    def _given(self) -> set[int]:
        """What the monsters drop or are spoiled for."""
        return {int(i.get("id")) for path in (DATA / "stats/npcs").glob("*.xml")
                for npc in ET.parse(path).getroot().iter("npc") if npc.get("type") == "Monster"
                for lists in npc.iter("dropLists") for i in lists.iter("item")}

    @cached_property
    def _spawns(self) -> list[tuple[int, int, int]]:
        found = re.compile(r'<npc id="(\d+)" x="(-?\d+)" y="(-?\d+)"')
        return [(int(n), int(x), int(y)) for path in (DATA / "spawns").rglob("*.xml")
                for n, x, y in found.findall(path.read_text(encoding="utf-8")) if int(n) in self._merchants]

    # -- what an agent asks ------------------------------------------------------------------------------------------

    def item(self, item_id):
        return self.items.get(item_id)

    def item_name(self, item_id):
        return self.items[item_id]["name"]

    def item_price(self, item_id):
        return int(self.items[item_id]["price"]) if item_id in self.items else 0

    def npcs_in(self, area, _types=None):
        return [{"npc_id": n} for n in sorted({n for n, x, y in self._spawns if area.contains(x, y)})]

    def buylist_rows(self, item_ids=None, npc_ids=None):
        return [r for n in npc_ids or () for r in self._merchants.get(n, ())]

    def sellers_of(self, item_id, _area=None):
        return [n for n, rows in self._merchants.items() if any(r["item_id"] == item_id for r in rows)]

    def givers(self, item_ids, _level_min=0, _level_max=100):
        return [{"item_id": i} for i in item_ids if i in self._given]

    def recipes(self, ids=None, item_ids=None, products=None):
        return [r for key, wanted in (("id", ids), ("item_id", item_ids), ("product_id", products))
                for i in wanted or () for r in self._recipes_by.get((key, i), ())]


@lru_cache
def datapack() -> Datapack:
    return Datapack()


class Crowd:
    """The players of a server round one level, and what they buy."""

    def __init__(self, level: float, spread: float = 8.0, seed: int = 1):
        self.rng = random.Random(f"{level}/{seed}")
        self.players = [self._player(min(max(round(self.rng.gauss(level, spread)), 1), 80)) for _ in range(CUSTOMERS)]

    def _player(self, level: int) -> tuple[int, float]:
        below = [(at, adena) for at, adena in PURSE if at <= level] or [(1, 20e3)]
        above = next(((at, adena) for at, adena in PURSE if at > level), below[-1])
        (a, x), (b, y) = below[-1], above
        usual = x * (y / x) ** ((level - a) / max(b - a, 1))
        return level, usual * 3.0 ** self.rng.uniform(-1.0, 1.0)

    @cached_property
    def wanted(self) -> list[list[int]]:
        """Of each player the gear of its grade it can pay for."""
        out = []
        for level, purse in self.players:
            pieces = _gear(grade_at(level))
            out.append([i for i, price in pieces if purse / 10 <= price <= purse])
        return out

    @cached_property
    def buyers(self) -> Counter:
        """Item -> how many of it the crowd buys a day."""
        out: Counter = Counter()
        for pieces in self.wanted:
            for item_id in pieces:
                out[item_id] += PIECES_A_DAY / len(pieces)
        return out

    def in_sight(self, count: int) -> dict[int, dict]:
        """Players who pass by, as ``Session.player_info``: some still carry a weapon of the grade below."""
        out = {}
        for n in self.rng.sample(range(len(self.players)), count):
            level, purse = self.players[n]
            grade = grade_at(level if self.rng.random() < 0.7 else level - 12)
            weapons = [i for i, price in _gear(grade) if price <= purse and datapack().items[i]["type"] == "Weapon"]
            out[n] = {"name": f"P{n}", "weapon": self.rng.choice(weapons) if weapons else 0}
        return out

    def shots(self, item_id: int) -> float:
        """The share of the crowd that shoots them."""
        grade = next(g for g, ids in SHOTS.items() if item_id in ids)
        return sum(grade_at(level) == grade for level, _ in self.players) / len(self.players)

    def asks(self, times: int) -> list[tuple[int, str]]:
        """What is asked for in the chat (item, player)."""
        out = []
        while len(out) < times:
            n = self.rng.randrange(len(self.players))
            grade = grade_at(self.players[n][0])
            if grade is not None and self.rng.random() < ASKS_SHOTS:
                out.append((self.rng.choices(SHOTS[grade], (6, 2, 2))[0], f"P{n}"))
            elif self.wanted[n]:
                out.append((self.rng.choice(self.wanted[n]), f"P{n}"))
            elif grade is None:
                out.append((0, f"P{n}"))  # a beginner: nothing a crafter makes
        return [a for a in out if a[0]]

    def grades(self) -> dict[str, float]:
        """The share of the players of each grade, those without one left out."""
        seen = Counter(grade_at(level) for level, _ in self.players)
        seen.pop(None, None)
        return {g: n / sum(seen.values()) for g, n in seen.items()}


@lru_cache
def _gear(grade: str | None) -> list[tuple[int, float]]:
    return [(i, row["price"]) for i, row in datapack().items.items()
            if row["type"] in ("Weapon", "Armor") and row["crystal_type"] == grade and row["price"] > 0
            and _slot(row) is not None]


@lru_cache
def _mp(class_id: int) -> dict[int, float]:
    for path in (DATA / "stats/players").rglob("*.xml"):
        text = path.read_text(encoding="utf-8")
        if f"<classId>{class_id}</classId>" in text and "<mp>" in text:
            return {int(level.get("val")): float(level.findtext("mp")) for level in ET.fromstring(text).iter("level")
                    if level.findtext("mp")}
    raise LookupError(class_id)


@dataclass
class Result:
    """The book a dwarf filled."""

    dwarf: int
    server: int
    offered: int
    #: the book, and those of it that are no part of another thing
    learned: list[Recipe]
    things: list[Recipe]
    forgot: list[Recipe]
    #: what the book earns with this crowd, of what the best book would (0 to 1)
    income: float
    seconds: float
    grades: Counter = field(default_factory=Counter)

    def share(self, *grades: str) -> float:
        """The share of the things it makes that are of ``grades``."""
        return sum(self.grades[g] for g in grades) / max(len(self.things), 1)


class Bench(CrafterCase):
    """Dwarves in front of a heap of recipes."""

    def runTest(self):  # a case only for its fixtures
        pass

    def dwarf(self, level: int, expand: bool = False):
        create = sum(level >= at for at in CREATE_AT)
        class_id = 56 if level < 40 else 57 if level < 76 else 118
        desk = self.crafter({}, known=False, level=create, crystallize=sum(level >= at for at in CRYSTALLIZE_AT),
                            adena=int(1e5 * 1.08 ** level), world=datapack())
        s = desk.session
        s.char.level, s.char.class_id, s.char.max_mp = level, class_id, round(_mp(class_id)[level] * 1.2)
        s.position = GIRAN
        s.storage = {"dwarf_recipes": 50 + (6 * min(create, 8) if expand else 0)}
        s.recipe_books = {}
        return desk

    def heap(self, desk, things: int, seed: int) -> list[Recipe]:
        """The recipes it could get hold of: all of the parts, and so many of the rest."""
        able = [Recipe.of(r) for r in datapack().recipe_rows.values() if r["dwarven"]]
        able = [r for r in able if not desk.craft.book.refusal(r)]
        eaten = {i for r in datapack().recipe_rows.values() for i in (x["item_id"] for x in r["ingredients"])}
        parts = [r for r in able if r.product_id in eaten]
        rest = [r for r in able if r.product_id not in eaten]
        return parts + random.Random(f"heap/{seed}").sample(rest, min(things, len(rest)))

    def fill(self, dwarf: int, server: int, heard: int = 60, things: int = 90, seed: int = 1,
             met: int = 80) -> Result:
        """
        A dwarf of the level with an empty book, on a server of the level, that has seen ``met`` players and ``heard``
        lines of the chat.
        """
        return self.grow([(dwarf, server)], heard, things, seed, met)[0]

    def grow(self, stages: list[tuple[int, int]], heard: int = 60, things: int = 90, seed: int = 1,
             met: int = 80) -> list[Result]:
        """
        The same for a dwarf that grows, and the server with it: (its level, the server's) at each stage. It gets hold
        of another heap each time, and a full book has to forget something for a new recipe.
        """
        book: dict[int, Recipe] = {}
        out = []
        for n, (dwarf, server) in enumerate(stages):
            crowd, desk = Crowd(server, seed=seed), self.dwarf(dwarf)
            desk.session.recipe_books = {True: set(book)}
            desk.clientele.look(crowd.in_sight(met))
            self.listen(desk, crowd, heard)
            heap = [r for r in self.heap(desk, things, seed + n) if r.id not in book]
            since = time.time()
            choice = desk.craft.places.choose(heap)
            seconds = time.time() - since
            pool = [*book.values(), *heap]
            for r in choice.forget:
                del book[r.id]
            book.update({r.id: r for r in choice.learn})
            eaten = {i for r in book.values() for i, _ in r.ingredients}
            whole = [r for r in book.values() if r.product_id not in eaten]
            out.append(Result(dwarf, server, len(heap), list(book.values()), whole, choice.forget,
                              self.income(self.dwarf(dwarf), crowd, pool, list(book.values())), seconds,
                              Counter(self.grade(r.product_id) for r in whole)))
        return out

    def listen(self, desk, crowd: Crowd, heard: int) -> None:
        for item_id, who in crowd.asks(heard):
            desk.demand.note(item_id, "asked", who)

    def grade(self, item_id: int) -> str:
        shots = next((g for g, ids in SHOTS.items() if item_id in ids), None)
        return shots or datapack().items[item_id]["crystal_type"] or "none"

    def income(self, desk, crowd: Crowd, heap: list[Recipe], learned: list[Recipe]) -> float:
        """Of the best book out of ``heap``, both with what the crowd really buys."""
        self.hear_all(desk, crowd)
        craft = desk.craft
        best = craft.places.choose(heap).learn
        books = craft.places.value.of(heap)
        return books.total({r.id for r in learned}) / max(books.total({r.id for r in best}), 1.0)

    def hear_all(self, desk, crowd: Crowd) -> None:
        """The dwarf knows what the crowd really buys."""
        craft = desk.craft

        def chance(item_id: int, _base: float) -> float:
            if item_id in SHOT_IDS:
                return min(crowd.shots(item_id) * 3.0, 1.0)
            if craft.is_gear(item_id):
                return min(crowd.buyers[item_id] / 4.0, 1.0)  # a full shelf: two shelves of two a day
            return 0.1

        craft.demand.chance = chance

    def pair(self, levels: tuple[int, int], server: int, seed: int = 1, things: int = 90,
             rounds: int = 2) -> tuple[list[float], list[set[int]]]:
        """
        Two dwarves of one player fill their books in turn, each out of the heap for its level. What the first one alone
        and then the two earn a day by what the crowd buys, and the recipes of each.
        """
        crowd, folder = Crowd(server, seed=seed), tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        path = Path(folder) / "circle.json"
        desks, heaps, books = [], [], [set(), set()]
        for n, level in enumerate(levels):
            desk = self.dwarf(level)
            self.hear_all(desk, crowd)
            desk.session.conn = SimpleNamespace(character_name=f"Dwarf{n}")
            desk.craft.circle = CraftCircle(f"d{n}", file_record(path), desk.craft.circle.recipes)
            desks.append(desk)
            heaps.append(self.heap(desk, things, seed))

        def earns(n: int) -> float:
            every = {r.id: r for heap in heaps for r in heap}
            with mock.patch.object(CraftCircle, "role", return_value=ANY):  # what it earns, not what it is to choose
                return desks[n].craft.places.value.of([every[i] for i in books[n]]).total(books[n])

        alone = 0.0
        for turn in range(rounds):
            for n, desk in enumerate(desks):
                choice = desk.craft.places.choose([r for r in heaps[n] if r.id not in books[n]])
                books[n] = books[n] - {r.id for r in choice.forget} | {r.id for r in choice.learn}
                desk.session.recipe_books = {True: set(books[n])}
                desk.craft.tell()
                alone = alone or earns(0)
        return [alone, earns(0) + earns(1)], books


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dwarves", type=int, nargs="+", default=[20, 28, 36, 43, 49, 55, 62, 70])
    p.add_argument("--servers", type=int, nargs="+", default=[25, 40, 55, 70])
    p.add_argument("--heard", type=int, default=60)
    p.add_argument("--met", type=int, default=80)
    p.add_argument("--things", type=int, default=90)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--names", action="store_true")
    a = p.parse_args()
    logging.disable(logging.CRITICAL)
    print("dwarf server offered learned things |  none    D    C    B    A    S | income  s")
    for dwarf in a.dwarves:
        for server in a.servers:
            r = Bench().fill(dwarf, server, a.heard, a.things, a.seed, a.met)
            print(f"{dwarf:5} {server:6} {r.offered:7} {len(r.learned):7} {len(r.things):6} | "
                  + " ".join(f"{r.grades[g]:4}" for g in ("none", *GRADES)) + f" | {r.income:5.0%} {r.seconds:5.1f}",
                  flush=True)
            if a.names:
                print("     ", ", ".join(datapack().item_name(t.product_id) for t in r.things))


if __name__ == "__main__":
    main()

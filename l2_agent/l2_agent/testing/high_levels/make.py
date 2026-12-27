"""The characters of the plan on the server: level, class, skills, gear on, recipes learned, the rest in the warehouse."""

from __future__ import annotations

import logging
import time

from l2_client import packets

from ...craft import RecipeBook
from .. import crowd, server
from .kit import CRAFTER_SHOTS, Load
from .people import Veteran

log = logging.getLogger(__name__)


def create(p, model: str) -> str:
    """Makes one character, or what is left to do of it; what it did."""
    if not isinstance(p, Veteran):
        return crowd.create(p, model)
    row = crowd._row(p)
    login = dict(account=p.account, password=p.account + "pw", model=model)
    if crowd.finished(p, row):
        did = "there already"
    else:
        if not row:
            crowd.born(p, login, p.race, p.mage)
        with crowd.raised(p, login) as s:
            equip(p, s)
        crowd.settle(p)
        did = f"class {p.class_id} level {p.level}, grade {p.grade}"
    if p.grant is not None:
        stored = store(p, model)
        did += f", {len(stored)} materials in the warehouse" if stored else ""
    return did


def equip(p: Veteran, s) -> None:
    """In the game as a GM: its things, the gear put on, the recipes learned, then as many shots as it carries well."""
    things = p.things()
    if p.grant is not None:
        book = RecipeBook(s.knowledge, s)
        known = [i for i in p.grant.recipes if book.open() and book.knows(book.by_item(i))]
        for item_id in known:  # broken off in the middle: these are learned
            things[item_id] -= 1
    crowd.handed(s, {i: n for i, n in things.items() if n > 0})
    if p.grant is not None:
        for item_id in p.grant.recipes:
            recipe = book.by_item(item_id)
            if recipe is None or not book.learn(recipe):
                raise RuntimeError(f"recipe {item_id} not learned: {book.refusal(recipe) if recipe else 'unknown'}")
    wear(s, p.kit.worn())
    s.idle(1.0)
    bag = _bag(s)
    shot, most = p.kit.shots()
    if p.grant is not None:  # what does not fit goes to the warehouse, so the shots have room
        for item_id in Load(s.char.max_load).to_store(bag, p.grant.materials, {shot: CRAFTER_SHOTS}):
            del bag[item_id]
    count = Load(s.char.max_load).room(bag, shot, most)
    if count < 500:
        raise RuntimeError(f"room for {count} shots only: the load is {Load.weight(bag)} of {s.char.max_load}")
    # a crafter may have shots among its materials: these come beside them
    crowd.handed(s, {shot: p.things().get(shot, 0) + count})


def wear(s, wanted: list[int]) -> None:
    """Put on every piece of ``wanted`` (earring and ring twice)."""
    for _ in range(3):  # the server drops a click now and then
        for item_id in dict.fromkeys(wanted):
            on = sum(bool(i.get("equipped")) for i in s.items_of(item_id))
            for item in [i for i in s.items_of(item_id) if not i.get("equipped")][:wanted.count(item_id) - on]:
                s.send(packets.build_use_item(item["object_id"]))
                s.idle(0.8)
        off = [i for i in dict.fromkeys(wanted)
               if sum(bool(x.get("equipped")) for x in s.items_of(i)) < wanted.count(i)]
        if not off:
            return
    raise RuntimeError(f"not worn: {off}")


def _bag(s) -> dict[int, int]:
    out: dict[int, int] = {}
    for item in s.char.items:
        out[item["item_id"]] = out.get(item["item_id"], 0) + int(item.get("count") or 1)
    return out


def store(p: Veteran, model: str) -> list[int]:
    """As the player: a crafter carries its heaviest materials to the warehouse until the load is well under half."""
    from ..craft_test import _character  # noqa: PLC0415

    c = _character(p.account, model)
    try:
        s = c.session
        heavy = Load(s.char.max_load).to_store(_bag(s), p.grant.materials)
        if not heavy:
            return []
        for _ in range(3):  # the nearest may be a freightman: then the next one
            keeper = c.traveller.nearest_type("Warehouse", exclude=c.equipment.trader.no_warehouse)
            stored = c.equipment.trader.deposit(keeper, heavy) if keeper is not None else []
            if set(stored) >= heavy:
                return stored
            heavy -= set(stored)
        raise RuntimeError(f"not in the warehouse: {sorted(heavy)}")
    finally:
        c.log_out()
        time.sleep(4.0)


def check(people) -> list[str]:
    """What is not as planned, from the database (reads)."""
    veterans = [p for p in people if isinstance(p, Veteran)]
    wrong = crowd.check([p for p in people if not isinstance(p, Veteran)])
    if not veterans:
        return wrong
    names = ",".join(f"'{p.name}'" for p in veterans)
    rows = {}
    for line in server.sql(
            "SELECT c.char_name, c.account_name, c.level, c.classid, c.accesslevel, "
            "(SELECT count(*) FROM character_skills s WHERE s.charId=c.charId), "
            "(SELECT count(*) FROM items i WHERE i.owner_id=c.charId AND i.loc='PAPERDOLL'), "
            "(SELECT count(*) FROM character_recipebook r WHERE r.charId=c.charId), "
            "(SELECT COALESCE(sum(i.count),0) FROM items i WHERE i.owner_id=c.charId AND i.item_id=57) "
            f"FROM characters c WHERE c.char_name IN ({names})").splitlines():
        name, *values = line.split()
        rows[name] = values
    for p in veterans:
        account, *numbers = rows.get(p.name) or ["-", *"0" * 7]
        level, class_id, access, skills, worn, recipes, adena = map(int, numbers)
        faults = [text for bad, text in (
            (account.lower() != p.account.lower(), f"account {account}"), (level != p.level, f"level {level}"),
            (class_id != p.class_id, f"class {class_id}"), (access != 0, f"ACCESS {access}"),
            (skills < 10, f"{skills} skills"), (worn < len(p.kit.worn()), f"{worn} of {len(p.kit.worn())} pieces on"),
            (p.grant is not None and recipes < len(p.grant.recipes), f"{recipes} recipes"),
            (adena < p.adena // 2, f"{adena} adena")) if bad]
        if faults:
            wrong.append(f"{p.account} {p.name}: {', '.join(faults)}")
    return wrong

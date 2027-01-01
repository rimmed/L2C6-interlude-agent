"""
A crafter makes soulshots on the live server: learns the recipes in its bag, breaks its spare D gear into crystals and
crafts until the materials are gone.

    python -m l2_agent.testing.craft_test give ptlr007 [ptlr019 ...]   # as a GM for a moment: recipes and materials
    python -m l2_agent.testing.craft_test teach ptlr007                # as a GM only the recipe; learned as the player
    python -m l2_agent.testing.craft_test goods ptlr007 --shot necklace_of_devotion --runs 1   # as a GM what it lacks
    python -m l2_agent.testing.craft_test town ptlr007                 # out of the field: nobody crafts in combat
    python -m l2_agent.testing.craft_test run ptlr007 --runs 20        # as the player it is
    python -m l2_agent.testing.craft_test work ptlr007 --minutes 15    # its own decision: craft, then sell in a store
    python -m l2_agent.testing.craft_test buy ptlr019                  # another player buys the shots it wants there
    python -m l2_agent.testing.craft_test clean ptlr007                # throw away what is left of it

``give`` hands out the recipe, ore for ``--runs`` and a D-grade helmet to break; the character must be offline, of
level 20 and an Artisan. The access level goes back to 0 whatever happens.
``clean`` brings the ore, the helmet, the crystals and the shots back to what the bag held before the first ``give``;
the learned recipe stays.
``goods`` hands out what the character lacks, in the bag and in the warehouse as it remembers it, to make a thing
``--runs`` times by the recipes it knows; the character must be offline.
``teach`` hands out nothing but the recipe, and only to who has it neither in the book nor in the bag.
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from dataclasses import asdict
from pathlib import Path

from l2_client import packets

from ..craft import RecipeBook, Workshop
from ..equipment import SCROLL_OF_ESCAPE, shots_left
from ..session import Session, SessionConfig
from ..store import FileStore
from . import server
from .gm import MASTER, command

#: what shot -> (its recipe's item, its ore, the shot)
SHOTS = {"soulshot": (1804, 1785, 1463), "spiritshot": (3032, 3031, 2510), "blessed": (3953, 3031, 3948)}
#: what ``teach`` knows beside them: the recipe's item of a piece of jewelry or of a part of it
RECIPES = {"braided_hemp": 2135, "cokes": 2136, "steel": 2137, "silver_mold": 2141, "cord": 1817,
           "necklace_of_devotion": 2151, "enchanted_necklace": 2152, "tigers_eye_earring": 2153, "elven_earring": 2154,
           "elven_ring": 2155}
#: a cheap piece of D-grade armor to break: Bone Helmet, 56 crystals
SPARE = 45
CRYSTAL_D = 1458
#: what the bags held before the first ``give``: <account>.json
BEFORE = Path("checkpoints/agent/craft")
#: ore of one run, at most (the blessed spiritshot)
ORE = 8


def _session(account: str, model: str) -> Session:
    s = Session(SessionConfig(account=account, password=account + "pw", model=model))
    s.connect()
    s.idle(2.0)
    return s


def give(account: str, shot: str, runs: int, model: str) -> dict:
    """The recipe, the ore and a helmet to break; what the bag holds of them afterwards."""
    name = server.sql(f"SELECT char_name FROM characters WHERE account_name='{account}' ORDER BY createDate LIMIT 1").strip()
    recipe, ore, _ = SHOTS[shot]
    if not name or not server.set_access(name, MASTER):
        raise RuntimeError(f"{account}: no character, or it is online")
    try:
        s = _session(account, model)
        try:
            before = BEFORE / f"{account}.json"
            if not before.exists():
                before.parent.mkdir(parents=True, exist_ok=True)
                before.write_text(json.dumps({i: s.item_count(i) for i in _touched()}), encoding="utf-8")
            for item_id, count in ((recipe, 1), (ore, runs * ORE), (SPARE, 1)):
                if s.item_count(item_id) < count:
                    command(s, f"create_item {item_id} {count - s.item_count(item_id)}", 1.2)
            return {"name": name, **{str(i): s.item_count(i) for i in (recipe, ore, SPARE)}}
        finally:
            s.close()
            time.sleep(4.0)
    finally:
        # by name and without the online check of set_access: nobody may stay a GM
        server.sql(f"UPDATE characters SET accesslevel=0 WHERE char_name='{name}'")


def teach(account: str, shot: str, _runs: int, model: str) -> dict:
    """
    One recipe for a crafter: made by a GM when it has none, learned by the character itself without the rights.
    The access level is back at 0, and seen to be, before it plays on.
    """
    item_id = SHOTS[shot][0] if shot in SHOTS else RECIPES[shot]
    name = server.sql(f"SELECT char_name FROM characters WHERE account_name='{account}' ORDER BY createDate LIMIT 1").strip()
    if not name:
        raise RuntimeError(f"{account}: no character")
    out = {"account": account, "name": name, "given": False, **_learn(account, item_id, model)}
    if out["refusal"] or out["learned"] or out["in_bag"]:
        return out
    if not server.set_access(name, MASTER):
        raise RuntimeError(f"{account}: it is online")
    try:
        s = _session(account, model)
        try:
            command(s, f"create_item {item_id} 1", 1.2)
            out["given"] = s.item_count(item_id) > 0
        finally:
            s.close()
            time.sleep(4.0)
    finally:
        # by name and without the online check of set_access: nobody may stay a GM
        server.sql(f"UPDATE characters SET accesslevel=0 WHERE char_name='{name}'")
    if server.sql(f"SELECT accesslevel FROM characters WHERE char_name='{name}'").strip() != "0":
        raise RuntimeError(f"{account}: {name} still has the access of a GM")
    return {**out, **_learn(account, item_id, model)}


def goods(account: str, shot: str, runs: int, model: str) -> dict:
    """The materials it lacks for ``runs`` of a recipe it knows."""
    c = _character(account, model)
    try:
        planner = c.market.craft
        recipe = planner.book.by_item(RECIPES[shot]) if planner is not None else None
        if recipe is None or not planner.book.knows(recipe):
            raise RuntimeError(f"{account} does not know {shot}")
        lacks, name = dict(planner.bill(recipe, runs).lacks), c.session.conn.character_name
    finally:
        c.log_out()
        time.sleep(4.0)
    if not lacks:
        return {"account": account, "lacks": {}}
    if not server.set_access(name, MASTER):
        raise RuntimeError(f"{account}: it is online")
    try:
        s = _session(account, model)
        try:
            had = {i: s.item_count(i) for i in lacks}
            for item_id, count in lacks.items():
                command(s, f"create_item {item_id} {count}", 1.2)
            got = {i: s.item_count(i) - had[i] for i in lacks}
        finally:
            s.close()
            time.sleep(4.0)
    finally:
        # by name and without the online check of set_access: nobody may stay a GM
        server.sql(f"UPDATE characters SET accesslevel=0 WHERE char_name='{name}'")
    access = server.sql(f"SELECT accesslevel FROM characters WHERE char_name='{name}'").strip()
    return {"account": account, "name": name, "lacks": lacks, "given": got, "access": access}


def _learn(account: str, item_id: int, model: str) -> dict:
    """As the player: learn the recipe if the bag has it; what the server's own book says then."""
    s = _session(account, model)
    try:
        book = RecipeBook(s.knowledge, s)
        recipe = book.by_item(item_id)
        if recipe is None:
            raise RuntimeError("the knowledge service has no recipes")
        why = book.refusal(recipe)
        return {"level": s.char.level, "adena": s.adena, "craft": book.skill(recipe.dwarven), "refusal": why,
                "learned": not why and book.learn(recipe), "in_bag": s.item_count(item_id),
                "book": sorted(s.recipe_books.get(recipe.dwarven, ()))}
    finally:
        s.close()
        time.sleep(4.0)


def _touched() -> set[int]:
    return {SPARE, CRYSTAL_D, *(i for shot in SHOTS.values() for i in shot)}


def clean(account: str, _shot: str, _runs: int, model: str) -> dict:
    """Destroy what the test left over; what is still in the bag, and what was there before it."""
    path = BEFORE / f"{account}.json"
    before = {int(i): n for i, n in json.loads(path.read_text(encoding="utf-8")).items()}
    s = _session(account, model)
    try:
        for item_id, had in before.items():
            for item in s.items_of(item_id):
                extra = min(s.item_count(item_id) - had, item["count"])
                if extra > 0 and not item.get("equipped"):
                    left = s.item_count(item_id) - extra
                    s.transact(packets.build_destroy_item(item["object_id"], extra))
                    s.wait_until(lambda i=item_id, n=left: s.item_count(i) <= n, 5.0)
        now = {i: s.item_count(i) for i in before}
    finally:
        s.close()
    if all(now[i] <= n for i, n in before.items()):
        path.unlink()
    return {"account": account, "before": before, "now": now}


def town(account: str, _shot: str, _runs: int, model: str) -> dict:
    """
    To the nearest town, as a player: the respawn when it is dead, else a Scroll of Escape of its own, else on foot
    to the market.
    """
    s = _session(account, model)
    try:
        dead, jumps, was = s.world.dead, s.world.teleports, list(s.position)
        scroll = next(iter(s.items_of(SCROLL_OF_ESCAPE)), None)
        if dead:
            s.send(packets.build_request_restart_point(0))
        elif scroll is not None:
            s.send(packets.build_use_item(scroll["object_id"]))
        else:
            s.close()
            time.sleep(4.0)
            return _walk_to_market(account, model)
        moved = s.wait_until(lambda: s.world.teleports > jumps, 40.0)
        s.idle(2.0)
        return {"account": account, "was_dead": dead, "from": was, "moved": moved, "at": list(s.position)}
    finally:
        s.close()


def _character(account: str, model: str):
    from ..agent import GEODATA  # noqa: PLC0415
    from ..character import Character  # noqa: PLC0415
    from ..config import CharacterConfig  # noqa: PLC0415
    from ..geomap import GeoMap  # noqa: PLC0415
    from ..persona import Mood, Persona  # noqa: PLC0415

    persona = Persona.load(FileStore().record("persona", account), account)
    c = Character(SessionConfig(account=account, password=account + "pw", model=model), persona, Mood(persona),
                  GeoMap() if GEODATA.exists() else None, CharacterConfig(), agent=account)
    c.log_in()
    return c


def _walk_to_market(account: str, model: str) -> dict:
    c = _character(account, model)
    try:
        was = list(c.session.position)
        return {"account": account, "from": was, "moved": c.market.go_to(), "town": c.market.town,
                "at": list(c.session.position), "dead": c.session.world.dead}
    finally:
        c.log_out()


def work(account: str, _shot: str, minutes: int, model: str) -> dict:
    """What the character itself makes of its recipes: the options, one order, a store with the goods."""
    c = _character(account, model)
    try:
        m, s = c.market, c.session
        out = {"account": account, "adena": s.adena, "town": m.town,
               "options": [[list(o.step), round(o.score, 2)] for o in c._market_options()]}
        order = m.craft.order() if m.craft is not None else None
        if order is not None:
            out["order"] = {"item": order.recipe.product_id, "runs": order.runs, "cost": round(order.cost, 1),
                            "price": order.price, "buy": order.buy, "own": order.own}
            out["crafted"] = c._do_craft()
        out["goods"] = [g for g in m.goods() if m.craft is not None and g["item_id"] in m.craft.products()]
        items = [(g["item_id"], g["count"], g["ask"]) for g in out["goods"]]
        out["sat"] = bool(items) and m.market_sell(minutes, items=items)
        s.idle(1.0)  # the adena of the last deal comes a moment after it
        out.update(adena_after=s.adena, sold=[d for d in s.store_deals if d["side"] == "sold"])
        return out
    finally:
        c.log_out()


def buy(account: str, _shot: str, _minutes: int, model: str) -> dict:
    """A player that needs shots looks into the stores of the market and buys what it finds fair."""
    c = _character(account, model)
    try:
        m, s, shot = c.market, c.session, c.equipment._shot_item()
        there = m.on_market or m.go_to()
        wants = m.wants(shot or 0, 2 * shots_left(s, shot) + 1000)
        looked, bargains = m.browse("sell"), m.bargains()
        before = s.item_count(shot) if shot else 0
        return {"account": account, "there": there, "shot": shot, "wants": wants, "looked": looked, "bargains": bargains,
                "bought": m.buy_bargains(), "shots": [before, s.item_count(shot) if shot else 0]}
    finally:
        c.log_out()


def run(account: str, shot: str, runs: int, model: str) -> dict:
    """Learn, crystallize, craft; what each step came to."""
    recipe_item, _, product = SHOTS[shot]
    s = _session(account, model)
    try:
        book = RecipeBook(s.knowledge, s)
        shop, recipe = Workshop(book, s), book.by_item(recipe_item)
        if recipe is None:
            raise RuntimeError("the knowledge service has no recipes")
        out = {"account": account, "class": s.char.class_id, "level": s.char.level, "craft": book.skill(),
               "learned": book.learn(recipe), "had": s.item_count(product), "crystals": 0}
        for item in [i for i in s.char.items if i["item_id"] == SPARE]:
            out["crystals"] += shop.crystallize(item)
        out["possible"], started = shop.possible(recipe), time.time()
        out["made"] = asdict(shop.craft(recipe, min(runs, out["possible"]) or 1))
        out.update(seconds=round(time.time() - started), have=s.item_count(product), mp=round(s.char.cur_mp))
        return out
    finally:
        s.close()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m l2_agent.testing.craft_test", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=("give", "teach", "goods", "town", "run", "work", "buy", "clean"))
    p.add_argument("accounts", nargs="+")
    p.add_argument("--shot", choices=(*SHOTS, *RECIPES), default="soulshot",
                   help="the rest but the shots: for teach and goods")
    p.add_argument("--runs", type=int, default=20)
    p.add_argument("--minutes", type=int, default=15)
    p.add_argument("--model", default="checkpoints/agent/combat_policy.onnx")
    args = p.parse_args(argv)
    if args.cmd == "goods" and args.shot not in RECIPES:
        p.error("goods is for the gear and its parts; the shots have give")
    if args.shot in RECIPES and args.cmd in ("give", "run"):
        p.error(f"{args.cmd} knows only the shots")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    for account in args.accounts:
        step = {"give": give, "teach": teach, "goods": goods, "town": town, "run": run, "work": work, "buy": buy,
                "clean": clean}[args.cmd]
        number = args.minutes if args.cmd == "work" else args.runs
        print(json.dumps(step(account, args.shot, number, args.model), default=str), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

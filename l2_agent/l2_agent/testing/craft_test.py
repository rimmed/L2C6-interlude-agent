"""
A crafter makes soulshots on the live server: learns the recipes in its bag, breaks its spare D gear into crystals and
crafts until the materials are gone.

    python -m l2_agent.testing.craft_test give ptlr007 [ptlr019 ...]   # as a GM for a moment: recipes and materials
    python -m l2_agent.testing.craft_test run ptlr007 --runs 20        # as the player it is

``give`` hands out the recipe, ore for ``--runs`` and a D-grade helmet to break; the character must be offline, of
level 20 and an Artisan. The access level goes back to 0 whatever happens.
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from dataclasses import asdict

from ..craft import RecipeBook, Workshop
from ..session import Session, SessionConfig
from . import server
from .gm import MASTER, command

#: what shot -> (its recipe's item, its ore, the shot)
SHOTS = {"soulshot": (1804, 1785, 1463), "spiritshot": (3032, 3031, 2510), "blessed": (3953, 3031, 3948)}
#: a cheap piece of D-grade armor to break: Bone Helmet, 56 crystals
SPARE = 45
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
    p.add_argument("cmd", choices=("give", "run"))
    p.add_argument("accounts", nargs="+")
    p.add_argument("--shot", choices=tuple(SHOTS), default="soulshot")
    p.add_argument("--runs", type=int, default=20)
    p.add_argument("--model", default="checkpoints/agent/combat_policy.onnx")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    for account in args.accounts:
        print(json.dumps((give if args.cmd == "give" else run)(account, args.shot, args.runs, args.model)), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

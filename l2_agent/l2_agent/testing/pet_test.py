"""
The orders to a pet one after another, on a copy of the server: each is one JSON line with what came of it.

    python -m l2_agent.testing.pet_test aiagent02 --host 127.0.0.1 --collar 2375     # the wolf
    python -m l2_agent.testing.pet_test aiagent02 --host 127.0.0.1 --collar 4422     # a strider: it is ridden as well

The character has the collar, food for the pet and Healing Potions in its bag, and stands out of any fight.
"""

from __future__ import annotations

import argparse
import json
import logging
import time

from ..pets.control import PetControl
from ..session import Session, SessionConfig

POTION = 1060
PIECES = 5


def _session(account: str, model: str, host: str) -> Session:
    s = Session(SessionConfig(server_ip=host, account=account, password=account + "pw", model=model))
    s.connect()
    s.idle(2.0)
    return s


def steps(s: Session, collar: int) -> bool:
    """All orders; ``True``: each had its effect."""
    pets, well = PetControl.of(s), True

    def step(what: str, done: bool) -> bool:
        nonlocal well
        well &= bool(done)
        pet = pets.pet or {}
        print(json.dumps({"step": what, "ok": bool(done), "fed": pets.fed and round(pets.fed, 1), "riding": pets.riding,
                          "pet": {k: pet.get(k) for k in ("npc_id", "level", "name", "cur_hp", "max_hp", "load", "max_load", "mountable")},
                          "bag": [[i["item_id"], i["count"]] for i in pets.bag.items],
                          "said": [m for t, m in s.system_messages if t >= time.time() - 5.0]}), flush=True)
        return bool(done)

    item, kind = next(((i, k) for i, k in pets.own() if k.item == collar), (None, None))
    if item is None:
        return step("collar", False)
    if not step("call", pets.call(item["object_id"])):
        return False
    food = next((f for f in kind.foods if s.item_count(f)), kind.foods[0])
    step("give food", pets.give(food, PIECES))
    step("eat", pets.use(food))
    step("give potion", pets.give(POTION, 2))
    step("drink", pets.use(POTION))
    step("take potion", pets.take(POTION, 1))
    if not pets.pet.get("name"):
        step("name", pets.name(f"T{int(time.time()) % 1000000}"))
    print(json.dumps({"stay": pets.follow(False), "come": pets.follow(True)}), flush=True)  # sent only: nothing tells of it
    s.idle(3.0)
    if kind.rides:
        step("mount", pets.mount())
        s.idle(3.0)
        step("dismount", pets.dismount())
        step("call again", pets.call(item["object_id"]))
    step("send back", pets.send_back())
    return well


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("account")
    p.add_argument("--host", required=True, help="the copy of the server (the login port: L2_LOGIN_PORT)")
    p.add_argument("--collar", type=int, default=2375)
    p.add_argument("--model", default="checkpoints/agent/combat_policy.onnx")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    s = _session(args.account, args.model, args.host)
    try:
        well = steps(s, args.collar)
    finally:
        s.close()
    raise SystemExit(0 if well else 1)


if __name__ == "__main__":
    main()

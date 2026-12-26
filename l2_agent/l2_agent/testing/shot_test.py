"""
How a character fights without shots, on the live server: one hunts alone in turns with its shots, without them, and
without them on softer monsters (what :data:`l2_agent.character.UNSHOT_BELOW` stands for).

    python -m l2_agent.testing.shot_test ptlr007 --minutes 10 --rounds 2

Each turn is one JSON line: the minutes since the first kill, kills, deaths, experience. The shots stay in the
bag: only their automatic loading is off. Nothing is given to the character.
"""

from __future__ import annotations

import argparse
import json
import logging
import time

from l2_client import packets

from ..character import SHOTS, UNSHOT_BELOW
from ..equipment import SOULSHOT_BEGINNER, SPIRITSHOT_BEGINNER, shots_left
from ..huntcheck import TRIES
from .craft_test import _character

#: minutes for the way to the ground, at most
WAY_MIN = 15.0
#: the turns: name -> (with shots, how many levels lower)
TURNS = {"shots": (True, 0.0), "none": (False, 0.0), "softer": (False, UNSHOT_BELOW)}


def _load(c, on: bool) -> None:
    """Let the server load the shots by itself, or stop it."""
    shot = c.equipment._shot_item()
    for item in {SOULSHOT_BEGINNER, SPIRITSHOT_BEGINNER, shot} - {None}:
        if c.session.item_count(item):
            c.session.send(packets.build_auto_soulshot(item, on))
    c.equipment.auto_shots = (lambda: _load(c, True)) if on else (lambda: None)


def turn(c, name: str, minutes: float) -> dict:
    """Hunt for ``minutes``; the way to the ground does not count where there was a kill."""
    s, (with_shots, below) = c.session, TURNS[name]
    if s.world.dead:
        c.fighter.revive()
    # a mystic's own shots may weigh over half of what it carries: after TRIES it leaves as it is, as in the game
    if c.in_town and not any(c.hunt_check.prepare(time.time()) for _ in range(TRIES + 1)):
        return {"turn": name, "error": "not ready for the hunt"}
    _load(c, with_shots)
    exp, level, deaths = getattr(s.char, "exp", 0), s.char.level, c.fighter.deaths
    shot = c.equipment._shot_item()
    shots, kills, started, grounds = shots_left(s, shot), s.world.events.kills, time.time(), []
    first, got = None, None
    if name == "softer" or c.hunter.ground is not None and c.hunter.ground["level"] < level - 1.0 - UNSHOT_BELOW:
        c.hunter.ground = None  # the other turns share one, to be comparable

    def over() -> bool:
        nonlocal first
        if first is None and s.world.events.kills > kills:
            first = time.time()
        return first is not None and time.time() - first >= minutes * 60.0

    while not over() and time.time() - started < (minutes + WAY_MIN) * 60.0:
        got = c.hunter.hunt_ground(wanted=level - 1.0 - below, keep=got is not None or name == "none", until=over,
                                   timeout=minutes * 60.0)
        if c.hunter.ground is not None:
            grounds.append([c.hunter.ground["name"], int(c.hunter.ground["level"])])
        if s.world.dead:
            c.fighter.revive()
        s.idle(2.0)
    fought = (time.time() - first) / 60.0 if first else 0.0
    return {"turn": name, "level": level, "minutes": round(fought, 1), "kills": s.world.events.kills - kills,
            "deaths": c.fighter.deaths - deaths, "exp": getattr(s.char, "exp", 0) - exp,
            "shots_spent": shots - shots_left(s, shot), "grounds": grounds}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("account")
    p.add_argument("--minutes", type=float, default=10.0)
    p.add_argument("--rounds", type=int, default=2)
    p.add_argument("--model", default="checkpoints/agent/combat_policy.onnx")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    c = _character(args.account, args.model)
    try:
        print(json.dumps({"account": args.account, "class_id": c.session.char.class_id, "level": c.session.char.level,
                          "shots": shots_left(c.session, c.equipment._shot_item()),
                          "norm": c.hunt_check.norms()[SHOTS].full}), flush=True)
        for _ in range(args.rounds):
            for name in TURNS:
                print(json.dumps({"account": args.account, **turn(c, name, args.minutes)}), flush=True)
    finally:
        _load(c, True)
        c.log_out()


if __name__ == "__main__":
    main()

"""
Run an agent: ``python -m l2_agent --account aiagent01 --password ... --name Aria``.

A new account gets a new character (``--class-id``, a Human Fighter by default) named ``--name``; an existing one plays
its character. ``--character account,password,name,class_id`` (repeatable) gives the agent further characters; it plays
one at a time and changes between them.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys

# pyarrow's default pool (mimalloc) keeps ~120 MB of an agent after the tables are read; it reads this at import
os.environ.setdefault("ARROW_DEFAULT_MEMORY_POOL", "system")

from .agent import Agent  # noqa: E402
from .config import STATE_DIR, CharacterConfig  # noqa: E402
from .explore import explore  # noqa: E402
from .regions import RACES  # noqa: E402
from .session import SessionConfig  # noqa: E402

JOURNAL_DIR = STATE_DIR / "journal"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--server-ip", default="192.168.1.200")
    p.add_argument("--account", required=True)
    p.add_argument("--password", required=True)
    p.add_argument("--name", help="Name of the character created when the account has none")
    p.add_argument("--class-id", type=int, default=0, help="Starting class of a new character (0 = Human Fighter)")
    p.add_argument("--female", action="store_true")
    p.add_argument("--character", action="append", default=[], metavar="ACCOUNT,PASSWORD,NAME,CLASS_ID",
                   help="One more character of the agent")
    p.add_argument("--agent", help="Name of the agent, whose persona it is (default: the first account)")
    p.add_argument("--model", default="checkpoints/agent/combat_policy.onnx")
    p.add_argument("--server-speed", type=float, default=1.0, help="The server's TimeScale")
    p.add_argument("--minutes", type=float, default=0.0, help="Stop after this long (0 = no limit)")
    p.add_argument("--explore", action="store_true",
                   help="Visit every NPC of Talking Island and write what was found (checkpoints/agent/explore_*)")
    p.add_argument("--gm-speed", type=int, default=0,
                   help="Ask for //gmspeed N after login (tests: the character must have GM access)")
    p.add_argument("--mind", action="store_true",
                   help="Take directives from a mind (python -m l2_agent.mind); without one the character holds its spot")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname).1s %(name)s: %(message)s", datefmt="%H:%M:%S")
    for name in filter(None, os.environ.get("L2_DEBUG", "").split(",")):  # e.g. L2_DEBUG=l2_agent.combat
        logging.getLogger(name).setLevel(logging.DEBUG)

    def login(account: str, password: str, name: str | None, class_id: int) -> SessionConfig:
        create = dict(name=name, race=RACES[class_id], female=args.female, class_id=class_id, hair_style=1,
                      hair_color=1, face=0) if name else None
        return SessionConfig(server_ip=args.server_ip, account=account, password=password, create=create,
                             model=args.model, server_speed=args.server_speed, journal_dir=JOURNAL_DIR)

    logins = [login(args.account, args.password, args.name, args.class_id)]
    for text in args.character:
        account, password, name, class_id = text.split(",")
        logins.append(login(account, password, name, int(class_id)))
    agent = Agent(args.agent or args.account, logins, CharacterConfig(gm_speed=args.gm_speed, mind=args.mind))
    try:
        if args.explore:
            character = agent.characters[0]
            character.log_in()
            try:
                explore(character.session, character.traveller, character.trader, character.cfg.area, STATE_DIR)
            finally:
                character.log_out()
        else:
            agent.run(args.minutes)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())

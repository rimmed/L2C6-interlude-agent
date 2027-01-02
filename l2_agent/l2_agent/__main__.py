"""
Run an agent: ``python -m l2_agent --agent aden401``. At its first login it thinks up a login and a password and makes the
character that suits its persona (``l2_agent.newcomer``); later it plays that one.

Or with an account given from outside: ``python -m l2_agent --account aiagent01 --password ... --name Aria``. A new account gets a new character (``--class-id``, a Human Fighter by default) named ``--name``; an existing one plays
its character. ``--character account,password,name,class_id`` (repeatable) gives the agent further characters; it plays
one at a time and changes between them. ``--buffer account,password`` (repeatable) puts more characters online beside
the first one, in windows of the same process (``l2_agent.pilot``): its buffers.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys

from .agent import Agent
from .config import STATE_DIR, CharacterConfig
from .regions import RACES
from .session import SessionConfig
from .store import open_store

JOURNAL_DIR = STATE_DIR / "journal"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--server-ip", default="192.168.1.200")
    p.add_argument("--login-port", type=int, default=0,
                   help="Default: the agents' port (2107), or 2106 on a server without one")
    p.add_argument("--account", help="An account given from outside; without it the agent makes its own")
    p.add_argument("--password")
    p.add_argument("--name", help="Name of the character created when the account has none")
    p.add_argument("--class-id", type=int, default=0, help="Starting class of a new character (0 = Human Fighter)")
    p.add_argument("--female", action="store_true")
    p.add_argument("--character", action="append", default=[], metavar="ACCOUNT,PASSWORD,NAME,CLASS_ID",
                   help="One more character of the agent")
    p.add_argument("--buffer", action="append", default=[], metavar="ACCOUNT,PASSWORD",
                   help="A character online beside the main one in this process (a buffer)")
    p.add_argument("--agent", help="Name of the agent, whose persona it is and under which its files are kept (default: the account)")
    p.add_argument("--model", default="checkpoints/agent/combat_policy.onnx")
    p.add_argument("--server-speed", type=float, default=1.0, help="The server's TimeScale")
    p.add_argument("--minutes", type=float, default=0.0, help="Stop after this long (0 = no limit)")
    p.add_argument("--explore", action="store_true",
                   help="Visit every NPC of Talking Island and write what was found (checkpoints/agent/explore_*)")
    p.add_argument("--gm-speed", type=int, default=0,
                   help="Ask for //gmspeed N after login (tests: the character must have GM access)")
    p.add_argument("--mind", action="store_true",
                   help="Take directives from a mind (python -m l2_agent.mind); without one the character holds its spot")
    p.add_argument("--second-class", type=int, default=0, metavar="CLASS_ID",
                   help="Go for this second class: its three quests from level 39 on, the change at 40; "
                        "no trade with players and no Seven Signs meanwhile")
    p.add_argument("--quest-llm", action="store_true",
                   help="Ask the language model (l2_agent.llm) when a quest of the second class does not get on")
    p.add_argument("--aims", action="store_true", help="what the player wants of the game steers it (l2_agent.aims)")
    p.add_argument("--craft-service", action="store_true",
                   help="a crafter sits in a craft store and works for others out of their goods (l2_agent.craft.service)")
    p.add_argument("--clans", action="store_true", help="the character takes part in clans (l2_agent.clan)")
    p.add_argument("--raids", action="store_true", help="it gathers parties for raid bosses and goes along (l2_agent.raid)")
    p.add_argument("--rifts", action="store_true", help="it gathers parties for the Dimensional Rift and goes along (l2_agent.rift)")
    p.add_argument("--pets", action="store_true", help="it takes its pet along, feeds and heals it (l2_agent.pets)")
    p.add_argument("--soul", action="store_true", help="it grows soul crystals and puts abilities into its weapons (l2_agent.soulcrystal)")
    p.add_argument("--enchant", action="store_true", help="it reads enchant scrolls and goes for them (l2_agent.enchant)")
    p.add_argument("--roads", action=argparse.BooleanOptionalAction, default=None,
                   help="it walks along the roads and to its own taste (l2_agent.waytaste); on unless --no-roads")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)
    if args.account and not args.password:
        p.error("--account needs its --password")
    if not args.account and (not args.agent or args.password or args.name):
        p.error("without an --account the agent makes its own and its character: give its --agent and no --password, --name")
    main_account = args.account or args.agent
    from . import logctx  # noqa: PLC0415

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, datefmt="%H:%M:%S",
                        format=logctx.FORMAT if args.buffer else "%(asctime)s %(levelname).1s %(name)s: %(message)s")
    logctx.install()
    if args.buffer:
        logctx.set_default(main_account)
    for name in filter(None, os.environ.get("L2_DEBUG", "").split(",")):  # e.g. L2_DEBUG=l2_agent.combat
        logging.getLogger(name).setLevel(logging.DEBUG)
    from .memtrace import start_from_env  # noqa: PLC0415

    start_from_env()  # L2_TRACEMALLOC: where the memory grows (a measuring run)

    def login(account: str, password: str, name: str | None, class_id: int) -> SessionConfig:
        create = dict(name=name, race=RACES[class_id], female=args.female, class_id=class_id, hair_style=1,
                      hair_color=1, face=0) if name else None
        return SessionConfig(server_ip=args.server_ip, account=account, password=password, create=create,
                             model=args.model, server_speed=args.server_speed, journal_dir=JOURNAL_DIR,
                             **({"login_port": args.login_port} if args.login_port else {}))

    if args.account:
        open_store(agent=args.agent or main_account)  # before the windows, which do not know whose they are
        logins = [login(args.account, args.password, args.name, args.class_id)]
    else:
        from .newcomer import Newcomer  # noqa: PLC0415
        from .persona import Persona  # noqa: PLC0415

        store = open_store(agent=args.agent)
        persona = Persona.load(store.record("persona", args.agent), args.agent)  # the player is there first
        logins = [Newcomer(args.agent, persona, store).join(login(args.agent, "", None, 0))]
    for text in args.character:
        account, password, name, class_id = text.split(",")
        logins.append(login(account, password, name, int(class_id)))
    pilot = None
    if args.buffer:
        from .agent import GEODATA  # noqa: PLC0415
        from .buffer import BufferPlay  # noqa: PLC0415
        from .geomap import GeoMap  # noqa: PLC0415
        from .pilot import Pilot  # noqa: PLC0415
        from .window import Window  # noqa: PLC0415

        if args.character:
            p.error("--buffer and --character do not go together: the buffers stand beside one main character")
        pilot = Pilot([Window(login(*text.split(",")[:2], None, 0), pilot=main_account) for text in args.buffer],
                      role=BufferPlay, geo=GeoMap() if GEODATA.exists() else None)
    agent = Agent(args.agent or main_account, logins, CharacterConfig(
        gm_speed=args.gm_speed, mind=args.mind, second_class=args.second_class, quest_llm=args.quest_llm,
        # who goes for its class keeps no store and plays no Seven Signs meanwhile
        market=not args.second_class, signs=not args.second_class, **({"clans": True} if args.clans else {}),
        **({} if args.roads is None else {"roads": args.roads}),
        **({"aims": True} if args.aims else {}), **({"enchant": True} if args.enchant else {}),
        **({"raids": True} if args.raids else {}), **({"rifts": True} if args.rifts else {}), **({"pets": True} if args.pets else {}),
        **({"soul": True} if args.soul else {}),
        **({"craft_service": True} if args.craft_service else {})),
                  pilot=pilot)
    try:
        if args.explore:
            from .explore import explore  # noqa: PLC0415 (pandas: only for an exploration)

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

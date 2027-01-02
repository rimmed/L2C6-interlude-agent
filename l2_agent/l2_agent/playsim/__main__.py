"""``python -m l2_agent.playsim``: a few hundred players through some days, without aims and with them."""

from __future__ import annotations

import argparse

from ..persona import MOTIVES, TRAITS
from .needs import MARKETS, NeedWorld
from .pets import PetWorld
from .player import KINDS
from .report import SimReport, compare
from .simulation import Simulation


def trait(text: str) -> tuple[str, float]:
    name, _, value = text.partition("=")
    if name not in (*TRAITS, *MOTIVES):
        raise argparse.ArgumentTypeError(f"no trait or motive {name!r}: {', '.join((*TRAITS, *MOTIVES))}")
    try:
        return name, min(max(float(value), 0.0), 1.0)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r}: a value 0-1 is needed, as economy=0.9") from None


def main() -> None:
    args = argparse.ArgumentParser(prog="python -m l2_agent.playsim", description=__doc__)
    args.add_argument("--players", type=int, default=300)
    args.add_argument("--days", type=int, default=14)
    args.add_argument("--seed", type=int, default=1)
    args.add_argument("--session", type=float, default=0.0, help="hours of one run with all in the game, instead of days")
    args.add_argument("--persona", type=trait, nargs="*", default=[], metavar="NAME=VALUE",
                      help="all players have this trait or motive, the others are drawn")
    args.add_argument("--kind", choices=list(KINDS), default="", help="all players have this kind of character")
    args.add_argument("--level", type=int, nargs=2, default=(15, 36), metavar=("FROM", "TO"))
    args.add_argument("--no-npc-shots", action="store_true", help="the merchants sell no graded shots")
    args.add_argument("--needs", type=int, default=0, metavar="SESSIONS",
                      help="instead: who raises another character within so many sessions, in several markets")
    args.add_argument("--pets", action="store_true", help="instead: who gets which pet while it grows from level 15 to 45")
    a = args.parse_args()
    if a.pets:
        print(PetWorld(a.players, a.seed, dict(a.persona)).text())
        return
    if a.needs:
        for name, market in MARKETS.items():
            world = NeedWorld(a.players, a.needs, market, a.seed, dict(a.persona), sum(a.level) // 2, grows=name == "grows")
            print(f"=== market: {name} ===\n{world.run().text()}")
        return
    reports = []
    for aims in (False, True):
        sim = Simulation(a.players, a.days, a.seed, aims, not a.no_npc_shots, dict(a.persona), a.kind, tuple(a.level),
                         session=a.session).run()
        reports.append(SimReport(sim))
        print(f"\n=== {'with aims' if aims else 'without aims'} ===\n{reports[-1].text()}")
    print(f"\n=== compared ===\n{compare(*reports)}")


if __name__ == "__main__":
    main()

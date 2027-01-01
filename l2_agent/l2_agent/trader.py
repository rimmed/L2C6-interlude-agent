r"""
A trader: a character that hardly levels and lives on the market (stage 5 of the plan "Торгівля агентів"). A cycle:
log in (what the offline store did is counted), look at the stores around (their prices go into its own price book),
buy what a sell store offers under what it will pay, then sit in its own store for a while - a sell store with its
goods, or a buy store for the common materials - and leave it as an offline store for some hours.

    python -m l2_agent.trader --account ptytr01 --password ptytr01pw --name Hlibar --class-id 53 \
        [--cycles 3] [--online-min 10 30] [--away-min 60 180]

The persona makes the trader: ``economy`` about 0.9; an honest one asks less over the value, a sly one more and
haggles harder; an impatient one sits a short while and takes what comes.
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import sys
import time

from .agent import GEODATA
from .character import Character
from .config import CharacterConfig
from .geomap import GeoMap
from .persona import Mood, Persona
from .regions import RACES
from .session import SessionConfig
from .store import open_store

log = logging.getLogger(__name__)

#: goods worth this much (at its asks) make a sell store; less, and it buys
SELL_FROM = 2000
#: the share of its adena a buy store may spend
BUY_SHARE = 0.6


class TraderLoop:
    """The cycles of one trader."""

    def __init__(self, character: Character, rng: random.Random | None = None,
                 online_min: tuple[float, float] = (10.0, 30.0), away_min: tuple[float, float] = (60.0, 180.0)):
        self.c = character
        self.rng = rng or random.Random()
        self.online_min = online_min
        self.away_min = away_min
        #: item id -> how far over its bid a buy store goes after cycles in which nobody sold it the item
        self.bid_up: dict[int, float] = {}

    def role(self) -> str:
        goods = self.c.market.goods()
        return "sell" if sum(g["ask"] * g["count"] for g in goods) >= SELL_FROM else "buy"

    def _bargains(self) -> int:
        """Buy from the sell stores around what they offer under the most it pays; how many pieces."""
        m = self.c.market
        wants = m.wants(economy=self.c.persona.economy)
        if not wants:
            return 0
        bought = 0
        for shop in m.browser.shops_near("sell"):
            got = m.browser.buy(shop["object_id"], {w["item_id"]: w["count"] for w in wants},
                                {w["item_id"]: w["most"] for w in wants})
            bought += sum(got.values())
        return bought

    def _buy_order(self) -> list[tuple[int, int, int]]:
        """(item id, count, price) of a buy store: the wants at its bids, as far as its adena reach."""
        m, s = self.c.market, self.c.session
        wants = m.wants(economy=self.c.persona.economy)
        self.rng.shuffle(wants)
        budget, order = int(s.adena * BUY_SHARE), []
        for w in wants[:m.shop.slots(False)]:
            each = budget // max(len(wants[:m.shop.slots(False)]), 1)
            price = min(int(w["bid"] * self.bid_up.get(w["item_id"], 1.0)), w["most"])
            count = min(w["count"], each // max(price, 1))
            if count > 0:
                order.append((w["item_id"], count, price))
        return order

    def cycle(self) -> dict:
        c = self.c
        c.log_in()
        m = c.market
        back = m.offline.returned
        m.browse()
        bought = self._bargains()
        kind = self.role()
        sit = self.rng.uniform(*self.online_min) * (0.5 + c.persona.stability)
        if kind == "sell":
            items = [(g["item_id"], g["count"], g["ask"]) for g in sorted(m.goods(), key=lambda g: -g["ask"] * g["count"])]
            sat = m.market_sell(sit, items=items)
        else:
            items = self._buy_order()
            sat = m.market_buy(items, sit)
            got = {d["item_id"] for d in m.shop.sales(m.shop.opened_at)} if sat else set()
            step = 1.03 + 0.07 * (1.0 - c.persona.stability)  # nobody sold: it offers more next time
            for item_id, _, _ in items:
                if item_id not in got:
                    self.bid_up[item_id] = self.bid_up.get(item_id, 1.0) * step
        if kind == "sell":  # what is left, at the prices of now (the unsold ones fell)
            items = [(g["item_id"], g["count"], g["ask"]) for g in sorted(m.goods(), key=lambda g: -g["ask"] * g["count"])]
        else:
            items = self._buy_order()
        offline = bool(items) and c.leave_offline(kind, items)
        summary = {"agent": c.agent, "store": kind, "back": back, "bought_cheap": bought, "sat": sat,
                   "offline": offline, "items": items, "adena": c.session.adena if c.session else None}
        log.info("Trader cycle: %s", json.dumps(summary, ensure_ascii=False, default=str))
        m.log.write("trader_cycle", **summary)
        c.log_out()
        return summary

    def run(self, cycles: int) -> None:
        for n in range(cycles):
            self.cycle()
            if n + 1 < cycles:
                away = self.rng.uniform(*self.away_min) * 60.0
                log.info("Away for %.0f min", away / 60.0)
                time.sleep(away)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m l2_agent.trader", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--account", required=True)
    p.add_argument("--password", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--class-id", type=int, default=53)
    p.add_argument("--server-ip", default="192.168.1.200")
    p.add_argument("--cycles", type=int, default=3)
    p.add_argument("--online-min", type=float, nargs=2, default=(10.0, 30.0))
    p.add_argument("--away-min", type=float, nargs=2, default=(60.0, 180.0))
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname).1s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    persona = Persona.load(open_store(agent=args.name).record("persona", args.name), args.name)
    create = dict(name=args.name, race=RACES.get(args.class_id, 0), female=False, class_id=args.class_id,
                  hair_style=1, hair_color=1, face=0)
    login = SessionConfig(server_ip=args.server_ip, account=args.account, password=args.password, create=create,
                          model="checkpoints/agent/combat_policy.onnx")
    character = Character(login, persona, Mood(persona), GeoMap() if GEODATA.exists() else None, CharacterConfig(),
                          agent=args.name)
    try:
        TraderLoop(character, random.Random(), tuple(args.online_min), tuple(args.away_min)).run(args.cycles)
    except KeyboardInterrupt:
        character.log_out()
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""
A live check of the actions two characters can do: party, trade, multisell, warehouse, taking off / dropping /
destroying an item, giving up a quest, a gesture::

    python -m l2_agent.testing.packet_test

The first test character gets its things as a master GM, then both go on as ordinary players next to a weapon
merchant. Each line of the output is one action and whether the server did it.
"""

from __future__ import annotations

import threading
import time

from l2_client import packets

from ..combat import Fighter
from ..dialog import Talker
from ..geomap import GeoMap
from ..inventory import Belongings
from ..navigation import Navigator
from ..session import Session, SessionConfig
from ..social import BOW, Social
from ..trade import ADENA, Trader
from ..travel import Traveller
from . import server
from .gm import GENERAL, MASTER, command

MODEL = "checkpoints/agent/combat_policy.onnx"
FIRST, SECOND = ("aiagent02", "GeoTestA"), ("aiagent03", "GeoTestB")
CLUB, CHISEL, HERB = 4, 152, 1060
LECTOR, WAREHOUSE = 30001, 30055  # Talking Island: weapon merchant, warehouse keeper Rolfe
START = (-84150, 244550, -3728)


def login(account: str) -> Session:
    s = Session(SessionConfig(account=account, password=account + "pw", model=MODEL))
    s.connect()
    s.idle(1.0)
    return s


def main() -> None:
    results: list[tuple[str, object]] = []

    def check(name: str, value) -> None:
        results.append((name, value))
        print(f"{'ok  ' if value else 'FAIL'} {name}: {value}", flush=True)

    jitter = int(time.time()) % 30  # an unchanged row would count as an online character
    assert server.set_position(FIRST[1], START[0] - jitter, *START[1:], access_level=MASTER)
    assert server.set_position(SECOND[1], START[0] + 10 + jitter, START[1], START[2], access_level=0)
    s = login(FIRST[0])
    for item, count in ((CLUB, 1), (ADENA, 20000), (HERB, 20)):
        command(s, f"create_item {item} {count}", 1.5)
    s.close()
    time.sleep(4.0)
    server.set_access(FIRST[1], 0)
    a, b = login(FIRST[0]), login(SECOND[0])
    stop = threading.Event()
    other = Social(b)

    def second() -> None:  # the other player: accepts what it is asked
        while not stop.is_set():
            b.pump(0.1)
            if other.invited_by:
                b.idle(1.0)
                check("party: accept", other.answer_invite(True))
            if other.trade_asked_by:
                b.idle(1.0)
                check("trade: accept", other.answer_trade(True))
            if b.trade is not None and b.trade.other_ok and not b.trade.own_ok:
                check("trade: sees the items", [(i["item_id"], i["count"]) for i in b.trade.other])
                check("trade: confirm", other.finish_trade(True))

    thread = threading.Thread(target=second)
    thread.start()
    try:
        social, talker, nav = Social(a), Talker(a), Navigator(a, geomap=GeoMap())
        trader, things = Trader(a, Traveller(a, nav, talker, Fighter(a, nav)), talker), Belongings(a)
        check("storage limits", a.storage)
        social.gesture(BOW)
        check("party: invite", social.invite(SECOND[1]))
        a.idle(5.0)
        check("party: member", next(iter(a.party.members.values()), None) if a.party else None)
        check("party: leave", social.leave_party())
        herb, herbs = a.items_of(HERB)[0], b.item_count(HERB)
        check("trade: open", social.open_trade(b.char.object_id))
        check("trade: add", social.put_in_trade(herb["object_id"], 5))
        a.idle(1.0)
        check("trade: done", social.finish_trade(True, 20.0))
        a.idle(2.0)
        check("trade: arrived", b.item_count(HERB) >= herbs + 5)
        before = a.item_count(HERB)
        check("drop", things.drop(herb["object_id"], 2))
        check("destroy", things.destroy(herb["object_id"], 3))
        check("counts", before - a.item_count(HERB) == 5)
        club = a.items_of(CLUB)[0]
        a.send(packets.build_use_item(club["object_id"]))
        check("wear", a.wait_until(lambda: a.items_of(CLUB)[0].get("equipped"), 4.0))
        check("take off", things.take_off(club["object_id"], "right_hand"))
        check("multisell", trader.exchange(LECTOR, CHISEL))
        check("warehouse: deposit", trader.deposit(WAREHOUSE, {CHISEL}))
        check("warehouse: withdraw", trader.withdraw(WAREHOUSE, {CHISEL}))
    finally:
        stop.set()
        thread.join()
        print("packets without a handler:", {hex(k): n for s in (a, b) for k, n in s.journal.unknown.items()})
        a.close()
        b.close()
        time.sleep(4.0)
        server.set_access(FIRST[1], GENERAL)
    print(f"{sum(bool(v) for _, v in results)} of {len(results)} ok")


if __name__ == "__main__":
    main()

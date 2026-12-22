"""
The Seven Signs on the live server with three test characters, the periods changed by hand (``//ssq_period``, the
``AdminSevenSigns`` command) and the stones given by a GM instead of hunted::

    python -m l2_agent.testing.signs_test prepare      # create them: level 40, first class, items, in Dion
    python -m l2_agent.testing.signs_test competition  # join, give stones, dive into a necropolis / catacomb, quest 385
    python -m l2_agent.testing.signs_test validation   # Dawn wins with Avarice and Gnosis: exchange, reward, Mammon
    python -m l2_agent.testing.signs_test reset        # a new cycle: recruiting, then the competition again

* ``ssq01`` joins the Dawn for 50 000 adena, gives part of its stones through the form, keeps the rest for the
  exchange; ``ssq02`` joins the Dawn with a Lord of Manor's certificate and gives all; ``ssq03`` joins the Dusk.
* In the validation period the Dusk lost: ``ssq03`` must be turned away at a gatekeeper and still get out.

Each check is a row of ``checkpoints/agent/signs/test.csv`` (stage, account, check, ok, detail). The characters get
master access only while the GM gives them items, then 0 again.
"""

from __future__ import annotations

import argparse
import csv
import logging
import threading
import time

from l2_client import packets

from ..character import Character
from ..config import STATE_DIR, CharacterConfig
from ..geomap import GeoMap
from ..knowledge import Knowledge
from ..nicks import nick
from ..persona import Mood, Persona
from ..session import Session, SessionConfig
from ..signs.catalog import (
    ANCIENT_ADENA,
    AVARICE,
    BLANK_SCROLL,
    BLUE_STONE,
    CERTIFICATE,
    DAWN,
    DAWN_PRIESTS,
    DUSK,
    GNOSIS,
    GREEN_STONE,
    MAMMON_BLACKSMITH,
    MAMMON_MERCHANT,
    RED_STONE,
    VALIDATION,
)
from ..travel import SCROLL_OF_ESCAPE
from . import gm, server
from .gm import MASTER, command

log = logging.getLogger("signs_test")

MODEL = "checkpoints/agent/combat_policy.onnx"
#: account -> (side, seal)
TESTERS = {"ssq01": (DAWN, AVARICE), "ssq02": (DAWN, GNOSIS), "ssq03": (DUSK, GNOSIS)}
WARRIOR, LEVEL, EXP = 1, 40, 15_500_000
DION = (15600, 143000)
ITEMS = {57: 300_000, BLUE_STONE: 60, GREEN_STONE: 40, RED_STONE: 20, ANCIENT_ADENA: 20_000, BLANK_SCROLL: 40,
         SCROLL_OF_ESCAPE: 5, 1539: 30}
#: C-grade gear, so that a level-40 warrior lives through a dungeon: Samurai Longsword, Full Plate (armor, helmet,
#: boots, shield), soulshots C
GEAR = {135: 1, 356: 1, 2414: 1, 2438: 1, 2497: 1, 1464: 3000, SCROLL_OF_ESCAPE: 15}
#: the dungeons of the dive stage: the nearest to Dion of each kind
NEAR_DION = {"ssq01": "NecropolisOfThePilgrims", "ssq02": "CatacombOfTheHeretic", "ssq03": "CatacombOfTheHeretic"}
RESULTS = STATE_DIR / "signs" / "test.csv"
_lock = threading.Lock()


def note(stage: str, account: str, check: str, ok: bool, detail: object = "") -> bool:
    with _lock:
        RESULTS.parent.mkdir(parents=True, exist_ok=True)
        new = not RESULTS.exists()
        with RESULTS.open("a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["time", "stage", "account", "check", "ok", "detail"])
            w.writerow([time.strftime("%H:%M:%S"), stage, account, check, int(bool(ok)), str(detail)[:200]])
    log.info("%s %s %s: %s %s", stage, account, check, "OK" if ok else "FAIL", detail)
    return ok


def character(account: str, geomap: GeoMap | None) -> Character:
    login = SessionConfig(account=account, password=account + "pw", model=MODEL)
    persona = Persona.draw(account)
    c = Character(login, persona, Mood(persona), geomap, CharacterConfig(market=False), agent=account)
    c.log_in()
    c.session.idle(2.0)
    return c


def equip(c: Character) -> None:
    """Put on the test gear if it lies in the bag."""
    s = c.session
    for item_id in GEAR:
        if item_id in (1464, SCROLL_OF_ESCAPE):
            continue
        for item in s.items_of(item_id):
            if not item.get("equipped"):
                s.send(packets.build_use_item(item["object_id"]))
                s.idle(0.8)
    c.equipment.auto_shots()


def ssq(*commands: str) -> list[str]:
    """GM commands through the GM test character; what the server answered."""
    said = gm.run(list(commands))
    for line in said:
        log.info("GM: %s", line)
    return said


# -- the stages --------------------------------------------------------------------------------------------------------

def prepare(accounts: list[str]) -> None:
    k = Knowledge.shared()
    priest = min(DAWN_PRIESTS, key=lambda n: min((p.distance(*DION) for p in k.spawn_points(n)), default=1e9))
    spot = k.spawn_points(priest)[0]
    for i, account in enumerate(accounts):
        name = nick(account)
        create = dict(name=name, race=0, female=False, class_id=0, hair_style=1, hair_color=1, face=0)
        s = Session(SessionConfig(account=account, password=account + "pw", model=MODEL, create=create))
        s.connect()
        s.close()
        time.sleep(4.0)
        assert server.set_access(name, MASTER), name
        s = Session(SessionConfig(account=account, password=account + "pw", model=MODEL))
        s.connect()
        s.idle(1.5)
        items = dict(ITEMS)
        if TESTERS[account][0] == DAWN and account != "ssq01":
            items[CERTIFICATE] = 1
            items[57] = 40_000  # not enough for the fee: the certificate must do
        for item_id, count in items.items():
            command(s, f"create_item {item_id} {count}", 1.5)
        s.close()
        time.sleep(4.0)
        server.set_position(name, spot.x + 60 * i, spot.y + 80, spot.z, access_level=0)
        server.sql(f"UPDATE characters SET level={LEVEL}, exp={EXP}, sp=0, classid={WARRIOR}, base_class={WARRIOR} "
                   f"WHERE char_name='{name}' AND online=0")
        note("prepare", account, "created", True, f"{name} near priest {priest}")


def gear(accounts: list[str]) -> None:
    for account in accounts:
        name = nick(account)
        assert server.set_access(name, MASTER), name
        s = Session(SessionConfig(account=account, password=account + "pw", model=MODEL))
        s.connect()
        s.idle(1.5)
        for item_id, count in GEAR.items():
            command(s, f"create_item {item_id} {count}", 1.5)
        s.close()
        time.sleep(4.0)
        server.set_access(name, 0)
        note("gear", account, "geared", True, name)


def dive(c: Character, account: str) -> None:
    """Only the dungeon part of the competition: in, quest 385, a short hunt, out."""
    d, s = c.signs, c.session
    d.do_look()
    dungeon = next(x for x in d.catalog.dungeons if x.name == NEAR_DION[account])
    note("dive", account, "dungeon chosen", dungeon is not None, dungeon and dungeon.title)
    if dungeon is None:
        return
    inside = d.dungeons.enter(dungeon)
    note("dive", account, "entered", inside, d.dungeons.refusal or s.position)
    if inside:
        if 385 not in s.quests:
            d.yoke(dungeon.exit_keeper)
        ok = d.run("hunt", until=lambda: False, timeout=180.0)
        note("dive", account, "hunted", ok, f"{d.refusal} {d.journal.read()[-1]}")
    out = d.surface()
    note("dive", account, "back on the surface", out and not d.underground(), s.position)


def competition(c: Character, account: str) -> None:
    d, s = c.signs, c.session
    cabal, seal = TESTERS[account]
    note("competition", account, "period seen", d.do_look(), d.cycle.describe())
    note("competition", account, "joined", d.priest.join(cabal, seal) and d.cycle.cabal == cabal,
         f"{d.cycle.describe()} adena {s.adena} certificate {s.item_count(CERTIFICATE)} {d.priest.refusal}")
    if account == "ssq01":
        given = d.priest.contribute({BLUE_STONE: 20, RED_STONE: 5})
        note("competition", account, "contributed by the form", given == {BLUE_STONE: 20, RED_STONE: 5}, given)
    else:
        given = d.priest.contribute()
        note("competition", account, "contributed all", given and d.stone_points == 0, given)
    kinds = ("necro",) if account == "ssq01" else ("cata",)
    dungeon = d.dungeons.choose(s.char.level, kinds)
    note("competition", account, "dungeon chosen", dungeon is not None, dungeon and dungeon.title)
    if dungeon is None:
        return
    inside = d.dungeons.enter(dungeon)
    note("competition", account, "entered", inside, d.dungeons.refusal or s.position)
    if inside:
        d.yoke(dungeon.exit_keeper)
        note("competition", account, "quest 385 started", 385 in s.quests, s.quests)
        ok = d.run("hunt", until=lambda: False, timeout=120.0)
        note("competition", account, "hunted", ok, d.refusal)
    out = d.surface()
    note("competition", account, "back on the surface", out and not d.underground(), s.position)


def validation(c: Character, account: str) -> None:
    d, s = c.signs, c.session
    note("validation", account, "period seen", d.do_look() and d.cycle.period == VALIDATION, d.cycle.describe())
    if account == "ssq03":
        gate(c, account)
        return
    if account == "ssq01":
        got = d.priest.exchange_stones({GREEN_STONE: 5})
        note("validation", account, "stones exchanged by the form", got == 25, got)
        got = d.priest.exchange_stones()
        note("validation", account, "stones exchanged all", got > 0 and d.stone_points == 0, got)
    got = d.priest.claim_reward()
    note("validation", account, "reward", got > 0, f"{got} {d.priest.refusal}")
    mammon(c, account)


def gate(c: Character, account: str) -> None:
    """The losers: no dungeon of their own choice, and the gatekeeper turns them away when they try."""
    d, s = c.signs, c.session
    d.do_look()
    dungeon = d.dungeons.choose(s.char.level, ("cata", "necro"))
    note("validation", account, "losers have no dungeon", dungeon is None, dungeon and dungeon.title)
    d.cycle.winner, d.cycle.seals = None, {}  # the gatekeeper's word, not its own: forget what it knows and try
    dungeon = next(x for x in d.catalog.dungeons if x.name == NEAR_DION[account])
    entered = d.dungeons.enter(dungeon)
    note("validation", account, "turned away", not entered and d.dungeons.refusal.startswith("refused"),
         d.dungeons.refusal)
    out = d.surface()
    note("validation", account, "back on the surface", out and not d.underground(), s.position)


def mammon(c: Character, account: str) -> None:
    """The Merchant (ssq01: buys an enchant, changes AA) or the Blacksmith (ssq02: its list), deaths on the way allowed."""
    d, s = c.signs, c.session
    npc_id, places = (MAMMON_MERCHANT, 8) if account == "ssq01" else (MAMMON_BLACKSMITH, 6)
    npc = None
    for _ in range(4):  # a death on the way ends a search: up again in the town and on to the places left
        if s.world.dead:
            c.fighter.revive()
        npc = d.seeker.find(npc_id, places=places)
        if npc is not None:
            break
    note("validation", account, f"{s.knowledge.npc_name(npc_id)} found", npc is not None, npc and (npc.x, npc.y))
    if npc is not None and npc_id == MAMMON_MERCHANT:
        aa = s.item_count(ANCIENT_ADENA)
        bought = [d.shop.buy(item) for item in d.shop.wanted()]
        note("validation", account, "bought from the Merchant", any(bought),
             f"wanted {d.shop.wanted() or 'nothing it can pay'}, AA {aa} -> {s.item_count(ANCIENT_ADENA)}")
    if npc is not None and npc_id == MAMMON_BLACKSMITH:
        offers = d.shop.browse_blacksmith()
        note("validation", account, "Blacksmith's list", offers > 0, offers)
    out = d.surface()
    note("validation", account, "back on the surface", out and not d.underground(), s.position)
    if npc_id == MAMMON_MERCHANT:
        adena = d.priest.aa_to_adena(1000)
        note("validation", account, "AA to adena", adena == 1000, adena)


def play(stage, accounts: list[str]) -> None:
    geomap = GeoMap()

    def one(account: str) -> None:
        c = None
        try:
            c = character(account, geomap)
            if c.session.world.dead:
                c.fighter.revive()
            equip(c)
            stage(c, account)
        except Exception as e:  # one tester's failure is a row, not the end of the others
            log.exception("%s failed", account)
            note(stage.__name__, account, "crashed", False, repr(e))
        finally:
            if c is not None and c.session is not None:
                c.session.close()

    threads = [threading.Thread(target=one, args=(a,), name=a) for a in accounts]
    for t in threads:
        t.start()
        time.sleep(5.0)
    for t in threads:
        t.join()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("stage", choices=("prepare", "gear", "competition", "dive", "validation", "mammon", "gate", "reset",
                                          "info"))
    parser.add_argument("accounts", nargs="*", default=list(TESTERS))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(threadName)s %(name)s: %(message)s")
    logging.getLogger("l2_agent.signs.dungeon").setLevel(logging.DEBUG)  # every swim click and the server's answer
    accounts = args.accounts or list(TESTERS)
    if args.stage == "prepare":
        prepare(accounts)
    elif args.stage == "gear":
        gear(accounts)
    elif args.stage == "dive":
        play(dive, accounts)
    elif args.stage in ("mammon", "gate"):
        play(mammon if args.stage == "mammon" else gate, accounts)
    elif args.stage == "info":
        ssq("ssq_info")
    elif args.stage == "competition":
        said = ssq("ssq_info")
        if not any("Competition" in line for line in said):
            log.error("Not the competition period: %s", said)
            return
        play(competition, accounts)
    elif args.stage == "validation":
        said = ssq("ssq_info")
        if not any("Validation" in line for line in said):
            ssq("ssq_winner dawn", "ssq_period", "ssq_period")
        ssq("ssq_seal avarice dawn", "ssq_seal gnosis dawn", "ssq_info")
        play(validation, accounts)
    elif args.stage == "reset":
        said = ssq("ssq_info")
        if any("Validation" in line for line in said):
            ssq("ssq_period")
        ssq("ssq_period", "ssq_info")


if __name__ == "__main__":
    main()

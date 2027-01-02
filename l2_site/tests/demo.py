"""``python -m tests.demo``: the site on port 8080 over made-up databases, to look at the pages without the game."""

import math
import random
import threading
import time
from pathlib import Path

import uvicorn

from l2_site.api import Site, create_app
from l2_site.config import Config, ServerConfig
from l2_site.names import SLOTS, Names

from .servers import GIRAN, Databases

HERE = Path(__file__).resolve().parents[1]
DRESS = {7: 69, 10: 352, 11: 2378, 6: 2411, 9: 2449, 12: 2425, 8: 628, 3: 913, 1: 850, 2: 850, 4: 881, 5: 881}


def fill(db: Databases, names: Names, many: int = 260) -> None:
    dice = random.Random(1)
    hero = 268435458
    for slot, item in DRESS.items():
        db.put("l2jdb.items", owner_id=hero + 90, object_id=300000000 + slot, item_id=item, count=1, loc="PAPERDOLL", loc_data=slot, enchant_level=4 if slot == 7 else 0)
    db.character(hero + 90, "Morkessa", account_name="aden003", level=46, classid=34, race=2, exp=names.experience[45] + 2_000_000, clanid=268500001,
                 title="Темний танець", maxHp=2400, curHp=1900, maxMp=900, curMp=310, maxCp=1400, curCp=1400)
    for n, item in enumerate(dice.sample([i for i, v in names.items.items() if v.get("icon") and not v.get("quest")], 45)):
        db.put("l2jdb.items", owner_id=hero + 90, object_id=300001000 + n, item_id=item, count=dice.choice((1, 1, 20, 1500)), loc="INVENTORY", loc_data=n, enchant_level=0)
    db.put("l2jdb.items", owner_id=hero + 90, object_id=300002000, item_id=57, count=1_834_551, loc="INVENTORY", loc_data=0, enchant_level=0)
    for skill in dice.sample([i for i, s in names.skills.items() if i < 400 and s["name"]], 30):
        db.put("l2jdb.character_skills", charId=hero + 90, skill_id=skill, skill_level=names.skills[skill]["levels"], class_index=0)
    for quest in dice.sample([q for q, v in names.quests.items() if len(v["steps"]) > 2], 4):
        db.put("l2jdb.character_quests", charId=hero + 90, name=f"Q{quest:05d}_X", var="<state>", value="Started")
        db.put("l2jdb.character_quests", charId=hero + 90, name=f"Q{quest:05d}_X", var="cond", value="2")
    now = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
    for n in range(3, many):
        name = "Morkessa" if n == 3 else f"{dice.choice(('Dark', 'Mad', 'Steel', 'Lucky', 'Silent', 'Red'))}{dice.choice(('Knight', 'Bear', 'Smith', 'Arrow', 'Wolf'))}{n}"
        _, x, y, z, *_ = dice.choice(names.grounds)
        if dice.random() < .3:
            x, y, z = GIRAN
        if n != 3:
            db.character(hero + 1000 + n, name, account_name=f"aden{n:03d}", level=dice.randint(18, 52), classid=dice.choice(list(names.classes)), race=dice.randint(0, 4),
                         x=x + dice.randint(-900, 900), y=y + dice.randint(-900, 900), z=z, curHp=dice.randint(1, 200), clanid=268500001 if dice.random() < .2 else 0)
        db.put("aden_agents.agent", agent_id=n, code=f"aden{n:03d}", created_at=now)
        db.put("aden_agents.account", account_id=n, agent_id=n, key_name=f"aden{n:03d}", login=f"aden{n:03d}", created_at=now)
        db.put("aden_agents.game_character", character_id=n, account_id=n, name=name)
        db.put("aden_agents.character_status", character_id=n, seen_at=now, level=30, class_id=1, step=dice.choice(('["hunt", "Cruma Marshlands"]', '["sell"]', '["rest"]', '["party"]')))
    for n in range(900):
        who, at = dice.randint(3, many - 1), time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() - dice.randint(0, 80000)))
        kind = dice.choice(("death", "level", "class", "raid"))
        db.put("aden_agents.milestone", at=at, character_id=who if n % 9 else 5, kind=kind, value={"class": 2, "raid": 25001}.get(kind, 31), data='{"by": "Orc Shaman"}')
    for n in range(140):
        at = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() - n * 400))
        db.put("aden_agents.chat_line", said_at=at, agent_id=1, person_id=1 + n % 2, mine=n % 3 == 0, channel=dice.choice(("whisper", "all", "clan")), text=dice.choice(
            ("привіт", "шукаю паті на Cruma, 30+", "дякую за меч, виручив", "хто продає заряди D?", "ага, іду", "почекай, здам квест і прийду до вас")))
        db.put("aden_agents.event", at=at, agent_id=1, character_id=1, source="journal", kind=dice.choice(("quest", "craft", "party_joined", "store_open")), person_id=1 if n % 4 == 0 else None,
               status=dice.choice(("ok", "failed")), reason=dice.choice(("no path", None)), data=dice.choice(('{"item_id": 1463}', '{"recipe": 21, "runs": 2, "asked": 3}')))
        db.put("aden_agents.event", at=at, agent_id=1, character_id=1, source="market", kind="deal", status=dice.choice(("done", "cancelled")), person_id=1,
               data='{"give": {"1463": 200}, "take": {"57": 9000}}')
        if n < 30:
            db.put("aden_agents.play_session", character_id=1, host="l2-agents", started_at=time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() - n * 9000 - 9000)),
                   ended_at=time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() - n * 9000 - 2000)), end_reason=dice.choice(("stop", "lost")), level_from=18, level_to=19,
                   exp_from=1000, exp_to=250000, adena_from=5000, adena_to=41000)


def trade(db: Databases, names: Names) -> None:
    """Offline stores and two weeks of deals."""
    dice, hero = random.Random(2), 268435458
    goods = [1463, 1458, 1539, 1060, 69, 352, 2378, 1864, 1865, 1867, 1870, 956, 955]
    for n in range(60, 120):
        who, kind = hero + 1000 + n, dice.choice((1, 1, 3, 5))
        db.put("l2jdb.character_offline_trade", charId=who, time=int((time.time() - dice.randint(600, 90000)) * 1000), type=kind, title=dice.choice(("Дешево!", "D заряди", "")))
        for m, item in enumerate(dice.sample(goods, 3)):
            number = 310000000 + n * 10 + m
            if kind == 1:
                db.put("l2jdb.items", owner_id=who, object_id=number, item_id=item, count=500, loc="INVENTORY", loc_data=m, enchant_level=dice.choice((0, 0, 3)) if item in (69, 352, 2378) else 0)
            db.put("l2jdb.character_offline_trade_items", charId=who, item=number if kind == 1 else item if kind == 3 else dice.choice(list(names.recipes)), count=dice.randint(1, 500), price=dice.randint(20, 90000))
    for n in range(160):
        at = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() - dice.randint(0, 9 * 86400)))
        db.put("aden_agents.deal", at=at, character_id=dice.randint(4, 200), side=dice.choice(("sold", "bought")), item_id=1463, count=dice.randint(50, 900), price=dice.randint(9, 26),
               person_id=1 + n % 3, channel="store", town="Giran")


def living(site: Site, names: Names) -> None:
    """A made-up exporter: everybody is there, a part of them in parties."""
    world, dice = site.worlds["interlude"], random.Random(3)
    rows = [r for r in world.game.online()]
    players = []
    for n, r in enumerate(rows):
        leader = rows[n - n % 7] if n % 7 < 5 and n < 180 else None
        near = leader or r
        players.append({"objectId": r["charId"], "name": r["char_name"], "classId": r["classid"], "level": r["level"], "x": near["x"] + dice.randint(-400, 400), "y": near["y"] + dice.randint(-400, 400),
                        "z": near["z"], "hp": dice.randint(50, 900), "maxHp": 900, "mp": dice.randint(10, 400), "maxMp": 400, "dead": n % 29 == 3, "inCombat": n % 3 == 0, "sitting": n % 5 == 0,
                        "group": "agent" if r["account_name"].startswith("aden") else "player", "clanId": r["clanid"], "title": r["title"], **({"partyId": leader["charId"]} if leader else {})})
        stall = world.game.offline_stores().get(r["charId"]) if 60 <= n < 130 else None
        if stall:
            players[-1] |= {"offline": True, "store": {1: "sell", 3: "buy", 5: "craft"}[stall]}
            players[-1].pop("partyId", None)
    while True:
        world.feed.take({"time": time.time() * 1000, "players": players})
        time.sleep(1)


def main() -> None:
    db, names = Databases(), Names.load(HERE / "data")
    try:
        db.start()
        fill(db, names)
        trade(db, names)
        options = db.folder / "site.cnf"
        site = Site(Config((ServerConfig("interlude", "Interlude", options, feed_url="http://127.0.0.1:9/"),), (), options, agents_server="interlude",
                           data=HERE / "data", web=HERE / "web/dist", state=db.folder / "state"), names)
        site.board.look()
        for minute in range(0, 1440, 2):
            people = {"agent": int(200 + 60 * math.sin(minute / 200)), "player": minute // 300, "rl": 0, "offline_shop": 30 + minute // 40}
            site.board.board["servers"][0]["counts"] = {"online": sum(people.values()), **people}
            if not 500 < minute < 600:
                site.sampler.take(time.time() - 86400 + minute * 60)
        threading.Thread(target=living, args=(site, names), daemon=True).start()
        uvicorn.run(create_app(site), port=8080, log_level="warning")
    finally:
        db.stop()


assert set(DRESS) <= set(SLOTS)
if __name__ == "__main__":
    main()

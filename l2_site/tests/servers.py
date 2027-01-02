"""Both databases with a few characters, on a MariaDB of its own: a folder in ``/tmp``, a socket and no port."""

import getpass
import shutil
import subprocess
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

import pymysql

from l2_site.names import Names

ROOT = Path(__file__).resolve().parents[2]
GAME_SQL = ROOT / "L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/db_installer/sql/game"
AGENTS_SQL = ROOT / "l2_agent/l2_agent/store/sql"
GAME_TABLES = ("characters", "items", "item_attributes", "character_quests", "character_skills", "character_subclasses", "character_hennas",
               "character_recipebook", "character_friends", "character_raid_points", "character_offline_trade", "character_offline_trade_items",
               "seven_signs", "olympiad_nobles", "heroes", "pets", "clan_data", "clan_subpledges", "crests")
GIRAN = (83400, 148000, -3400)
ALIA, BOR, VERA, CARL = 268435457, 268435458, 268435459, 268435460  #: a player, an agent, an agent with a store, one who is away
CLAN = 268500001

#: enough of the reference for the tests, so that they need no game client
REFERENCE = {
    "items": {"57": {"name": "Adena", "icon": "etc_adena_i00"}, "1": {"name": "Short Sword", "icon": "weapon_small_sword_i00", "slot": "rhand"},
              "23": {"name": "Wooden Breastplate"}, "2386": {"name": "Wooden Gaiters"}, "43": {"name": "Wooden Helmet"},
              "1060": {"name": "Lesser Healing Potion"}, "1084": {"name": "Gallint's Oak Wand", "quest": True}},
    "skills": {"3": {"name": "Power Strike", "icon": "skill0003", "levels": 9, "passive": False}},
    "classes": {"0": {"name": "Fighter"}, "1": {"name": "Warrior", "parent": 0}, "2": {"name": "Gladiator", "parent": 1}},
    "experience": [0, 68, 363, 1168], "sets": [{"chest": [23], "legs": [2386], "head": [43]}], "recipes": {"5": [1, 1]},
    "dyes": {"1": {"item": 1060, "stats": {"str": 1}}},
    "zones": [{"name": "Giran", "kind": "town", "low": -4000, "high": -3000,
               "corners": [[80000, 145000], [86000, 145000], [86000, 151000], [80000, 151000]]}],
    "quests": {"1": {"name": "Letters of Love", "steps": {"1": ["Listen", "Go to Darin", []], "2": ["Carry", "Bring it", [[1084, 3]]]}},
               "2": {"name": "What Women Want", "steps": {}}},
    "grounds": [["Ruins of Agony", -42000, 122000, -3000]],
}


def names() -> Names:
    return Names(REFERENCE)


class Databases:
    """``start`` raises ``SkipTest`` where there is no MariaDB."""

    def __init__(self):
        self.folder, self.process = None, None

    def start(self):
        program, install = shutil.which("mariadbd"), shutil.which("mariadb-install-db")
        if not program or not install:
            raise unittest.SkipTest("no MariaDB server on this machine")
        self.folder = Path(tempfile.mkdtemp(prefix="l2site"))
        self.socket, data, who = str(self.folder / "s"), self.folder / "data", getpass.getuser()
        subprocess.run([install, "--no-defaults", f"--datadir={data}", f"--user={who}", "--skip-test-db",
                        "--auth-root-authentication-method=normal"], check=True, capture_output=True)
        with open(self.folder / "log", "wb") as log:
            self.process = subprocess.Popen([program, "--no-defaults", f"--datadir={data}", f"--user={who}", f"--socket={self.socket}",
                                             "--skip-networking", "--innodb-buffer-pool-size=64M"], stdout=log, stderr=log)
        for _ in range(300):
            try:
                self.connect().close()
                break
            except pymysql.err.OperationalError:
                time.sleep(0.1)
        (self.folder / "site.cnf").write_text(f"[client]\nsocket={self.socket}\nuser=aden_site\npassword=site\n")
        self.fill()
        return self

    def connect(self, **more):
        return pymysql.connect(**{"unix_socket": self.socket, "user": "root", "autocommit": True, **more})

    def script(self, schema: str, text: str) -> None:
        subprocess.run([shutil.which("mariadb"), "--no-defaults", f"--socket={self.socket}", "--user=root", schema], input=text.encode(),
                       check=True, capture_output=True)

    def put(self, table: str, **row) -> None:
        with closing(self.connect()) as c, c.cursor() as cursor:
            cursor.execute(f"INSERT INTO {table} ({', '.join(f'`{k}`' for k in row)}) VALUES ({', '.join(['%s'] * len(row))})", list(row.values()))

    def fill(self) -> None:
        with closing(self.connect()) as c, c.cursor() as cursor:
            for schema in ("l2jdb", "aden_agents"):
                cursor.execute(f"CREATE DATABASE {schema} CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
        for table in GAME_TABLES:
            self.script("l2jdb", (GAME_SQL / f"{table}.sql").read_text())
        for path in sorted(AGENTS_SQL.glob("*.sql")):
            self.script("aden_agents", path.read_text())
        # the very rights the site gets on the real server
        self.script("mysql", (ROOT / "l2_site/deploy/grants.sql").read_text().replace("'192.168.1.%'", "'localhost'").replace("@PASSWORD@", "site"))
        self._game()
        self._agents()

    def character(self, number: int, name: str, **more) -> None:
        self.put("l2jdb.characters", **{
            "charId": number, "char_name": name, "account_name": name.lower(), "level": 2, "maxHp": 200, "curHp": 150, "maxMp": 90, "curMp": 80,
            "maxCp": 50, "curCp": 50, "x": GIRAN[0], "y": GIRAN[1], "z": GIRAN[2], "exp": 200, "classid": 0, "race": 0, "sex": 1, "karma": 0,
            "pvpkills": 1, "pkkills": 0, "online": 1, "onlinetime": 7200, "lastAccess": 1_790_000_000_000, "title": "", "clanid": 0, **more})

    def _game(self) -> None:
        put = self.put
        self.character(ALIA, "Alia", title="Queen_100%", clanid=CLAN, sponsor=0, apprentice=BOR, nobless=1)
        self.character(BOR, "Bor", account_name="aden001", level=20, clanid=CLAN, sponsor=ALIA, classid=1, subpledge=-1)
        self.character(VERA, "Vera", account_name="aden002", level=40, classid=2)
        self.character(CARL, "Carl", account_name="rlactor07", online=0, x=-42000, y=121000, z=-3000)
        put("l2jdb.clan_data", clan_id=CLAN, clan_name="Lions", clan_level=5, leader_id=ALIA, crest_id=7, ally_id=0, hasCastle=0)
        put("l2jdb.clan_subpledges", clan_id=CLAN, sub_pledge_id=-1, name="Cubs", leader_id=0)
        thing = 268600000
        for item, count, loc, slot, enchant in ((1, 1, "PAPERDOLL", 7, 4), (23, 1, "PAPERDOLL", 10, 0), (2386, 1, "PAPERDOLL", 11, 0),
                                                (43, 1, "PAPERDOLL", 6, 0), (57, 123456, "INVENTORY", 0, 0), (1084, 2, "INVENTORY", 1, 0),
                                                (1060, 30, "INVENTORY", 2, 0), (1, 1, "WAREHOUSE", 0, 0)):
            thing += 1
            put("l2jdb.items", owner_id=BOR, object_id=thing, item_id=item, count=count, loc=loc, loc_data=slot, enchant_level=enchant)
        put("l2jdb.item_attributes", itemId=268600001, augAttributes=1234567)
        for quest, var, value in (("Q00001_LettersOfLove", "<state>", "Started"), ("Q00001_LettersOfLove", "cond", "2"),
                                  ("Q00002_WhatWomenWant", "<state>", "Completed"), ("Tutorial", "<state>", "Started")):
            put("l2jdb.character_quests", charId=BOR, name=quest, var=var, value=value)
        put("l2jdb.character_skills", charId=BOR, skill_id=3, skill_level=9, class_index=0)
        put("l2jdb.character_hennas", charId=BOR, symbol_id=1, slot=1, class_index=0)
        put("l2jdb.character_recipebook", charId=BOR, id=5, type=1)
        put("l2jdb.character_friends", charId=BOR, friendId=ALIA, relation=0)
        put("l2jdb.character_friends", charId=BOR, friendId=CARL, relation=1)
        put("l2jdb.seven_signs", charId=BOR, cabal="dawn", seal=1, ancient_adena_amount=50)
        put("l2jdb.character_raid_points", charId=BOR, boss_id=25001, points=12)
        put("l2jdb.items", owner_id=VERA, object_id=268700001, item_id=1, count=1, loc="INVENTORY", loc_data=0, enchant_level=3)
        put("l2jdb.character_offline_trade", charId=VERA, time=1_790_000_000_000, type=1, title="Дешево")
        put("l2jdb.character_offline_trade_items", charId=VERA, item=268700001, count=1, price=5000)

    def _agents(self) -> None:
        put = self.put
        now = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
        later = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() + 3600))
        half = dict.fromkeys(("extraversion", "agreeableness", "conscientiousness", "stability", "openness", "honesty", "risk", "progress", "economy",
                              "pvp", "status", "social", "teamplay", "exploration", "reaction_s", "break_every_min", "break_min", "stamina_h"), 0.5)
        for n, name in ((1, "Bor"), (2, "Vera")):
            put("aden_agents.agent", agent_id=n, code=f"aden00{n}", created_at=now)
            put("aden_agents.account", account_id=n, agent_id=n, key_name=f"aden00{n}", login=f"aden00{n}", password_enc=b"secret", created_at=now)
            put("aden_agents.game_character", character_id=n, account_id=n, name=name)
            put("aden_agents.persona", agent_id=n, **half)
        put("aden_agents.agent_lease", agent_id=1, host="l2-agents", pid=1, until_at=later)
        put("aden_agents.character_status", character_id=1, seen_at=now, level=20, class_id=1, area="Ruins of Agony", step='["hunt", "Ruins of Agony"]')
        put("aden_agents.play_session", character_id=1, host="l2-agents", started_at=now, level_from=19)
        put("aden_agents.character_quest", character_id=1, quest_id=3, done=1, done_order=1)
        put("aden_agents.milestone", at=now, character_id=1, kind="level", value=20)

    def stop(self) -> None:
        if self.process is not None:
            self.process.terminate()
            self.process.wait(30)
        if self.folder is not None:
            shutil.rmtree(self.folder, ignore_errors=True)

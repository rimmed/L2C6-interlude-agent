"""The site against both databases, asked as a browser asks it."""

import dataclasses
import io
import json
import tempfile
import time
import unittest
from pathlib import Path

import pymysql
from fastapi.testclient import TestClient

from l2_site.api import Site, create_app
from l2_site.config import Config, Probe, ServerConfig
from l2_site.db import ReadDb

from .servers import ALIA, BOR, CARL, CLAN, VERA, Databases, names

DB = Databases()


def setUpModule():
    try:
        DB.start()
    except BaseException:
        DB.stop()
        raise


def tearDownModule():
    DB.stop()


def player(number: int, name: str, **more) -> dict:
    return {"objectId": number, "name": name, "classId": 1, "level": 21, "x": -42000, "y": 122000, "z": -3000, "heading": 0, "hp": 10, "maxHp": 300,
            "mp": 5, "maxMp": 100, "dead": False, "inCombat": True, "sitting": False, "pvpFlag": 0, "karma": 0, "group": "player", **more}


class SiteTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        (self.folder / "data/icons").mkdir(parents=True)
        (self.folder / "data/icons/etc_adena_i00.png").write_bytes(b"png")
        (self.folder / "secret.png").write_bytes(b"no")
        options = DB.folder / "site.cnf"
        self.site = Site(Config(
            (ServerConfig("one", "One", options, feed_url="http://127.0.0.1:9/", probes=(Probe("game", "h", 7777),)),),
            (Probe("login", "h", 2106),), options, agents_server="one",
            data=self.folder / "data", web=self.folder / "web", state=self.folder / "state"), names())
        self.addCleanup(self.site.stop)
        self.site.board._look = lambda p: (p.name == "game", 1.0)
        self.http = TestClient(create_app(self.site))  # without `with`: no threads

    def get(self, path: str, code: int = 200):
        answer = self.http.get(path)
        self.assertEqual(answer.status_code, code, answer.text[:500])
        return answer.json() if code == 200 else answer

    def live(self, *players: dict) -> None:
        self.site.worlds["one"].feed.take({"time": time.time() * 1000, "players": list(players)})

    # -- who is online -----------------------------------------------------------------------------------------------------

    def test_without_the_exporter_the_database_says_who_is_online(self):
        said = self.get("/api/online/one?order=name&down=false")
        self.assertEqual([r["name"] for r in said["rows"]], ["Alia", "Bor", "Vera"])
        self.assertEqual(said["feed"], "away")
        alia, bor, vera = said["rows"]
        self.assertEqual((alia["group"], bor["group"], bor["agent"]), ("player", "agent", "aden001"))
        self.assertEqual((alia["clan"]["name"], alia["place"]["name"], alia["live"]), ("Lions", "Giran", False))
        self.assertEqual(bor["step"], ["hunt", "Ruins of Agony"])
        self.assertEqual((vera["store"], vera["offline_shop"], bor["offline_shop"]), ("sell", True, False))

    def test_an_agent_says_sooner_where_it_is(self):
        world = self.site.worlds["one"]
        world.roster()["Bor"]["at"] = (-42000, 122000, -3000)
        self.assertEqual({r["name"]: r["place"]["name"] for r in world.online()}, {"Alia": "Giran", "Vera": "Giran", "Bor": "Ruins of Agony"})

    def test_the_exporter_wins_over_the_database(self):
        self.live(player(BOR, "Bor", partyId=5), player(CARL, "Carl", group="rl"))
        rows = {r["name"]: r for r in self.get("/api/online/one")["rows"]}
        self.assertEqual(set(rows), {"Bor", "Carl"})
        bor = rows["Bor"]
        self.assertEqual((bor["level"], bor["hp"], bor["fights"], bor["party"], bor["live"]), (21, [10, 300], True, 5, True))
        self.assertEqual((bor["place"]["name"], bor["clan"]["name"]), ("Ruins of Agony", "Lions"))
        self.assertEqual(rows["Carl"]["group"], "rl")

    def test_who_the_database_calls_offline_is_known_all_the_same(self):
        self.live(player(CARL, "Carl", store="sell", offline=True))  # a store brought back by the server; the exporter does not know the account
        carl = self.get("/api/online/one")["rows"][0]
        self.assertEqual((carl["group"], carl["offline_shop"], carl["last"]), ("rl", True, 1_790_000_000))

    def test_filters_order_and_pages(self):
        def found(query):
            return [r["name"] for r in self.get(f"/api/online/one?{query}")["rows"]]
        self.assertEqual(found("order=level"), ["Vera", "Bor", "Alia"])
        self.assertEqual(found("order=level&down=false"), ["Alia", "Bor", "Vera"])
        self.assertEqual(found("group=agent"), ["Bor"])
        self.assertEqual(found("group=offline_shop"), ["Vera"])
        self.assertEqual(found("store=any"), ["Vera"])
        self.assertEqual(found("q=LION"), ["Bor", "Alia"])
        self.assertEqual(found("q=aden001"), ["Bor"])
        self.assertEqual(found("clan=0"), ["Vera"])
        self.assertEqual(found("level_from=20&level_to=39"), ["Bor"])
        self.assertEqual(found("order=nonsense&page=2"), [])
        self.get("/api/online/other", 404)
        self.get("/api/online/one?page=0", 422)

    # -- the card ----------------------------------------------------------------------------------------------------------

    def test_the_card_of_an_agent(self):
        c = self.get(f"/api/characters/one/{BOR}")
        self.assertEqual(c["missing"], [])
        self.assertEqual((c["name"], c["class"], c["about"]["race"], c["about"]["tier"], c["about"]["hours"]), ("Bor", "Warrior", "Human", 1, 2.0))
        sword = c["worn"]["rhand"]
        self.assertEqual((sword["name"], sword["enchant"], sword["augment"]), ("Short Sword", 4, 1234567))
        self.assertTrue(c["set"])
        self.assertEqual((c["adena"], [i["name"] for i in c["bag"]], [i["name"] for i in c["quest_bag"]]),
                         (123456, ["Lesser Healing Potion"], ["Gallint's Oak Wand"]))
        self.assertEqual([i["name"] for i in c["warehouse"]], ["Short Sword"])
        quest = c["quests"]["active"][0]
        self.assertEqual((quest["name"], quest["step"], quest["text"], quest["needs"][0]["need"], quest["needs"][0]["have"]),
                         ("Letters of Love", 2, "Bring it", 3, 2))
        self.assertEqual([q["quest"] for q in c["quests"]["done"]], [2, 3])
        self.assertEqual((c["clan"]["rank"], c["clan"]["unit_name"], c["clan"]["sponsor"]), ("Heir", "Cubs", "Alia"))
        self.assertEqual((c["skills"][0]["name"], c["skills"][0]["level"], c["recipes"][0]["name"]), ("Power Strike", 9, "Short Sword"))
        self.assertEqual(([f["name"] for f in c["friends"]], [f["name"] for f in c["blocked"]]), (["Alia"], ["Carl"]))
        self.assertEqual((c["signs"]["cabal"], c["raid_points"], c["dyes"][0]["stats"]), ("dawn", 12, {"str": 1}))
        self.assertEqual((c["player"]["agent"], c["player"]["runs"], c["player"]["traits"]["risk"], c["history"][-1]["kind"]), ("aden001", True, 0.5, "level"))

    def test_the_running_server_tells_more(self):
        self.live(player(BOR, "Bor", partyId=ALIA, store="sell"))
        self.site.worlds["one"].feed._fetch = lambda url, timeout: {
            "exp": 1168, "sp": 7, "load": 5, "maxLoad": 50, "slots": 80, "charges": 0, "stats": {"pAtk": 9}, "target": {"id": 1, "name": "Gremlin"},
            "effects": [{"kind": "buff", "skill": 3, "level": 1, "left": 60}],
            "party": {"leader": ALIA, "loot": "RANDOM", "channel": False, "members": [{"id": ALIA, "name": "Alia", "classId": 0, "level": 2, "hp": 1, "maxHp": 2, "dead": False}]},
            "items": [{"object": 1, "item": 57, "count": 99, "enchant": 0, "loc": "INVENTORY", "slot": 0}, {"object": 2, "item": 1, "count": 1, "enchant": 9, "loc": "PAPERDOLL", "slot": 7}],
            "store": {"kind": "craft", "title": "W", "goods": [[5, 0, 0, 700]]}}
        c = self.get(f"/api/characters/one/{BOR}")
        self.assertEqual((c["adena"], c["worn"]["rhand"]["enchant"], list(c["worn"]), c["bag"]), (99, 9, ["rhand"], []))
        self.assertEqual([i["name"] for i in c["warehouse"]], ["Short Sword"])
        self.assertEqual((c["now"]["effects"][0]["name"], c["now"]["party"]["members"][0]["class"], c["about"]["sp"]), ("Power Strike", "Fighter", 7))
        self.assertEqual((c["store_goods"]["goods"][0]["name"], c["store_goods"]["goods"][0]["price"]), ("Short Sword", 700))

    def test_an_exporter_without_details_is_no_loss(self):
        self.live(player(BOR, "Bor"))  # nobody answers at the address of the feed
        c = self.get(f"/api/characters/one/{BOR}")
        self.assertEqual((c["now"], c["adena"], c["live"], c["missing"]), (None, 123456, True, []))

    def test_the_card_of_a_player_and_of_a_store(self):
        alia = self.get(f"/api/characters/one/{ALIA}")
        self.assertIsNone(alia["player"])
        self.assertEqual((alia["clan"]["leader"], alia["clan"]["rank"], alia["clan"]["apprentice"], alia["about"]["noble"]), (True, "Elder", "Bor", True))
        store = self.get(f"/api/characters/one/{VERA}")["store_goods"]
        self.assertEqual((store["kind"], store["title"], store["goods"][0]["name"], store["goods"][0]["enchant"], store["goods"][0]["price"]),
                         ("sell", "Дешево", "Short Sword", 3, 5000))
        self.get("/api/characters/one/1", 404)

    def test_a_part_that_fails_does_not_take_the_card_with_it(self):
        def broken(_number):
            raise pymysql.err.ProgrammingError(1146, "no such table")
        self.site.worlds["one"].game.quests = broken
        c = self.get(f"/api/characters/one/{BOR}")
        self.assertEqual((c["missing"], c["adena"]), (["quests"], 123456))

    # -- the agents as players ---------------------------------------------------------------------------------------------

    def test_the_page_of_an_agent(self):
        a = self.get("/api/agents/one/1")
        self.assertEqual(a["missing"], [])
        self.assertEqual((a["code"], a["nick"], a["runs"], a["host"]), ("aden001", "Nesha", True, "l2-agents"))
        self.assertEqual([(c["name"], c["kind"], c["line"] and c["line"]["id"]) for c in a["characters"]], [("Bor", "first", BOR), (None, "healer", None)])
        self.assertEqual((a["plan"]["goal"]["kind"], a["plan"]["goal"]["left_h"], a["plan"]["aims"][0]["content"]), ("levels", 13.5, 0.8))
        self.assertEqual((a["needs"][0]["need"], a["needs"][0]["tried"][0]["remedy"]), ("healing", "party"))
        people = a["people"]
        self.assertEqual((people["total"], people["liked"][0]["name"], [p["name"] for p in people["disliked"]]), (3, "Alia", ["Stranger"]))
        self.assertEqual((a["ids"], a["clans"][0]["recruiter"], a["crafters"][0]["town"]), ({"Alia": ALIA, "Vera": VERA}, "Alia", "Giran"))
        self.assertEqual(a["trade"]["week"], {"sold": {"adena": 1700, "deals": 2}, "bought": {"adena": 400, "deals": 1}})
        self.assertEqual((a["trade"]["wishes"][0]["name"], a["trade"]["shelf"][0]["marks"], a["enchants"]), ("Wooden Breastplate", 2, {"raised": 4, "broken": 1}))
        self.get("/api/agents/one/99", 404)
        self.get("/api/agents/other/1", 404)

    def test_an_agent_without_anything_has_a_page_too(self):
        a = self.get("/api/agents/one/2")
        self.assertEqual((a["missing"], a["plan"], a["needs"], a["people"]["total"]), ([], None, [], 0))

    def test_a_table_it_may_not_read_is_a_missing_part(self):
        with DB.connect() as c, c.cursor() as cursor:
            cursor.execute("REVOKE SELECT ON aden_agents.relation FROM 'aden_site'@'localhost'")
            self.addCleanup(self._grant)
        a = self.get("/api/agents/one/1")
        self.assertEqual((a["missing"], a["plan"]["tonight"]), (["people"], "growth"))

    @staticmethod
    def _grant():
        with DB.connect() as c, c.cursor() as cursor:
            cursor.execute("GRANT SELECT ON aden_agents.relation TO 'aden_site'@'localhost'")

    def test_talks_and_journal(self):
        self.assertEqual([(p["name"], p["lines"]) for p in self.get("/api/agents/one/1/partners")], [("Alia", 3)])
        talk = self.get("/api/agents/one/1/talk")
        self.assertEqual([(r["text"], r["mine"]) for r in talk], [("так", True), ("йдеш у паті?", False), ("привіт", False)])
        older = self.get(f"/api/agents/one/1/talk?person=1&before={talk[1]['at']}")
        self.assertEqual([r["text"] for r in older], ["йдеш у паті?", "привіт"])
        self.assertEqual(self.get("/api/agents/one/1/talk?person=2"), [])
        self.get("/api/agents/one/1/talk?before=nan", 422)
        said = self.get("/api/agents/one/1/journal")
        self.assertEqual({r["kind"] for r in said}, {"quest", "enchant"})
        self.assertEqual(next(r["thing"]["name"] for r in said if r["kind"] == "enchant"), "Short Sword")
        self.assertEqual([r["reason"] for r in self.get("/api/agents/one/1/journal?failed=true")], ["no path"])

    def test_what_happens_to_all(self):
        rows = self.get("/api/events/one")["rows"]
        self.assertEqual(sorted(r["kind"] for r in rows), ["clan_joined", "death", "death", "death", "enchant", "level", "raid", "raid"])
        self.assertEqual((rows[0]["name"], rows[0]["char_id"], rows[0]["agent"]), ("Bor", BOR, "aden001"))
        deal = self.get("/api/events/one?kind=deal")["rows"]
        self.assertEqual([(d["thing"]["name"], d["person_id"]) for d in deal], [("Short Sword", who) for who in (BOR, VERA, ALIA)])  # not what a shop of the game sold
        self.assertEqual(self.get("/api/events/one?before=1000")["rows"], [])

    def test_who_needs_a_look(self):
        said = self.get("/api/attention/one")
        self.assertEqual((said["missing"], said["runs"]), ([], 1))
        self.assertEqual([(r["name"], r["n"]) for r in said["deaths"]], [("Bor", 3)])
        self.assertEqual([(r["kind"], r["reason"], r["n"]) for r in said["failing"]], [("quest", "no path", 7)])
        self.assertEqual([(r["name"], r["n"], r["runs"]) for r in said["fallen"]], [("Vera", 1, 0)])
        self.assertEqual((said["silent"], said["still"]), ([], []))

    def test_who_is_lost_when_all_are_stopped_did_not_fall(self):
        players, now = self.site.players["one"], time.time()
        players.db.stops = lambda _hours: [now - 1] * 19
        self.assertEqual(len(players._fallen()), 1)
        players.db.stops = lambda _hours: [now - 1] * 20
        self.assertEqual(players._fallen(), [])
        fallen = players.db.fallen
        players.db.fallen = lambda hours: [{**r, "runs": 1} for r in fallen(hours)]  # started again since
        self.assertEqual(players._fallen(), [])

    def test_who_has_just_been_started_is_not_silent(self):
        players = self.site.players["one"]
        for a in players.world.roster().values():
            a["seen"] = time.time() - 9000
        self.assertEqual(self.get("/api/attention/one")["silent"], [])
        players.db.began = lambda _characters: {}
        players.world.cache._kept.pop("attention")
        self.assertEqual([r["name"] for r in self.get("/api/attention/one")["silent"]], ["Bor"])

    def test_work_for_a_client_is_named_by_its_recipe(self):
        rows = self.site.players["one"]._told([{"kind": "craft", "data": {"recipe": 5}}, {"kind": "craft", "data": {"recipe": "odd", "product": None}}])
        deal = self.site.players["one"]._told([{"kind": "deal", "data": {"give": {"1": 2}, "take": {"57": 500}}}])[0]["data"]
        self.assertEqual([(t["name"], t["count"]) for t in deal["give"] + deal["take"]], [("Short Sword", 2), ("Adena", 500)])
        self.assertEqual((rows[0]["thing"]["name"], "thing" in rows[1]), ("Short Sword", False))

    def test_nothing_secret_leaves_the_site(self):
        for path in (f"/api/characters/one/{BOR}", "/api/agents/one/1", "/api/events/one", "/api/attention/one", "/api/online/one", "/api/search?q=aden"):
            text = json.dumps(self.get(path)).lower()
            for word in ("password", "secret", "email", "lastip", "192.168"):
                self.assertNotIn(word, text)

    # -- search ------------------------------------------------------------------------------------------------------------

    def test_search(self):
        def found(text):
            return [r["name"] for r in self.http.get("/api/search", params={"q": text}).json()["characters"]]
        self.assertEqual(found("bo"), ["Bor"])
        self.assertEqual(found(str(ALIA)), ["Alia"])
        self.assertEqual(found("268600001"), ["Bor"])  # the number of its sword
        self.assertEqual(found("aden00"), ["Bor", "Vera"])
        self.assertEqual(found("_100%"), ["Alia"])
        self.assertEqual(found("%%"), [])
        self.assertEqual(found("carl"), ["Carl"])
        self.assertEqual(found("' OR 1=1 -- "), [])
        self.assertEqual(self.get("/api/search?q=lion")["clans"][0]["id"], CLAN)

    # -- status and curves -------------------------------------------------------------------------------------------------

    def test_status_and_curves(self):
        board = self.site.board.look()
        self.assertEqual(self.get("/api/status")["servers"][0]["counts"], {"online": 3, "agent": 1, "player": 1, "rl": 0, "offline_shop": 1})
        self.assertEqual((board["login"]["up"], board["servers"][0]["up"], board["servers"][0]["characters"]), (False, True, 4))
        self.assertEqual(board["agents"]["hosts"][0]["runs"], 1)
        now = 1_800_000_000
        for minute in range(3):
            self.site.sampler.take(now + minute * 60)
        curve = self.site.sampler.curve("one", 1, now + 180)
        self.assertEqual((len(curve["rows"]), curve["rows"][0][1:]), (3, (3.0, 1.0, 1.0, 0.0, 1.0)))

    def test_without_probes_nothing_is_claimed(self):
        w = self.site.worlds["one"]
        w.config = dataclasses.replace(w.config, probes=())
        w.feed.url, self.site.board.login = "", ()
        board = self.site.board.look()
        self.assertEqual((board["login"]["up"], board["servers"][0]["up"]), (None, None))
        self.site.sampler.take(time.time())
        self.assertEqual(self.site.sampler.curve("one", 1)["rows"][0][1], 3.0)

    def test_a_connection_the_database_closed_is_opened_anew(self):
        db = ReadDb(DB.folder / "site.cnf", "l2jdb", size=1)
        number = db.row("SELECT CONNECTION_ID() AS n")["n"]
        with DB.connect() as c, c.cursor() as cursor:
            cursor.execute("KILL %s", [number])
        self.assertNotEqual(db.row("SELECT CONNECTION_ID() AS n")["n"], number)

    def test_a_dead_database_is_said(self):
        for w in self.site.worlds.values():
            w.game.db = ReadDb(None, "l2jdb", unix_socket="/nowhere", user="x")
        self.get("/api/online/one", 503)
        server = self.site.board.look()["servers"][0]
        self.assertEqual((server["database"]["up"], server["counts"]), (False, None))
        self.site.sampler.take(time.time())
        self.assertEqual(self.site.sampler.curve("one", 1)["rows"], [])
        self.assertEqual(self.get("/api/search?q=bor")["missing"], ["one"])

    # -- the map -----------------------------------------------------------------------------------------------------------

    def test_the_map(self):
        said = self.get("/api/map/one")
        rows = {r[1]: r for r in said["rows"]}
        self.assertEqual((rows["Bor"][0], rows["Bor"][2], rows["Vera"][2], rows["Alia"][7]), (BOR, "agent", "offline_shop", CLAN))
        self.assertEqual((said["clans"], said["feed"]), ({str(CLAN): ["Lions", 7]}, "away"))
        self.assertEqual([(d["x"], d["y"], d["by"]) for d in self.get("/api/map/one/deaths")], [(-42000, 122000, "Gremlin")] * 3)
        places = self.get("/api/map/one/places")
        self.assertEqual((places["towns"][0][0], places["grounds"][0][0], places["tiles"]), ("Giran", "Ruins of Agony", None))
        for path in ("/api/map/other", "/tiles/0/0/0.png", "/tiles/..%2F0/0/0.png"):
            self.assertIn(self.http.get(path).status_code, (404, 422), path)
        (self.folder / "data/tiles/3/1").mkdir(parents=True)
        (self.folder / "data/tiles/3/1/2.png").write_bytes(b"tile")
        (self.folder / "data/tiles/meta.json").write_text('{"origin": [15, 10], "zoom_max": 6}')
        self.assertEqual(self.http.get("/tiles/3/1/2.png").content, b"tile")
        self.assertEqual(self.get("/api/map/one/places")["tiles"], {"origin": [15, 10], "zoom": 6})

    def test_the_way_of_a_character(self):
        atlas = self.site.atlases["one"]
        for x in (0, 300, 600, 600, 600, 90000):
            self.live(player(BOR, "Bor", x=-42000 + x))
            atlas.look()
        parts = self.get(f"/api/map/one/track/{BOR}")["parts"]
        self.assertEqual([[p[1] + 42000 for p in part] for part in parts], [[0, 300, 600, 600], [90000]])
        self.assertEqual(self.get("/api/map/one/track/1")["parts"], [])

    # -- pictures and pages ------------------------------------------------------------------------------------------------

    def test_pictures_and_pages(self):
        self.assertEqual(self.http.get("/icons/etc_adena_i00.png").content, b"png")
        for bad in ("/icons/none.png", "/icons/..%2F..%2Fsecret.png", "/crests/one/7.png", "/api/nothing"):
            self.assertEqual(self.http.get(bad).status_code, 404, bad)
        self.assertEqual(self.http.post("/api/status").status_code, 405)

    def test_a_crest(self):
        from PIL import Image
        raw = io.BytesIO()
        Image.new("RGBA", (16, 16), "red").save(raw, "DDS", pixel_format="DXT1")
        DB.put("l2jdb.crests", crest_id=8, data=raw.getvalue(), type=1)
        answer = self.http.get("/crests/one/8.png")
        self.assertEqual(Image.open(io.BytesIO(answer.content)).size, (16, 16))

    def test_the_user_can_only_read(self):
        db = self.site.worlds["one"].game.db
        for sql in ("DELETE FROM characters", "SELECT password_enc FROM aden_agents.account"):
            with self.assertRaises(Exception):
                db.rows(sql)
        self.assertEqual(len(db.rows("SELECT charId FROM characters")), 4)

    # -- clans, parties, the market and the world --------------------------------------------------------------------------------

    def test_clans_and_one_of_them(self):
        lions, wolves = self.get("/api/clans/one")
        self.assertEqual((lions["name"], lions["castle"], lions["hall"], lions["war"], lions["online"], lions["leader"]["name"]), ("Lions", "Giran", "Moonstone Hall", True, 2, "Alia"))
        self.assertEqual((wolves["name"], wolves["members"], wolves["war"]), ("Wolves", 0, True))
        page = self.get(f"/api/clans/one/{CLAN}")
        self.assertEqual([(u["unit"], [m["name"] for m in u["members"]]) for u in page["units"]], [("Основний склад", ["Alia"]), ("Академія", ["Bor"])])
        self.assertEqual((page["units"][0]["members"][0]["leader"], page["wars"][0]["name"], page["wars"][0]["ours"], page["wars"][0]["theirs"]), (True, "Wolves", True, False))
        self.assertEqual((page["skills"][0]["name"], page["warehouse"][0]["count"], page["history"][0]["name"]), ("Power Strike", 500, "Bor"))
        self.get("/api/clans/one/5", 404)

    def test_parties_are_known_from_the_live_picture_alone(self):
        self.assertEqual(self.get("/api/parties/one"), {"known": False, "rows": [], "alone": 0})
        self.live(player(ALIA, "Alia", partyId=ALIA, level=30), player(BOR, "Bor", partyId=ALIA, x=-41000), player(VERA, "Vera", offline=True, store="sell"), player(CARL, "Carl"))
        self.site.worlds["one"].feed.detail = lambda number: {"party": {"loot": "RANDOM"}}
        self.assertIsNone(self.get("/api/parties/one")["rows"][0]["loot"])  # asked for meanwhile
        self.site.worlds["one"].cache._workers.shutdown()
        answer = self.get("/api/parties/one")
        self.assertEqual((answer["known"], answer["alone"], len(answer["rows"])), (True, 1, 1))
        party = answer["rows"][0]
        self.assertEqual(([m["name"] for m in party["members"]], party["levels"], party["spread"], party["loot"]), (["Alia", "Bor"], [21, 30], 1000, "RANDOM"))

    def test_market_lists_offline_and_open_stores(self):
        self.live(player(VERA, "Vera", offline=True, store="sell"), player(BOR, "Bor", store="buy"), player(CARL, "Carl", store="craft"))
        goods = {BOR: {"kind": "buy", "title": "Куплю", "goods": [[1060, 0, 50, 45]]}}
        self.site.worlds["one"].feed.detail = lambda number: {"store": goods[number]} if number in goods else None
        self.assertEqual(self.get("/api/market/one")["silent"], 2)
        cache = self.site.worlds["one"].cache
        cache._workers.shutdown()
        cache._kept.pop("market")
        cache.soon = lambda key, _seconds, _make: cache._kept[key][1]
        answer = self.get("/api/market/one")
        self.assertEqual([(o["name"], o["kind"], o["price"], o["enchant"], o["who"]["name"]) for o in answer["rows"]],
                         [("Lesser Healing Potion", "buy", 45, 0, "Bor"), ("Short Sword", "sell", 5000, 3, "Vera")])
        self.assertEqual((answer["stores"], answer["silent"], answer["all"]), (3, 1, 2))
        self.assertEqual([o["name"] for o in self.get("/api/market/one?q=sword&kind=sell")["rows"]], ["Short Sword"])
        self.assertEqual(self.get("/api/market/one?q=sword&kind=buy")["total"], 0)

    def test_a_thing_its_owners_and_its_price(self):
        page = self.get("/api/items/one/1")
        self.assertEqual({o["who"]["name"]: (o["count"], o["enchant"]) for o in page["owners"]}, {"Bor": (2, 4), "Vera": (1, 3)})
        self.assertEqual((page["holders"], page["amount"], [o["who"]["name"] for o in page["sell"]]), (2, 3, ["Vera"]))
        self.assertEqual(sorted((d["name"], d["side"], d["price"]) for d in page["deals"]), [("Bor", "sold", 500), ("Bor", "sold", 700)])  # both wrote one of them down
        self.assertEqual({k: page["days"][0][k] for k in ("deals", "count", "low", "middle", "high")}, {"deals": 2, "count": 3, "low": 500, "middle": 600, "high": 700})
        potion = self.get("/api/items/one/1060")
        self.assertEqual((potion["npc"], [o.get("clan", {}).get("name") for o in potion["owners"]]), ({"bought": {"count": 10, "adena": 400}}, ["Lions", None]))
        self.get("/api/items/one/999999", 404)

    def test_a_quest_and_who_is_on_it(self):
        page = self.get("/api/quests/one/1")
        self.assertEqual((page["active"], page["done"], [(r["name"], r["step"], r["title"]) for r in page["rows"]]), (1, 0, [("Bor", 2, "Carry")]))
        self.assertEqual([s["people"] for s in page["steps"]], [0, 1])
        self.assertEqual(self.get("/api/quests/one/2")["done"], 1)
        self.get("/api/quests/one/77", 404)

    def test_the_world(self):
        realm = self.get("/api/realm/one")
        bosses = {b["name"]: b for b in realm["bosses"]}
        self.assertEqual([bosses[n]["state"] for n in ("Greyclaw Kutus", "Turek Mercenary Captain", "Queen Ant")], ["dead", "alive", "dead"])
        self.assertEqual(sorted(bosses["Greyclaw Kutus"]["won"]["who"]), ["Bor", "Vera"])
        signs = realm["signs"]
        self.assertEqual((signs["period"], signs["sides"]["dawn"]["score"], signs["sides"]["dusk"]["score"], signs["sides"]["dawn"]["people"]), (3, 435, 125, 1))
        self.assertEqual([s["owner"] for s in signs["seals"]], ["dawn", None, None])
        castles = {c["name"]: c for c in realm["castles"]}
        self.assertEqual((castles["Giran"]["owner"]["name"], castles["Gludio"]["clans"][0]["name"], castles["Gludio"]["clans"][0]["side"]), ("Lions", "Wolves", "attacker"))
        self.assertEqual(next(h for h in realm["halls"] if h["id"] == 22)["owner"]["name"], "Lions")
        olympiad = realm["olympiad"]
        self.assertEqual((olympiad["heroes"][0]["name"], olympiad["nobles"][0]["points"], olympiad["fights"][0]["two"]["name"]), ("Alia", 25, "Carl"))
        self.assertEqual((realm["cursed"][0]["who"]["name"], realm["cursed"][0]["kills"]), ("Carl", 5))

    def test_search_knows_things_quests_and_places(self):
        self.assertEqual([t["item"] for t in self.get("/api/search?q=sword")["things"]], [1])
        self.assertEqual([q["quest"] for q in self.get("/api/search?q=letters")["quests"]], [1])
        self.assertEqual([p["name"] for p in self.get("/api/search?q=ruins")["places"]], ["Ruins of Agony"])
        self.live(player(ALIA, "Alia", x=83000, y=148000), player(BOR, "Bor"))
        self.assertEqual([r["name"] for r in self.get("/api/online/one?near=83400,148000,2000")["rows"]], ["Alia"])
        self.assertEqual(self.get("/api/online/one?near=0,0,10")["total"], 0)


if __name__ == "__main__":
    unittest.main()

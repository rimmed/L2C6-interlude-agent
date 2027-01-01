"""
The clan's quest for its fifth level, Pursuit of Clan Ambition (:mod:`l2_agent.clan.ambition`): the plan by condition
and bag, the leader's way through it against a small copy of the server's script, and the call for company.

    python -m unittest tests.test_clan_ambition
"""

import random
import tempfile
import math
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent.clan import ambition as A
from l2_agent.clan.ambition import ClanAmbition, plan
from l2_agent.clan.memory import ClanMemory
from l2_agent.clan.recruit import Recruiter, read_need, read_quest
from l2_agent.knowledge import Point
from l2_agent.society.clan_talk import ClanTalk
from l2_agent.society.party_finder import Say
from l2_agent.store import file_record
from l2_client import packets
from tests.test_clan_proof import LOYAL, persona

NOW = 1.7e9
ITEMS = [A.MIST_EGG, A.BLITZ_EGG, A.DRAKE_EGG, A.THUNDER_EGG, A.BROOCH, A.CRYSTAL, A.POWER_STONE, A.KEY, A.SCEPTER]


class Server:
    """The session, the runner, the hunter and the road of the leader, with the script's rules behind them."""

    def __init__(self):
        self.char = SimpleNamespace(level=62, name="Aldric")
        self.clan = SimpleNamespace(leader="Aldric")
        self.quests: dict[int, int] = {}
        self.items: dict[int, int] = {}
        self.npcs: dict[int, SimpleNamespace] = {}
        self.players, self.player_info = {}, {}
        self.world = SimpleNamespace(dead=False)
        self.position = (0, 0, 0)
        self.talks: list[int] = []
        self.given: set[int] = set()
        #: wyrms that despawn before the leader has them
        self.lost = 0
        self.takes = 0
        self.knowledge = SimpleNamespace(npc_name=str, spawn_points=lambda m, area=None: [Point(10, 10, 0)],
                                         nearest_spawn=lambda npc, x, y, area=None: Point(10, 10, 0))
        self.book = SimpleNamespace(facts=lambda quest: SimpleQuest(quest, list(ITEMS), []))
        self.area = self.scope = None

    # the session
    def item_count(self, item):
        return self.items.get(item, 0)

    def give(self, item, count):
        self.items[item] = self.items.get(item, 0) + count

    def wait_until(self, predicate, timeout, step=0.1):
        return bool(predicate())

    def idle(self, seconds):
        pass

    def distance(self, x, y):
        return 1e6

    def send(self, packet):
        assert packet == packets.build_quest_abort(A.QUEST)
        self.quests, self.items, self.given = {}, {}, set()

    # the road
    def go_to_npc(self, npc):
        return True

    def walk(self, place, arrive=0, interrupt=None, timeout=0):
        return self.reach(place, arrive, interrupt)

    def reach(self, place, arrive=0, interrupt=None):
        if self.quests.get(A.QUEST) == 10 and self.item_count(A.KEY) >= 6:
            self.appear(A.GRAVEKEEPER)
        return True

    # the runner
    def refresh(self):
        return self.quests

    def appear(self, npc_id, count=1):
        for _ in range(count):
            self.npcs[len(self.npcs) + 1000 + self.takes * 100] = SimpleNamespace(npc_id=npc_id, dead=False)
            self.takes += 1

    def advance(self, npc, facts, prefer=()):
        self.talks.append(npc)
        cond, events = self.quests.get(A.QUEST), set(prefer)
        moves = {(None, A.GUSTAF, "30760-08.htm"): 1, (1, A.MARTIEN, "30645-03.htm"): 2, (3, A.GUSTAF, "30760-12.htm"): 4,
                 (4, A.BALTHAZAR, "30764-03.htm"): 5, (6, A.GUSTAF, "30760-16.htm"): 7,
                 (7, A.RODEMAI, "30868-04.htm"): 8, (8, A.CLEO, "30766-04.htm"): 9, (9, A.RODEMAI, "30868-06a.htm"): 10,
                 (11, A.RODEMAI, "30868-10.htm"): 12}
        for (at, who, event), to in moves.items():
            if (cond, npc) == (at, who) and event in events:
                self.quests[A.QUEST] = to
                return
        if cond == 2 and npc not in self.given:
            self.given.add(npc)
            if npc == A.KURTZ:
                self.give(A.MIST_EGG, 6), self.give(A.BROOCH, 1)
            elif npc in (A.LUTZ, A.FRITZ):
                self.give(A.MIST_EGG, 4 if npc == A.LUTZ else 0), self.give(A.BLITZ_EGG, 3)
                self.appear(A.BLITZ_WYRM, 2 - self.lost)
                self.lost = 0
        if cond == 2 and npc == A.MARTIEN and all(self.item_count(i) >= 10 for i in ITEMS[:4]):
            self.quests[A.QUEST] = 3
        if cond == 5 and npc == A.BALTHAZAR and self.item_count(A.CRYSTAL) >= 10 and self.item_count(A.POWER_STONE) >= 10:
            self.quests[A.QUEST] = 6
        if cond == 10 and npc == A.COFFER and self.item_count(A.KEY) >= 6 and "Open" in events:
            self.quests[A.QUEST] = 11
            self.give(A.SCEPTER, 1)
        if cond == 12 and npc == A.GUSTAF and "30760-20.htm" in events:
            self.quests.pop(A.QUEST)
            self.give(A.SEAL, 1)

    def hunt_spread(self, facts, until, timeout, wanted=None, fullest=False):
        for _ in range(200):
            if until():
                break
            for item, monsters in (*A.DRAGONS.givers, *A.GIANTS.givers, *A.GUARDS.givers):
                if set(monsters) & wanted() & set(facts.kill_npcs):
                    self.give(item, 1)
        return "done"

    # the hunter
    def hunt(self, home, until, monsters, timeout, max_deaths=3):
        for oid, npc in list(self.npcs.items()):
            if npc.npc_id in monsters:
                del self.npcs[oid]
                if npc.npc_id == A.BLITZ_WYRM:
                    self.give(A.BLITZ_EGG, 1)
                elif npc.npc_id == A.GRAVEKEEPER:
                    self.appear(A.COFFER)


class SimpleQuest:
    """The runner's facts of the quest (a dataclass there)."""

    def __new__(cls, quest, items, kills):
        from l2_agent.quests import QuestFacts
        return QuestFacts(quest, "Pursuit of Clan Ambition!", "Q00503_PursuitOfClanAmbition", [], [], kills, items, 1,
                          False, [])


class LeaderTest(unittest.TestCase):
    """The leader's side."""

    def play(self, server: Server, steps: int = 40) -> ClanAmbition:
        quest = ClanAmbition(server, server, server, server)

        def with_party(part) -> bool:
            """The clan's party (tests.test_clan_muster) has killed what gives the things; the gravekeeper is the leader's."""
            step = quest.step()
            for item, _ in getattr(step, "givers", ()):
                server.items[item] = step.count
            return isinstance(step, A.Keeper)

        quest._with_party = with_party
        for _ in range(steps):
            if quest.stage() == A.DONE:
                break
            self.assertTrue(quest.lead(), (quest.refusal, server.quests, server.items))
        return quest

    def test_the_whole_quest(self):
        server = Server()
        quest = ClanAmbition(server, server, server, server)
        self.assertEqual(quest.stage(), A.START)
        self.assertTrue(quest.may_start())
        self.play(server)
        self.assertEqual(server.items[A.SEAL], 1)
        self.assertLess(server.talks.index(A.KURTZ), server.talks.index(A.LUTZ))
        self.assertLess(server.talks.index(A.LUTZ), server.talks.index(A.FRITZ))

    def test_a_lost_wyrm_starts_the_quest_anew(self):
        """Ten eggs of the blitz wyrm are all there are: with one lost the quest is taken again."""
        server = Server()
        server.lost = 1
        self.play(server, 60)
        self.assertEqual(server.items[A.SEAL], 1)
        self.assertEqual(server.talks.count(A.KURTZ), 2)

    def test_stages_name_the_company_it_wants(self):
        server = Server()
        quest = ClanAmbition(server, server, server, server)
        server.quests[A.QUEST], server.items = 2, {}
        self.assertEqual(quest.stage(), A.TALK)  # to Kurtz
        server.items = {A.MIST_EGG: 6}  # to Lutz, through the drakes: the company is called before the way
        self.assertEqual(quest.stage(), A.WYRMS_PART)
        server.items = {A.MIST_EGG: 10, A.BLITZ_EGG: 3}
        self.assertEqual(quest.stage(), A.WYRMS_PART)
        server.items[A.BLITZ_EGG] = 10
        self.assertEqual(quest.stage(), A.EGGS_PART)
        self.assertEqual(plan(2, lambda i: 10).npc_id, A.MARTIEN)
        server.quests[A.QUEST] = 5
        self.assertEqual(quest.stage(), A.GIANTS_PART)
        server.quests[A.QUEST] = 10
        self.assertEqual(quest.stage(), A.GRAVES_PART)
        self.assertEqual(quest.brief(True)["have"], {str(A.KEY): 0})
        server.quests[A.QUEST] = 7
        self.assertEqual(quest.stage(), A.TALK)

    def test_only_what_is_short_is_hunted(self):
        self.assertEqual(A.DRAGONS.wanted({A.DRAKE_EGG: 10}.get and (lambda i: 10 if i == A.DRAKE_EGG else 0)),
                         {20243, 20282})
        self.assertIn(A.KEYMASTER, A.GUARDS.wanted(lambda i: 0))


class CompanyTest(unittest.TestCase):
    """The leader calls the clan along, a member comes and hunts beside it."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def talk(self, name: str) -> ClanTalk:
        talk = ClanTalk(persona(**LOYAL), random.Random(1), ClanMemory(name, file_record(self.folder / f"{name}.json")))
        talk.persona_name = name
        return talk

    @staticmethod
    def status(name, me, level=60, at=NOW) -> dict:
        clan = {"id": 7, "name": "Wolves", "leader": "Aldric", "level": 4, "reputation": 0, "members": 3, "online": 3,
                "ally": ""}
        return {"name": name, "level": level, "class_id": 0, "time": at, "clan": clan, "position": [0, 0, 0],
                "clan_self": {"can_join": True, **me}, "players": []}

    def test_every_call_is_read_as_its_part(self):
        for part, lines in Recruiter.Q_HUNT.items():
            for line in lines:
                self.assertEqual(read_quest(line), {"part": part}, line)
                self.assertIsNone(read_need(line), line)
        for line in (*Recruiter.Q_COMING, *Recruiter.LEVEL_UP):
            self.assertIsNone(read_quest(line.format(level=5)), line)

    def test_the_call_and_who_comes(self):
        boss, mira, pip = self.talk("Aldric"), self.talk("Mira"), self.talk("Pip")
        me = {"leader": True, "may_invite": False, "room": 0, "members": [], "recruits": False,
              "quest": {"id": 503, "stage": A.EGGS_PART}}
        boss.told(self.status("Aldric", me))
        call = next(o for o in boss.step(NOW) if isinstance(o, Say))
        self.assertEqual([o for o in boss.step(NOW + 60) if isinstance(o, Say)], [])
        event = {"kind": "chat", "name": "Aldric", "channel": "clan", "text": call.text}
        mira.told(self.status("Mira", {"leader": False}))
        mira.rng.random = lambda: 0.0
        self.assertTrue(mira.event(event, NOW + 1))
        commands = [c for o in mira.step(NOW + 2) if isinstance(o, Say) for c in o.then]
        self.assertEqual(commands[0]["args"], {"quest": 503, "part": "eggs"})
        pip.told(self.status("Pip", {"leader": False}, level=40))
        self.assertFalse(pip.event(event, NOW + 1))

    def test_who_came_for_one_hunt_goes_along_to_the_next(self):
        """2026-12-27: the leader had gone on to the drakes, its company looked for it beside the wyrms."""
        mira = self.talk("Mira")
        event = {"kind": "chat", "name": "Aldric", "channel": "clan", "text": Recruiter.Q_HUNT[A.EGGS_PART][0]}
        mira.told(self.status("Mira", {"leader": False, "errand": {"quest": 503, "part": A.EGGS_PART}}))
        self.assertFalse(mira.event(event, NOW + 1))  # there already
        mira.told(self.status("Mira", {"leader": False, "errand": {"quest": 503, "part": A.WYRMS_PART}}))
        mira.rng.random = lambda: 1.0  # it has agreed once: not asked again
        self.assertTrue(mira.event(event, NOW + 1))
        self.assertEqual([c["args"] for c in mira.step(NOW + 2) if isinstance(c, dict) and c["kind"] == "clan_errand"],
                         [{"quest": 503, "part": A.EGGS_PART}])

    def test_a_member_hunts_beside_the_leader(self):
        server = Server()
        server.char.name = "Mira"
        quest = ClanAmbition(server, server, server, server)
        self.assertEqual(quest.errand("eggs"), "eggs")  # still on its way, maybe: looked for again
        self.assertIn("not found", quest.refusal)
        quest._missed = ("eggs", quest._missed[1] - A.LOOK_S - 1.0)
        self.assertEqual(quest.errand("eggs"), "")  # but not for ever
        server.players, server.player_info = {5: (100, 100)}, {5: {"name": "Aldric"}}
        homes = []

        def hunt(home, until, monsters, timeout, max_deaths):
            homes.append((home, monsters))
            server.players.clear()  # and it goes on

        server.hunt = hunt
        self.assertEqual((quest.errand("eggs"), quest.refusal), ("", ""))
        self.assertEqual(homes, [(Point(100, 100, 0), {20137, 20285, 20243, 20282})])
        # out of sight it is looked for again, not given up
        server.players, found = {5: (100, 100)}, []

        def to_leader(part, monsters=None):
            found.append(part)
            server.players = {5: (4000, 100)} if len(found) < 3 else {}
            return len(found) < 3

        quest._to_leader = to_leader
        self.assertEqual((quest.errand("eggs"), len(found), len(homes)), ("", 3, 3))
        del quest._to_leader
        quest.called_off = lambda: True  # the leader has called it to the giants meanwhile
        self.assertEqual((quest.errand("eggs"), len(homes)), ("eggs", 3))

    def test_a_member_goes_where_the_leader_said_it_hunts(self):
        server = Server()
        server.char.name = "Mira"
        quest = ClanAmbition(server, server, server, server)
        spawns = [Point(120000, 110000, -3000), Point(110000, 120000, -3500)]
        server.knowledge = SimpleNamespace(spawn_points=lambda m: spawns, nearest_spawn=lambda *a: None)
        went, hunted, places = [], [], [(110050, 120000)]

        def reach(place, arrive, interrupt=None):
            went.append(place)
            return True

        def hunt(home, monsters, timeout, max_deaths, until):
            hunted.append(home)
            self.assertFalse(until())
            if len(hunted) == 1:
                places[0] = (119900, 110000)  # it has gone on, and said so
                self.assertTrue(until())

        quest._reach, server.hunt, quest.place = reach, hunt, lambda: places[0]
        server.hunt = hunt
        quest._to_leader(A.EGGS_PART)
        self.assertEqual(went[:2], [spawns[1], spawns[0]])
        self.assertEqual(hunted, [spawns[1], spawns[0]])

    def test_the_leader_says_where_it_hunts(self):
        boss, mira = self.talk("Aldric"), self.talk("Mira")

        def says(ground, at) -> list:
            quest = {"id": 503, "stage": A.EGGS_PART, **({"ground": ground} if ground else {})}
            boss.told({**self.status("Aldric", {"leader": True, "quest": quest, "members": []}), "time": at})
            return [read_quest(o.text) for o in boss.step(at) if isinstance(o, Say)]

        self.assertEqual([q["part"] for q in says(None, NOW)], [A.EGGS_PART])
        self.assertEqual(says([114554, 109986], NOW + 10), [])  # not in one breath
        told = {"part": "here", "x": 114554, "y": 109986}
        self.assertEqual(says([114554, 109986], NOW + 70), [told])
        self.assertEqual(says([115000, 109986], NOW + 300), [])
        self.assertEqual(says([107669, 121140], NOW + 310), [{**told, "x": 107669, "y": 121140}])
        for text in Recruiter.Q_HERE:
            self.assertEqual(read_quest(text.format(x=114554, y=109986)), told)
        event = {"kind": "chat", "name": "Aldric", "channel": "clan", "text": Recruiter.Q_HERE[0].format(x=114554, y=109986)}
        mira.told(self.status("Mira", {"leader": False, "errand": {"quest": 503, "part": A.EGGS_PART}}))
        self.assertTrue(mira.event(event, NOW + 1))
        self.assertEqual([c["args"] for c in mira.step(NOW + 2) if isinstance(c, dict) and c["kind"] == "clan_errand"],
                         [{"quest": 503, "part": A.EGGS_PART, "x": 114554, "y": 109986, "monster": 0}])

    def test_a_fight_on_the_way_is_no_hunting_ground(self):
        server = Server()
        quest = ClanAmbition(server, server, server, server)
        quest.stage = lambda: A.GIANTS_PART
        server.knowledge = SimpleNamespace(spawn_points=lambda m: [Point(191930, 61646, -4892)])
        server.world = SimpleNamespace(home=(191000, 61000, -4900), dead=False)
        self.assertIsNone(quest.ground())  # not at the hunt yet
        quest._hunts = True
        self.assertEqual(quest.ground(), (191000, 61000))
        server.world.home = (148916, 21092, -2131)  # in Aden, after a death
        self.assertIsNone(quest.ground())

    def test_only_the_eggs_still_missing_are_hunted_for(self):
        """2026-12-28: with the drakes' eggs all there the members went on killing drakes."""
        boss, mira = self.talk("Aldric"), self.talk("Mira")
        quest = {"id": 503, "stage": A.EGGS_PART, "have": {str(A.DRAKE_EGG): 10, str(A.THUNDER_EGG): 6}, "ground": [114554, 109986]}
        boss.told({**self.status("Aldric", {"leader": True, "quest": quest, "members": []}), "time": NOW})
        boss.step(NOW)
        boss.told({**self.status("Aldric", {"leader": True, "quest": quest, "members": []}), "time": NOW + 70})
        line, = [o for o in boss.step(NOW + 70) if isinstance(o, Say)]
        self.assertEqual(read_quest(line.text), {"part": "here", "x": 114554, "y": 109986, "monster": 20243})
        for text in Recruiter.Q_HERE_ONLY:
            self.assertEqual(read_quest(text.format(x=1500, y=-20000, monster="Drake"))["monster"], 20137)
        mira.told(self.status("Mira", {"leader": False, "errand": {"quest": 503, "part": A.EGGS_PART}}))
        mira.event({"kind": "chat", "name": "Aldric", "channel": "clan", "text": line.text}, NOW + 71)
        args, = [c["args"] for c in mira.step(NOW + 72) if isinstance(c, dict) and c["kind"] == "clan_errand"]
        self.assertEqual(args["monster"], 20243)
        self.assertEqual(A.monsters_of(A.EGGS_PART, 20243), {20243, 20282})
        self.assertEqual(A.monsters_of(A.EGGS_PART), A.PART_MONSTERS[A.EGGS_PART])
        self.assertEqual(A.monsters_of(A.GIANTS_PART, 20243), A.PART_MONSTERS[A.GIANTS_PART])
        self.assertEqual(A.still_needed(A.EGGS_PART, {}), 0)

    def test_the_gravekeeper_in_sight_is_walked_up_to(self):
        """2026-12-27: seen 2200 away in its hall, and the leader hunted round the place where it had seen it."""
        server = Server()
        server.position = (172200, 18400, 0)
        server.distance = lambda x, y: math.hypot(server.position[0] - x, server.position[1] - y)
        server.npcs[1] = SimpleNamespace(npc_id=A.GRAVEKEEPER, dead=False, x=170000, y=18000, z=0)
        homes = []

        def reach(place, arrive=0, interrupt=None):
            if not interrupt():
                server.position = (place.x, place.y, place.z)
            return True

        def hunt(home, monsters, timeout, max_deaths, until):
            homes.append(home)
            server.npcs = {2: SimpleNamespace(npc_id=A.COFFER, dead=False, x=home.x, y=home.y, z=0)}

        server.reach, server.hunt = reach, hunt
        ClanAmbition(server, server, server, server)._keeper(None)
        self.assertEqual((homes, server.talks), ([Point(170000, 18000, 0)], [A.COFFER]))

    def test_the_dragon_valley_is_entered_by_its_gate(self):
        """2026-12-27: Hardin's Academy is the gatekeeper nearest to Lutz, and has no way to it."""
        server = Server()
        went = []
        def go(how):
            def to(place, arrive=0, interrupt=None, timeout=0):
                went.append((how, place))
                server.position = (place.x, place.y, place.z)
                return True
            return to

        server.reach, server.walk = go("reach"), go("walk")
        server.distance = lambda x, y: math.hypot(server.position[0] - x, server.position[1] - y)
        lutz, giants = Point(112268, 112761, -2784), Point(184000, 20000, 0)
        server.position = (105846, 109762, -3195)  # the academy
        quest = ClanAmbition(server, server, server, server)
        self.assertTrue(quest._reach(lutz, 600))
        self.assertEqual(went, [("reach", A.VALLEY_GATE), ("walk", lutz)])
        self.assertTrue(quest._reach(giants, 600))  # elsewhere: the usual way
        self.assertEqual(went[2:], [("reach", giants)])

    def test_camps(self):
        spots = [Point(0, 0, 0), Point(500, 0, 0), Point(600, 100, 0), Point(20000, 0, 0)]
        self.assertEqual([p.x > 10000 for p in A.camps(spots)], [False, True])
        scattered = [Point(x, 0, 0) for x in range(0, 24000, 3000)]
        self.assertEqual(len(A.camps(scattered)), 8)  # each may be the leader's
        self.assertEqual([p.x for p in A.tour([Point(9000, 0, 0), Point(0, 0, 0), Point(5000, 0, 0)], 1000, 0)], [0, 5000, 9000])


if __name__ == "__main__":
    unittest.main()

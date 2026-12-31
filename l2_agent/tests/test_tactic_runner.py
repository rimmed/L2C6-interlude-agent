"""
Tactics carried out by a party (``l2_agent/tactics``: runner, accord, maneuvers) on a drawn floor: a room from x = 0 on,
the corridor before it.

Run from ``l2_agent/``: ``python -m unittest tests.test_tactic_runner``.
"""

import struct
import time
import unittest
from dataclasses import replace
from types import SimpleNamespace

from l2_agent.knowledge import Point
from l2_agent.mind.healer import HEAL, HealerPlay
from l2_agent.mind.party_play import PartyPlay
from l2_agent.mind.tuning import DEFAULTS
from l2_agent.rooms.comfort import BETWEEN_S, Comfort, Member, Verdict
from l2_agent.rooms.keeper import MOVE_ON, NOTICE_S, WITHDRAW, WORDS, Order, RoomKeeper
from l2_agent.rooms.map import Room, SafeSpot
from l2_agent.rooms.table import Spawn
from l2_agent.tactics.accord import heard, told
from l2_agent.tactics.director import Choice, TacticDirector
from l2_agent.tactics.facts.party import PartyProfile, Seat
from l2_agent.tactics.facts.place import Place
from l2_agent.tactics.facts.situation import Situation
from l2_agent.tactics.forecast import Rating, TacticForecast
from l2_agent.tactics.maneuvers.lure import Lure
from l2_agent.tactics.tactic import Amount, Pull, Tactic
from l2_agent.session import Session as GameSession
from l2_agent.testing.books import books, books_for_module
from l2_agent.testing.tactic_table import places
from l2_client import packets
from tests.test_party_play import FakeFighter, FakeSession, attack

TANK, DANCER, CRYER = 31, 32, 33
CLASSES = {TANK: 33, DANCER: 34, CRYER: 52}
NAMES = {TANK: "Tank", DANCER: "Dancer", CRYER: "Cryer"}
with books():
    KINDS = [m for m, _ in places()["Кімната на 4"][0].mobs]
WILD, CALM = (next(m for m in KINDS if bool(m.aggro) == wild) for wild in (True, False))
HP = {TANK: 3200, DANCER: 2600, CRYER: 2400}
SPOT = Point(-600, 0, -5000)


def setUpModule():
    books_for_module()


class Floor:
    """What the keeper asks of a map: one room, one place in the corridor."""

    def __init__(self):
        outline = ((0, -500), (1500, -500), (1500, 500), (0, 500))
        self.room = Room(1, Point(750, 0, -5000), 1.5e6, (Spawn(outline, -5000, ((WILD.npc_id, 2), (CALM.npc_id, 2)), (140, 40)),))
        self.rooms = {1: self.room}
        self.dungeon = SimpleNamespace(name="floor", inside=Point(-2000, 0, -5000))

    def room_of(self, x, y):
        return self.room if x >= 0 else None

    def ways(self, start):
        return {1: 100.0}

    def safe_spots(self, start, empty=frozenset(), avoid=(), wild=()):
        return [SafeSpot(SPOT, abs(start.x - SPOT.x) + 0.0, "passage")]

    def routes(self, here, reach):
        return {1: (100.0, frozenset())}


class RunnerCase(unittest.TestCase):
    def make(self, me=TANK, at=(-600, 0), tactics=1.0, wild=((700, 0), (1000, 300)), calm=((900, -300), (1300, 0))):
        """The party of the log 20004 before a room; ``me``: the character that plays here."""
        s = FakeSession()
        s.position = (*at, -5000)
        s.char.object_id, s.char.class_id, s.char.level = me, CLASSES[me], 48
        s.char.max_hp = s.char.cur_hp = HP[me]
        s.party.members = {o: {"name": NAMES[o], "class_id": c, "level": 48, "pos": (-600, 0, -5000), "cur_hp": HP[o],
                               "max_hp": HP[o], "cur_mp": 700, "max_mp": 700} for o, c in CLASSES.items() if o != me}
        s.party.leader_id = CRYER
        s.players = {o: (-600, 0) for o in s.party.members}
        s.chat, s.listeners = [], []
        s.items_of = lambda *a: []
        for i, (kind, spots) in enumerate(((WILD, wild), (CALM, calm))):
            for j, (x, y) in enumerate(spots):
                oid = 100 + 10 * i + j
                s.mob(oid, x, y, name=kind.name)
                s.npcs[oid].npc_id = s.char.radar.entries[oid]["npc_id"] = kind.npc_id
        fighter = FakeFighter(s)
        keeper = RoomKeeper(s, fighter.approach)
        keeper.map = Floor()
        keeper._find_map = lambda: keeper.map
        keeper._map_at = time.time()
        keeper.watch = SimpleNamespace(see=lambda *a: None, occupied=lambda *a: False, theirs=lambda *a: False,
                                       since=lambda r: 0.0, friends=lambda: set(), listen=lambda *a: None)
        fighter.rooms = keeper
        keeper._hold(keeper.map.room, time.time())  # at its door already
        walked = []

        def move_to(p, arrive=0.0, timeout=0.0, interrupt=None, route=None):
            """A step of 50 after another, as long as nothing interrupts."""
            walked.append(p)
            while s.distance(p.x, p.y) > max(arrive, 1.0):
                if interrupt is not None and interrupt():
                    return False
                x, y, z = s.position
                far = s.distance(p.x, p.y)
                step = min(50.0, far)
                s.position = (round(x + (p.x - x) * step / far), round(y + (p.y - y) * step / far), z)
                self.look_round(s)
            return True

        play = PartyPlay(s, fighter, SimpleNamespace(geomap=None, move_to=move_to), way="hold", auto=True,
                         role="tank" if me == TANK else "dps", tuning={**DEFAULTS, "tactics": tactics})
        play.preparation = SimpleNamespace(tick=lambda *a, **k: "", ready=lambda now: True)
        play.said, play.walked = [], walked

        def say(text, holds=None):
            """The server shows the line to everybody, who said it too."""
            play.said.append(text)
            s.chat.append({"time": play.tactics._said_at + self.types_s, "own": True, "channel": "party", "name": NAMES[me],
                           "object_id": me, "text": text})

        play.say = say
        return s, play, keeper

    sees = True
    #: from the thought to the line in the chat
    types_s = 0.0

    def look_round(self, s):
        """The aggressive monsters run at who comes near."""
        for e in s.char.radar.entries.values():
            if self.sees and e.get("npc_id") == WILD.npc_id and s.distance(e["x"], e["y"]) < 400:
                e["attacking_me_until"] = time.time() + 5.0

    def go(self, play, seconds=6, start=None):
        """Ticks a second apart, the clock of the test ahead of the real one by little."""
        now = start or time.time()
        for t in range(seconds):
            play.tick(now + t)
            if play.pull:
                break
        return now + seconds


class LeaderTest(RunnerCase):
    def test_the_aggressive_come_to_the_corridor(self):
        s, play, _ = self.make()
        self.go(play)
        self.assertEqual(play.way, "lead")
        self.assertEqual(play.pull, 100, "the nearest aggressive one, not the calm one beside it")
        self.assertLess(s.distance(SPOT.x, SPOT.y), 100, "back in the corridor")
        self.assertEqual(len(play.said), 1)
        self.assertIn("в коридорі", play.said[0])

    def test_nobody_runs_to_meet_it(self):
        _, play, _ = self.make()
        now = self.go(play)
        self.assertEqual(play.wanted(now), set(), "it is still in the room")
        play._entry(100).update(x=-300, y=0)
        play.fight._dirty = True
        self.assertEqual(play.wanted(now + 1), {100})

    def test_it_is_not_struck_while_it_passes_the_calm_ones(self):
        """Trial of 2026-12-25: struck 290 from the calm ones it called them, three and four were on us."""
        s, play, _ = self.make(calm=((40, 0), (1300, 0)))
        now = self.go(play)
        play._entry(100).update(x=-200, y=0)
        play.fight._dirty = True
        self.assertEqual(play.wanted(now + 1), set(), "the calm one is 240 from it")
        play._entry(100).update(x=-480)
        play.fight._dirty = True
        self.assertEqual(play.wanted(now + 2), {100}, "it is here")

    def test_one_that_does_not_come_nearer_is_fought(self):
        s, play, _ = self.make(calm=((40, 0), (1300, 0)))
        now = self.go(play)
        play._entry(100).update(x=-200, y=0)
        for t in range(1, 9):
            play.fight._dirty = True
            wanted = play.wanted(now + t)
        self.assertEqual(wanted, {100})

    def test_the_one_that_came_is_the_pull(self):
        """Trial of 2026-12-25: another one than the lured came and was written down as the lured."""
        s, play, k = self.make(wild=((700, 0), (900, 0)), calm=())
        now = time.time()
        k.tick(now)
        lure = Lure(101, SPOT, True)
        play.tick(now)
        s.position = (SPOT.x, SPOT.y, SPOT.z)
        for e in s.char.radar.entries.values():
            e.pop("attacking_me_until", None)
        play._unhide(100)
        lure.step(play, now, lambda: False)
        self.assertEqual((lure.done, lure.came), ("came", 100))

    def test_a_new_room_is_ours_before_its_monsters_see_us(self):
        """Trial of 2026-12-25: the tank walked into a new room, two were on it before the first tactic."""
        s, play, k = self.make(at=(-1500, 0), wild=((500, 0),), calm=())
        k.room = None
        k.act(Order("go", "hard", spot=k.map.room.middle, room=1), play.nav, lambda: False, time.time())
        self.assertEqual(k.room, k.map.room)
        self.assertLess(s.position[0], 0)
        self.assertFalse(any(e.get("attacking_me_until") for e in s.char.radar.entries.values()))
        k.act(Order("go", "back", spot=k.map.room.middle, room=1), play.nav, lambda: False, time.time())
        self.assertGreaterEqual(s.position[0], 0, "back into the room we hold")

    def test_the_aggressive_beside_the_way_come_too(self):
        s, play, k = self.make(wild=((1400, 0), (400, 420)), calm=())
        self.assertEqual(play.tactics._company(100, play.tactics.living(k.room), SPOT), 1)

    def test_the_plan_is_said_at_the_place_and_read_before_it_goes(self):
        """Trial of 2026-12-25: said on the run, the dancer took for the place where the tank was then, 590 away."""
        self.types_s = 5.0
        s, play, _ = self.make(at=(-1200, 0))
        now = time.time()
        play.tick(now)
        self.assertEqual(play.said, [], "not on the way there")
        for t in range(1, 8):
            play.tick(now + t)
            self.assertLess(s.distance(SPOT.x, SPOT.y), 200, t)
        self.assertEqual((len(play.said), play.pull), (1, 0))
        self.go(play, 6, start=now + 8)
        self.assertEqual(play.pull, 100)

    def test_it_does_not_go_before_the_plan_shows_in_the_chat(self):
        """
        Trial of 2026-12-27: another line went first, the plan showed 13 s after it was thought of. The tank had left after
        12 s, the two who knew no plan went after it into the room, seven came, one of us died.
        """
        self.types_s = 13.5
        s, play, _ = self.make()
        now = time.time()
        for t in range(0, 16):
            play.tick(now + t)
            self.assertLess(s.distance(SPOT.x, SPOT.y), 200, t)
            self.assertEqual((play.pull, play.note), (0, "waits for the party in the corridor"), t)
        self.go(play, 6, start=now + 17)
        self.assertEqual(play.pull, 100)

    def test_a_line_that_never_shows_does_not_hold_it_for_ever(self):
        self.types_s = 1e6
        s, play, _ = self.make()
        now = time.time()
        play.tick(now)
        self.go(play, 6, start=now + 61)
        self.assertEqual(play.pull, 100)

    def test_in_the_room_too_the_one_that_stands_apart_comes_first(self):
        """Trial of 2026-12-25: only calm ones left, the nearest of three was struck, all three came."""
        s, play, k = self.make(at=(100, 0), wild=(), calm=((400, 0), (430, 0), (1400, 450)))
        play.tactics.director.review = lambda s, can=None: Choice(
            Tactic(Amount(1), Place("inside")), Rating(0.6, 0.2, 1.0, 30, 10, 1.0, True))
        self.go(play, 3)
        self.assertEqual(play.pull, 112)

    def test_kin_that_stand_together_count_in_the_room_too(self):
        s, play, k = self.make(wild=(), calm=((400, 0), (430, 0), (460, 0)))
        now = time.time()
        k.tick(now)
        near = play.tactics.situation(play, k.room, now)
        self.assertEqual(near.comes, 2)
        inside = Tactic(Amount(1), Place("inside", 1.0), pull=Pull("strike"))
        come = play.tactics.director.forecast._come_along
        self.assertGreaterEqual(come(near, inside), 2.0)
        self.assertLess(come(replace(near, comes=0), inside), 1.0)

    def test_in_the_room_a_crowd_is_not_waited_for_forever(self):
        s, play, k = self.make(at=(100, 0), wild=(), calm=((400, 0), (430, 0)))
        play.tactics.director.review = lambda s, can=None: Choice(
            Tactic(Amount(1), Place("inside")), Rating(0.6, 0.2, 1.0, 30, 10, 1.0, True))
        now = self.go(play, 10)
        self.assertEqual((play.pull, play.note), (0, "waits until one stands apart"))
        self.go(play, 5, start=now)
        self.assertEqual(play.pull, 110)

    def test_what_hits_us_is_fought_wherever_it_is(self):
        s, play, _ = self.make()
        now = self.go(play)
        play.listen(attack(101, DANCER), now)
        self.assertIn(101, play.wanted(now + 0.1))

    def test_without_the_tuning_it_goes_as_before(self):
        s, play, _ = self.make(tactics=0.0)
        self.go(play)
        self.assertEqual((play.pull, play.said, play.walked), (100, [], []))

    def test_first_to_the_corridor(self):
        s, play, _ = self.make(at=(-1200, 0))
        play.tick(time.time())
        self.assertEqual((play.walked, play.pull), ([SPOT], 0))

    def test_it_waits_for_who_is_late(self):
        s, play, _ = self.make()
        s.players[DANCER] = (-1300, 0)
        self.go(play, 4)
        self.assertEqual((play.pull, play.walked), (0, []))

    def test_a_weak_tank_rests_first(self):
        s, play, k = self.make()
        s.char.cur_hp = 1200
        self.go(play, 4)
        self.assertEqual((play.pull, play.walked), (0, []))

    def test_one_that_does_not_come_is_left(self):
        self.sees = False
        s, play, _ = self.make()
        now = self.go(play, 5)
        self.assertEqual(play.pull, 0)
        self.assertTrue(play._skip)
        self.assertLess(s.distance(SPOT.x, SPOT.y), 100)
        self.go(play, 40, start=now)  # each time it waits a while for one to stand apart
        self.assertGreater(play.tactics._without, time.time(), "enough: as before for a while")

    def test_when_only_the_calm_are_left_we_go_in(self):
        s, play, _ = self.make()
        now = self.go(play)
        play.pull = 0
        for oid in (100, 101):
            s.npcs[oid].dead = True
            s.char.radar.entries.pop(oid, None)
            s.world._ignored_entries.pop(oid, None)
        play.tick(now + 20)
        self.assertEqual(play.said[-1], "агресивних уже нема, заходимо")
        self.assertIn(play.pull, (110, 111))
        self.assertIsNone(play.tactics.frame(play, now + 20))

    def test_the_same_plan_is_said_once(self):
        s, play, _ = self.make()
        now = self.go(play)
        for i in range(3):
            play.pull = 0
            for e in s.char.radar.entries.values():
                e.pop("attacking_me_until", None)
            now = self.go(play, start=now + 30)
        self.assertEqual(len(play.said), 1)

    def test_the_plan_that_comes_back_is_said_again(self):
        s, play, _ = self.make()
        runner, now = play.tactics, time.time()
        out, inside = Tactic(Amount(1), Place("corridor", 0.0, 500.0, point=SPOT)), Tactic(Amount(1), Place("inside"))
        for t, tactic in enumerate((out, out, inside, out, inside)):
            runner._tell(play, tactic, now + 60 * t)
        self.assertEqual(play.said, [told(out), told(inside), "знову б'ємо в коридорі", "заходимо"])
        for line, outside in zip(play.said, (True, False, True, False)):
            self.assertEqual(heard(line)[0], outside)
            self.assertIsNone(WITHDRAW.search(line))

    def test_giving_the_plan_up_is_said(self):
        s, play, _ = self.make()
        now = time.time()
        play.tactics._tell(play, Tactic(Amount(1), Place("corridor", 0.0, 500.0, point=SPOT)), now)
        play.tactics._goes_in(play, now + 60)
        self.assertEqual(play.said[-1], "заходимо")
        self.assertIsNone(play.tactics.accord.plan)

    def test_a_calm_one_is_struck_from_near(self):
        s, play, _ = self.make(wild=())
        play.tactics.accord.agree(Tactic(Amount(1), Place("corridor", 0.0, 500.0, point=SPOT)), time.time())
        near = []
        play._engage = lambda mob, strike: near.append(s.distance(play._entry(mob)["x"], play._entry(mob)["y"])) \
            or play._entry(mob).update(attacking_me_until=time.time() + 5)
        lure = Lure(110, SPOT, False)
        lure.step(play, time.time(), lambda: False)
        self.assertEqual(lure.done, "came")
        self.assertLessEqual(near[0], 150)
        self.assertLess(s.distance(SPOT.x, SPOT.y), 100)

    def test_the_blow_is_ordered_until_it_answers(self):
        """Trial of 2026-12-25: one order, no blow in the log of the server, three calm ones of three stayed."""
        s, play, _ = self.make(wild=())
        orders = []

        def engage(mob, strike):
            self.assertTrue(strike, "a lure is a blow, whoever goes")
            orders.append(s.distance(play._entry(mob)["x"], play._entry(mob)["y"]))
            if len(orders) == 3:
                play._entry(mob).update(attacking_me_until=time.time() + 5)

        play._engage = engage
        lure = Lure(110, SPOT, False)
        lure.step(play, time.time(), lambda: False)
        self.assertEqual((lure.done, len(orders)), ("came", 3))
        self.assertLessEqual(orders[-1], 60, "right up to it by then")

    def test_who_says_when_to_rest(self):
        """Trial of 2026-12-25: the keeper got the tank up, the tactic sat it down again."""
        s, play, k = self.make()
        s.char.cur_hp = int(0.87 * s.char.max_hp)
        sat = []
        k.sit = lambda down, now: sat.append(down)
        self.go(play)
        self.assertNotIn(True, sat)
        self.assertEqual(play.pull, 100)

    def refusing(self, play, low):
        """Nothing is safe by the forecast; the most careful tactic leaves the tank so much HP."""
        careful = Tactic(Amount(1), Place("corridor", 0.0, 500.0, point=SPOT)), Rating(low, low - 0.5, 1.0, 30, 10, 1.0, False)
        play.tactics.director.review = lambda s, can=None: Choice(refused="небезпечний навіть один моб", careful=careful)

    def test_nothing_safe_is_no_leave_to_pull_anything(self):
        """Game of 2026-12-25, 18:51:21: the tactic refused, the same second the tank pulled, four came."""
        s, play, k = self.make()
        self.refusing(play, 0.4)
        self.go(play)
        self.assertEqual(play.pull, 100)
        self.assertLess(s.distance(SPOT.x, SPOT.y), 100, "one of them, to the corridor")

    def test_a_hopeless_room_is_left(self):
        s, play, k = self.make()
        self.refusing(play, -0.2)
        room = k.room
        self.go(play, 3)
        self.assertEqual((play.pull, play.said), (0, ["тут заважко, йдемо звідси"]))
        self.assertIsNone(k.room)
        self.assertEqual(k.forecast(room, k.team(k.mates())).verdict, Verdict.DANGEROUS)

    def test_a_refused_room_is_tried_again_later_and_later(self):
        s, play, k = self.make()
        room, now, pauses = k.room, time.time(), []
        for _ in range(6):
            self.assertTrue(k.refuse(room, now))
            pauses.append(round(k.refused[room.id][0] - now))
        self.assertEqual(pauses, [120, 240, 480, 960, 1200, 1200])
        team = k.team(k.mates())
        self.assertEqual(k.forecast(room, team).verdict, Verdict.DANGEROUS)
        self.assertNotEqual(k.forecast(room, [*team, replace(team[0], object_id=99)]).verdict, Verdict.DANGEROUS, "more of us")
        k.accept(room)
        k.refuse(room, now)
        self.assertEqual(round(k.refused[room.id][0] - now), 120)

    def test_with_a_member_among_the_monsters_we_stay_at_once(self):
        s, play, k = self.make()
        self.refusing(play, -0.2)
        s.players[CRYER] = (500, 0)
        self.assertLess(s.distance(500, 0), 1200)
        self.go(play, 12)
        self.assertEqual((k.stays.member, k.fixed, k.refused), (CRYER, 1, {}))
        self.assertNotIn("тут заважко, йдемо звідси", play.said)

    def test_who_follows_at_our_heels_is_not_ahead(self):
        s, play, k = self.make(at=(100, 0))
        s.players[DANCER] = (150, 0)
        self.assertIsNone(k._ahead(k.room, k.mates()))
        self.assertTrue(k.refuse(k.room, time.time()))

    def test_after_a_flight_we_go_back_to_the_room_we_keep(self):
        """2026-12-25, 20:02:44: fled, rested, then ten minutes "waits for the respawn" out of sight of the living."""
        for kept in (1, 0):
            for tactics in (1.0, 0.0):
                s, play, k = self.make(at=(-2600, 0), tactics=tactics)
                for o in s.players:
                    s.players[o] = (-2600, 0)
                k.kept, out = kept, dict(s.char.radar.entries)
                s.char.cur_hp = 1000  # in the fight it fled from
                s.char.radar.entries.clear()
                now = time.time()
                self.assertEqual(k.decide(now).kind, "rest")
                s.char.cur_hp = s.char.max_hp
                order = k.decide(now + 60)
                self.assertEqual((order.kind, order.why, order.room), ("go", "back", 1), (kept, tactics))
                s.position = (20, 0, -5000)
                for o in s.players:
                    s.players[o] = (-50, 0)
                s.char.radar.entries.update(out)
                self.assertEqual(k.decide(now + 80).kind, "hit")

    def test_in_the_corridor_we_wait_for_those_that_come_back(self):
        s, play, k = self.make()
        k.kept, now = 1, time.time()
        s.char.radar.entries.clear()
        k.killed[1] = {m: now - 20 for m in range(100, 104)}
        self.assertEqual(k.decide(now).kind, "wait")
        self.assertEqual(k.decide(now + 100).kind, "wait")
        self.assertEqual(k.decide(now + 200).why, "back", "they should be there by now: a look")
        k.order = Order("stand")
        self.assertEqual(k.decide(now + 230).kind, "wait", "not again at once")

    def test_in_the_room_a_player_chose_we_are_careful(self):
        s, play, k = self.make()
        self.refusing(play, -0.2)
        k.kept = k.room.id
        self.go(play)
        self.assertEqual(play.pull, 100)
        self.assertLess(s.distance(SPOT.x, SPOT.y), 100)

    def test_a_corridor_once_found_stays_known(self):
        s, play, k = self.make()
        runner, now, corridor = play.tactics, time.time(), k._ways_out
        kinds = lambda: [p.kind for p in runner._place[2].places()]
        runner._read_place(k.room, now)
        self.assertIn("corridor", kinds())
        k._ways_out = lambda start, strangers=(): []
        k.map.safe_spots = lambda start, *a, **kw: []
        runner._read_place(k.room, now + 200)
        self.assertIn("corridor", kinds())
        runner._place = None
        runner._read_place(k.room, now + 201)
        self.assertNotIn("corridor", kinds())
        k._ways_out = corridor
        k.map.safe_spots = Floor().safe_spots
        runner._read_place(k.room, now + 215)
        self.assertIn("corridor", kinds(), "looked for again soon")

    def test_the_way_we_came_when_monsters_look_at_it(self):
        s, play, k = self.make()
        k._ways_out = lambda start, strangers=(): []
        self.go(play)
        self.assertEqual(play.pull, 100)
        self.assertLess(s.distance(SPOT.x, SPOT.y), 100)

    def test_the_one_that_stands_apart_is_led_out(self):
        """Trial of 2026-12-25: the tank led one, three and four came."""
        s, play, k = self.make(wild=((700, 0), (800, 60), (1100, -900)), calm=())
        living, runner = play.tactics.living(k.room), play.tactics
        self.assertEqual([runner._company(m, living, SPOT) for m in (100, 101, 102)], [1, 1, 0])
        runner._place = None
        tactic = Tactic(Amount(1), Place("corridor", 0.0, 500.0, point=SPOT))
        self.assertEqual(runner._which(play, k.room, tactic, time.time()), (102, 0))

    def test_the_rest_after_a_fight_is_as_long_as_in_the_game(self):
        """2026-12-26: HP came back in 456 s, 60 were counted; 26 to 38 monsters an hour fell, twice as many were said."""
        s = Situation(PartyProfile.of([Seat(33, 52, 1, "", 2400), Seat(34, 53, 2, "DUAL", 2500)]), *reversed(places()["Кімната на 8"]))
        for hurt in (0.4, 0.8):
            rating = TacticDirector(forecast=TacticForecast(hurt=hurt)).choose(s).played[1]
            self.assertTrue(20 <= 60 * rating.kills_min <= 45, rating.line())

    def test_a_healer_shortens_the_rests_when_rooms_are_compared(self):
        room = Floor().room
        tank, healer = (Member(i, 48, role, 3000, 3000) for i, role in ((1, "tank"), (2, "healer")))
        alone, healed = Comfort().forecast(room, [tank]), Comfort().forecast(room, [tank, healer])
        self.assertGreater(healer.heals, 0)
        rest = lambda f: f.clear_s - room.count * (f.kill_s + BETWEEN_S)
        self.assertGreater(rest(alone) / max(1 - alone.low, 0.01), 5 * rest(healed) / max(1 - healed.low, 0.01))

    def test_far_calm_ones_do_not_count_in_the_room(self):
        s, play, k = self.make(wild=(), calm=((400, 0), (1400, 0)))
        now = time.time()
        k.tick(now)
        near = play.tactics.situation(play, k.room, now)
        inside = Tactic(Amount(1), Place("inside", 1.0), pull=Pull("strike"))
        self.assertLess(play.tactics.director.forecast._come_along(near, inside), 0.1)

    def test_a_plan_for_two_takes_a_pair(self):
        """Trial of 2026-12-26: four times two were planned, four times the nearest came, alone."""
        s, play, k = self.make(wild=((600, 450), (1000, -450), (1050, -450)), calm=())
        now = time.time()
        for count, mobs in ((1, {100}), (2, {101, 102}), (3, {101, 102})):
            tactic = Tactic(Amount(count), Place("corridor", 0.0, 500.0, point=SPOT))
            mob, more = play.tactics._which(play, k.room, tactic, now)
            self.assertIn(mob, mobs, count)
            self.assertEqual(more, 0)

    def test_a_calm_one_calls_its_kin(self):
        s, play, k = self.make(wild=(), calm=((900, 0), (1100, 200), (1300, -450)))
        living = play.tactics.living(k.room)
        self.assertEqual([play.tactics._company(m, living, SPOT) for m in (110, 111, 112)], [1, 1, 0])

    def test_it_waits_a_moment_for_one_to_stand_apart(self):
        s, play, k = self.make(wild=((700, 0), (750, 50), (800, 0), (760, -50)), calm=())
        play.tactics.director.review = lambda s, can=None: Choice(
            Tactic(Amount(1), Place("corridor", 0.0, 500.0, point=SPOT)), Rating(0.6, 0.2, 1.0, 30, 10, 1.0, True))
        now = time.time()
        for t in range(12):
            play.tick(now + t)
        self.assertEqual((play.pull, play.note), (0, "waits until one stands apart"))
        self.go(play, 10, start=now + 12)
        self.assertGreater(play.pull, 0, "not forever")

    def test_a_crowd_is_waited_out_before_the_room_is_given_up(self):
        s, play, k = self.make(wild=((700, 0), (750, 50), (800, 0), (760, -50)), calm=())
        self.refusing(play, -0.2)
        now = time.time()
        for t in range(0, 40, 2):
            play.tick(now + t)
        self.assertEqual((play.pull, play.note, k.refused), (0, "waits until they part", {}))
        for t in range(40, 56, 2):
            play.tick(now + t)
        self.assertIn(1, k.refused)

    def test_the_next_crowd_is_waited_out_anew(self):
        s, play, k = self.make(wild=((700, 0), (750, 50), (800, 0), (760, -50)), calm=())
        runner, now = play.tactics, time.time()
        self.refusing(play, -0.2)
        for t in range(0, 56, 2):
            play.tick(now + t)
        self.assertIn(1, k.refused)
        self.assertEqual(runner._crowded(now + 300), 0.0, "the old wait does not count")
        self.assertEqual(runner._crowded(now + 302), 2.0)
        k.room, play.way, runner._room = None, "lead", 1
        runner.tick(play, now + 303)
        self.assertEqual(runner._crowded(now + 304), 0.0, "nor that of another room")

    def test_a_blow_on_another_breaks_the_way_off(self):
        s, play, _ = self.make()
        now = time.time()
        play.tick(now)
        real, play.threats = play.threats, lambda t: [101] if s.position[0] > -300 else []
        play.tick(now + 4)
        play.threats = real
        self.assertEqual(play.pull, 0)
        self.assertLess(s.position[0], 0)


class OthersTest(RunnerCase):
    def told(self, s, text="агресивних приводжу по одному, б'ємо в коридорі", who=TANK):
        s.chat.append({"time": time.time() - 0.5, "own": False, "channel": "party", "name": NAMES[who], "object_id": who, "text": text})

    def test_the_dancer_stays_while_the_tank_is_in_the_room(self):
        s, play, _ = self.make(me=DANCER)
        self.told(s)
        now = time.time()
        play.tick(now)
        s.players[TANK] = (500, 0)
        play.tick(now + 1)
        self.assertEqual((play.way, play.walked), ("follow", []))
        self.assertEqual(play.note, "holds the corridor")
        play.tick(now + 45)
        self.assertTrue(play.walked, "the tank does not come back: after it")

    def test_the_place_is_the_one_where_the_plan_was_said(self):
        """Trial of 2026-12-27: read with the tank on its way into the room, that spot was held among the monsters."""
        s, play, _ = self.make(me=DANCER)
        self.told(s)
        s.chat[-1]["at"] = (-600, 0)
        s.players[TANK] = (300, 0)
        now = time.time()
        play.tick(now)
        self.assertEqual(play.tactics.accord.plan.spot, SPOT)
        play.tick(now + 1)
        self.assertEqual((s.position[:2], play.note), ((-600, 0), "holds the corridor"))

    def test_nobody_waits_in_the_room_for_a_plan_told_there(self):
        """A player types on the way in: the corridor is where the corridor is."""
        s, play, _ = self.make(me=DANCER)
        self.told(s)
        s.chat[-1]["at"] = s.players[TANK] = (300, 0)
        play.tick(time.time())
        self.assertEqual(play.tactics.accord.plan.spot, SPOT)

    def test_the_healer_waits_with_the_others(self):
        """Trial of 2026-12-27: it ran after the tank into the room at every lure; hurt members it still goes to."""
        for hp, waits in ((1.0, True), (0.4, False)):
            s, other, _ = self.make(me=CRYER)
            s.char.skills = [{"id": HEAL}]
            play = HealerPlay(s, other.fighter, other.nav, way="hold", auto=True, tuning={**DEFAULTS, "tactics": 1.0})
            play.say = lambda *a, **k: None
            self.told(s)
            now = time.time()
            play.tick(now)
            s.players[TANK] = (900, 0)
            s.party.members[TANK]["cur_hp"] = int(hp * HP[TANK])
            for t in range(1, 6):
                play.tick(now + t)
            self.assertEqual(s.distance(SPOT.x, SPOT.y) <= 200, waits, play.note)
            if waits:
                self.assertEqual(play.note, "holds the corridor")
                for t in range(6, 60):
                    play.tick(now + t)
                self.assertGreater(s.distance(SPOT.x, SPOT.y), 200, "the tank does not come back: after it")

    def test_with_the_plan_known_late_it_goes_back_out(self):
        """The same trial: two were in the door of the room already when they read it."""
        s, play, _ = self.make(me=DANCER, at=(200, 0))
        self.told(s)
        s.chat[-1]["at"] = (-600, 0)
        s.players[TANK] = (400, 0)
        now = time.time()
        for t in range(3):
            play.tick(now + t)
        self.assertLessEqual(s.distance(SPOT.x, SPOT.y), 200)
        self.assertEqual(play.note, "holds the corridor")

    def test_without_a_word_it_goes_after_the_tank(self):
        s, play, _ = self.make(me=DANCER)
        now = time.time()
        play.tick(now)
        s.players[TANK] = (500, 0)
        play.tick(now + 1)
        self.assertTrue(play.walked)

    def test_it_stays_while_the_tank_brings_the_calm_ones(self):
        """Trial of 2026-12-25: with no aggressive one near the dancer went in after the tank, five came at once."""
        s, play, _ = self.make(me=DANCER, wild=())
        self.told(s)
        now = time.time()
        play.tick(now)
        s.players[TANK] = (500, 0)
        play.tick(now + 1)
        self.assertEqual((play.walked, play.note), ([], "holds the corridor"))

    def test_it_goes_in_at_the_word(self):
        s, play, _ = self.make(me=DANCER, wild=())
        self.told(s)
        now = time.time()
        play.tick(now)
        self.told(s, "заходимо")
        s.chat[-1]["time"] = now + 0.5
        s.players[TANK] = (500, 0)
        play.tick(now + 1)
        self.assertTrue(play.walked)

    def test_a_tank_that_waits_still_leads_by_the_plan_or_without(self):
        """Asked at most once why it stands: by the plan it waits for the monsters to part."""
        for word in ("агресивних приводжу по одному, б'ємо в коридорі", "дай баф"):
            s, play, _ = self.make(me=DANCER)
            self.told(s, word)
            now = time.time()
            for t in range(0, 60, 2):
                play.tick(now + t)
                self.assertEqual(play.way, "follow", word)
            self.assertLessEqual(len(play.rooms.said) + len(getattr(play, "said", [])), 2, word)

    def test_nobody_runs_to_the_tank_that_brings_one(self):
        """Trial of 2026-12-25: the dancer ran in to hit what the tank was bringing, three more came, both died."""
        for hp, at, fights in ((0.9, 300, False), (0.4, 300, True), (0.9, -500, True)):
            s, play, _ = self.make(me=DANCER)
            self.told(s)
            now = time.time()
            play.tick(now)
            s.players[TANK] = (at, 0)
            s.party.members[TANK]["cur_hp"] = int(hp * HP[TANK])
            play._entry(100).update(x=at + 50)
            play.listen(attack(100, TANK), now + 1)
            play.tick(now + 1)
            self.assertEqual(play.wanted(now + 1.1), {100} if fights else set(), (hp, at))
            self.assertEqual(play.threats(now + 1.1), [])

    def test_what_hits_the_others_is_fought_while_the_tank_is_away(self):
        s, play, _ = self.make(me=DANCER)
        self.told(s)
        now = time.time()
        play.tick(now)
        s.players[TANK] = (500, 0)
        play.listen(attack(101, CRYER), now + 1)
        play.tick(now + 1)
        self.assertEqual(play.wanted(now + 1.1), {101})

    def test_a_tank_in_the_room_for_a_monster_still_leads(self):
        s, play, _ = self.make(me=DANCER, wild=())
        self.told(s)
        now = time.time()
        play.tick(now)
        s.players[TANK] = (500, 0)
        for t in range(1, 30):
            play.tick(now + t)
            self.assertEqual(play.way, "follow", t)

    def test_a_tank_that_does_not_go_on_is_asked_and_its_answer_counts(self):
        """2026-12-26: the dancer that took over led the party into a full room."""
        for answers in (True, False):
            s, play, _ = self.make(me=DANCER)
            self.told(s)
            now, ways, asked = time.time(), [], 0
            play.say = lambda text, holds=None: said.append(text)
            for t in range(0, 300, 2):
                said = []
                play.tick(now + t)
                ways.append(play.way)
                for text in said:
                    if text == WORDS["ask"]:
                        asked += 1
                        s.chat.append({"time": now + t + 0.5, "own": True, "channel": "party", "name": "Dancer", "object_id": DANCER, "text": text})
                        if answers:
                            s.chat.append({"time": now + t + 1, "own": False, "channel": "party", "name": "Tank", "object_id": TANK, "text": "ще хвилину"})
            self.assertEqual("lead" in ways, not answers)
            self.assertIn(asked, (1, 2))

    def test_the_target_of_the_tank_is_left_until_it_comes(self):
        s, play, _ = self.make(me=DANCER)
        self.told(s)
        now = time.time()
        play.tick(now)
        s.player_targets[TANK] = (100, now)
        s.players[TANK] = (300, 0)
        play.fight._dirty = True
        self.assertEqual(play.wanted(now + 1), set())
        play._entry(100).update(x=-350)
        play.fight._dirty = True
        s.players[TANK] = (-600, 0)
        play.listen(attack(100, TANK), now + 2)
        self.assertEqual(play.wanted(now + 2.1), {100})


class AccordTest(unittest.TestCase):
    def test_what_is_said_is_understood(self):
        for n in range(1, 6):
            line = told(Tactic(Amount(n), Place("corridor", 0.0, 500.0)))
            self.assertEqual(heard(line), (True, n if n < 5 else 0), line)
            for other in (WITHDRAW, MOVE_ON):
                self.assertIsNone(other.search(line), line)
        self.assertEqual(heard(told(Tactic(Amount(1), Place("inside")))), (False, 0))

    def test_as_a_player_says_it(self):
        self.assertEqual(heard("давай у коридорі по двоє"), (True, 2))
        self.assertEqual(heard("Заходимо"), (False, 0))
        for line in ("відпочинемо в коридорі", "ти в коридорі?", "не заходимо", "дай баф", "виходимо в коридор"):
            self.assertIsNone(heard(line), line)


class ReviewTest(unittest.TestCase):
    def setUp(self):
        from l2_agent.tactics.facts.party import PartyProfile
        from l2_agent.tactics.facts.situation import Situation
        from l2_agent.testing.tactic_table import SETS, seats

        pack, place = places()["Кімната на 8"]
        self.make = lambda **more: Situation(PartyProfile.of(seats(SETS["Б4"])), place, pack, **more)
        self.director = TacticDirector()

    def test_nothing_new_no_new_tactic(self):
        first = self.director.review(self.make())
        self.assertIs(self.director.review(self.make()), first)
        self.assertIsNot(self.director.review(self.make(risk=0.9)), first)

    def test_two_worse_fights_make_us_careful(self):
        first = self.director.review(self.make())
        self.director.learn(first.rating.low - 0.3, False)
        self.assertIs(self.director.review(self.make()), first)
        self.director.learn(first.rating.low - 0.3, False)
        self.assertIsNot(self.director.review(self.make()), first)

    def test_easy_fights_make_us_bolder(self):
        """Game of 2026-12-25: every fight cost half of what was said, and still "not even one is safe"."""
        first, hurt = self.director.review(self.make()), self.director.forecast.hurt
        for _ in range(12):
            tactic = self.director.review(self.make()).tactic
            cost = 1.0 - TacticForecast(hurt=hurt).course(self.make(), tactic, 1).low
            self.director.learn(1.0 - cost / 2, False, 1)
        self.assertAlmostEqual(self.director.forecast.hurt, hurt / 2, delta=0.06)
        self.assertGreater(self.director.review(self.make()).rating.low, first.rating.low)
        self.director.learn(1.0, False, 1)
        self.assertGreaterEqual(self.director.forecast.hurt, 0.39, "not without end")

    def test_where_nothing_is_safe_easy_fights_count_too(self):
        self.director.forecast.hurt = 2.0
        first = self.director.review(self.make())
        self.assertIsNone(first.tactic)
        for _ in range(12):
            self.director.review(self.make())
            self.director.learn(0.9, False, 1)
        self.assertIsNotNone(self.director.review(self.make()).tactic)

    def test_a_lost_fight_never_makes_us_bolder(self):
        self.director.review(self.make())
        hurt = self.director.forecast.hurt
        self.director.learn(1.0, True, 1)
        self.assertGreaterEqual(self.director.forecast.hurt, hurt)

    def test_a_good_fight_between_them_counts(self):
        first = self.director.review(self.make())
        for low in (-0.3, 0.0, -0.3):
            self.director.learn(first.rating.low + low, False)
        self.assertIs(self.director.review(self.make()), first)


class KeepRoomTest(RunnerCase):
    """«Займаємо цю кімнату»: everybody takes the room of the one who says it."""

    def two(self, at):
        """The room of the test and one behind it, from 3000 on; the character stands at ``at``."""
        s, play, keeper = self.make(at=at)
        floor = keeper.map
        behind = replace(floor.room, id=2, middle=Point(3750, 0, -5000))
        floor.rooms[2] = behind
        floor.room_of = lambda x, y: behind if x >= 3000 else floor.room if 0 <= x < 1500 else None
        return s, play, keeper

    def line(self, s, text, who, own=False):
        s.chat.append({"time": time.time(), "own": own, "channel": "party", "name": NAMES[who], "object_id": who, "text": text})

    def test_who_says_it_keeps_the_room_too(self):
        s, play, keeper = self.two((3300, 0))
        self.line(s, "займаємо цю кімнату", TANK, own=True)
        keeper._listen(time.time(), keeper.mates())
        self.assertEqual((keeper.kept, keeper.room.id, keeper.said), (2, 2, []), "and does not answer itself")

    def test_the_room_is_the_one_where_it_was_said(self):
        """Trial of 2026-12-27: read 15 s later, beside another room."""
        for own, who in ((True, TANK), (False, CRYER)):
            s, play, keeper = self.two((600, 0))
            s.players[CRYER] = (600, 0)
            self.line(s, "займаємо цю кімнату", who, own=own)
            s.chat[-1]["at"] = (3300, 0)
            keeper._listen(time.time(), keeper.mates())
            self.assertEqual(keeper.kept, 2)

    def test_a_line_keeps_the_place_of_its_speaker(self):
        s = SimpleNamespace(char=SimpleNamespace(object_id=1), position=(5, 6, 7), players={2: (8, 9)},
                            party=SimpleNamespace(members={3: {"pos": (10, 11, 12)}, 4: {}}))
        places = [GameSession._place_of(s, oid) for oid in (1, 2, 3, 4, 5)]
        self.assertEqual(places, [(5, 6), (8, 9), (10, 11), None, None])
        s.party = None
        self.assertIsNone(GameSession._place_of(s, 3))

    def test_an_answer_does_not_name_another_room(self):
        s, play, keeper = self.two((600, 0))
        s.players[CRYER] = (3300, 0)
        self.line(s, "займаємо цю кімнату", CRYER)
        for own, text in ((True, WORDS["keep"]), (True, "ага, стоїмо тут")):
            self.line(s, text, TANK, own=own)
        keeper._listen(time.time(), keeper.mates())
        self.assertEqual(keeper.kept, 2)

    def test_one_out_of_sight_is_taken_to_be_beside_us(self):
        s, play, keeper = self.two((3300, 0))
        s.players.pop(CRYER, None)
        s.party.members[CRYER]["pos"] = ()
        self.line(s, "займаємо цю кімнату", CRYER)
        keeper._listen(time.time(), keeper.mates())
        self.assertEqual(keeper.kept, 2)

    def test_a_chosen_room_is_gone_to_though_monsters_live_in_ours(self):
        s, play, keeper = self.two((600, 0))
        s.players = {o: (500, 0) for o in s.players}
        now = time.time()
        self.assertIn("hit", [keeper.decide(now + i).kind for i in range(4)])
        now += 4
        keeper.choice = {2: (100.0, None)}
        keeper.survey = lambda now: keeper.choice
        self.assertTrue(keeper.wish(2))
        self.assertEqual(keeper.decide(now).why, "goes on", "says so and gives the others a moment")
        self.assertIn(WORDS["go"], keeper.said)
        order = keeper.decide(now + NOTICE_S + 0.1)
        self.assertEqual((order.kind, order.room), ("go", 2))

    def test_on_the_way_back_to_the_kept_room_nobody_is_told_to_go_on(self):
        s, play, keeper = self.two((600, 0))
        s.players = {o: (500, 0) for o in s.players}
        keeper.kept = 2
        keeper.survey = lambda now: {2: (100.0, None)}
        now = time.time()
        orders = [keeper._elsewhere(now + later, keeper.mates(), False) for later in (0, NOTICE_S + 0.1)]
        self.assertEqual((orders[-1].kind, orders[-1].room), ("go", 2))
        self.assertNotIn(WORDS["go"], keeper.said)

    def test_a_word_to_go_on_frees_the_room_for_all(self):
        for own, who in ((True, TANK), (False, CRYER)):
            s, play, keeper = self.two((600, 0))
            keeper.kept = 1
            self.line(s, "йдемо далі", who, own=own)
            keeper._listen(time.time(), keeper.mates())
            self.assertEqual(keeper.kept, 0)

    def test_a_room_asked_for_comes_before_a_chosen_one(self):
        s, play, keeper = self.two((600, 0))
        keeper.choice = {2: (100.0, None)}
        self.line(s, "займаємо цю кімнату", TANK, own=True)
        keeper._listen(time.time(), keeper.mates())
        self.assertFalse(keeper.wish(2))


class WeaponTest(unittest.TestCase):
    def test_what_a_player_has_in_hand(self):
        body = bytes([0x03]) + struct.pack("<iiiii", 1, 2, 3, 0, 77) + "Ann".encode("utf-16-le") + b"\0\0" \
            + struct.pack("<iii", 0, 1, 34) + struct.pack("<iii", 5, 6, 2500)
        self.assertEqual(packets.parse_char_info_head(body)["weapon"], 2500)
        self.assertIsNone(packets.parse_char_info_head(body[:-12])["weapon"])



if __name__ == "__main__":
    unittest.main()

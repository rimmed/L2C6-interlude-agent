"""
Party play against a fake session: the guard over the healer and the choice of the pull in the lead.

Run from ``l2_agent/``: ``python -m unittest tests.test_party_play``.
"""

import struct
import time
import unittest
from types import SimpleNamespace

from l2_agent.knowledge import Point
from l2_agent.mind.party_play import AGGRESSION, STRAGGLE_AGAIN_S, STRAGGLE_S, PartyPlay
from l2_agent.mind.tuning import DEFAULTS
from l2_client.tools.data import skill_data
from l2_client import packets
from l2_client.packets import GameServerPacket as G

ME, HEALER = 1, 2
USE_SKILL = packets.build_use_skill(AGGRESSION)
STAND = packets.build_request_action_use(0)


class FakeWorld:
    def __init__(self, char):
        self.char = char
        self.ignored: dict[int, float] = {}
        self._ignored_entries: dict[int, dict] = {}
        self.target_id = 0
        self.sitting = False
        self.cast_until = 0.0
        self.dead = False
        self.pending_loot: list = []
        self.home = None

    def target_alive(self) -> bool:
        return False

    def ignore_target(self, oid: int, seconds: float, now: float | None = None) -> None:
        self.ignored[oid] = (now or time.time()) + seconds
        entry = self.char.radar.entries.pop(oid, None)
        if entry is not None:
            self._ignored_entries[oid] = entry


class FakeSession:
    def __init__(self):
        self.char = SimpleNamespace(object_id=ME, radar=SimpleNamespace(entries={}), cur_hp=1000, max_hp=1000,
                                    cur_mp=200, max_mp=200, skills=[{"id": AGGRESSION}])
        self.world = FakeWorld(self.char)
        self.position = (0, 0, -5000)
        self.npcs: dict[int, SimpleNamespace] = {}
        self.party = SimpleNamespace(members={HEALER: {"name": "Healer", "class_id": 15, "pos": (200, 0, -5000),
                                                       "cur_hp": 500, "max_hp": 500, "cur_mp": 400, "max_mp": 500}})
        self.players = {HEALER: (200, 0)}
        self.player_info: dict = {}
        self.player_targets: dict = {}
        self.players_sitting: set = set()
        self.sent: list[bytes] = []
        self.unnoticed: set[int] = set()
        self.notes: list[dict] = []
        self.motion = None
        self.tracker = SimpleNamespace(enabled=True, tracks={}, walker=lambda oid, now: None)
        self.journal = SimpleNamespace(write=self.notes.append)
        self.encoder = SimpleNamespace(_cooldown_until={}, excluded_skills=frozenset(), _known_skills={AGGRESSION})
        self.executor = SimpleNamespace(cfg=SimpleNamespace(rest_mp=0.0, rest_hp=0.0, rest_until=0.0),
                                        buff_potion=lambda now: None)

    def item_count(self, item_id: int) -> int:
        return 0

    def noticed(self, oid: int, now: float, fights: bool = False) -> bool:
        return oid not in self.unnoticed

    def send(self, data: bytes) -> None:
        self.sent.append(data)

    def wait_until(self, predicate, timeout: float, step: float = 0.1) -> bool:
        return bool(predicate())

    def distance(self, x: float, y: float) -> float:
        return ((self.position[0] - x) ** 2 + (self.position[1] - y) ** 2) ** 0.5

    def items_of(self, item_id):
        return []

    def mob(self, oid: int, x: int, y: int, z: int = -5000, name: str = "Mob", hidden: bool = False) -> None:
        self.npcs[oid] = SimpleNamespace(dead=False, attackable=True)
        entry = {"x": x, "y": y, "z": z, "name": name, "level": 45}
        if hidden:
            self.world._ignored_entries[oid] = entry
            self.world.ignored[oid] = time.time() + 1.5
        else:
            self.char.radar.entries[oid] = entry


class FakeApproach:
    """An open floor: the ways are straight, ``blocked`` places have none."""

    def __init__(self, session=None, blocked=()):
        self.session, self.blocked, self.failed, self.interrupt = session, set(blocked), {}, None
        self.traps = set()  # places one gets to and not back from
        self.around, self.asked = {}, []  # monster -> how much longer than the straight line its way is

    def way_length(self, mob, now, longest=4000.0):
        world = self.session.world
        self.asked.append(mob)
        e = world.char.radar.entries.get(mob) or world._ignored_entries.get(mob)
        return None if (e["x"], e["y"]) in self.blocked else self.session.distance(e["x"], e["y"]) + self.around.get(mob, 0)

    melee = True

    def rooted(self):
        return False

    def clear(self, mob):
        return True

    def comes_back(self, spot):
        return (spot.x, spot.y) not in self.traps


class FakeFighter:
    def __init__(self, session=None, blocked=()):
        self.approach = FakeApproach(session, blocked)
        self.cfg = SimpleNamespace(others_mob_s=10.0, buff_potions=True)
        self.ticks = 0

    def attackers(self, now=None):
        return []

    def needs_rest(self):
        return False

    def loot_near(self):
        return []

    def leave_raid(self, now, stop=None):
        return False

    def tick(self, now):
        self.ticks += 1


class FakeGeo:
    def height_near(self, x, y, z):
        return None

    def find_path(self, start, goal, danger=()):
        return [goal]


def attack(attacker: int, target: int) -> bytes:
    """An Attack packet as parse_attack reads it: attacker, first hit, attacker x/y/z, no further hits, target x/y/z."""
    return bytes([G.ATTACK]) + struct.pack("<i", attacker) + struct.pack("<iiB", target, 30, 0) + struct.pack("<iii", 0, 0, 0) \
        + struct.pack("<H", 0) + struct.pack("<iii", 0, 0, 0)


def make(way="follow", role="tank", blocked=()):
    s = FakeSession()
    play = PartyPlay(s, FakeFighter(s, blocked), SimpleNamespace(geomap=FakeGeo(), move_to=lambda *a, **k: True),
                     way=way, leader="Healer", role=role, healer="Healer", tuning=dict(DEFAULTS))
    return s, play


class AskedRestTest(unittest.TestCase):
    """Outside a dungeon: down for the others with its own HP and MP full."""

    def setUp(self):
        self.s, self.play = make(way="lead", role="dps")
        self.s.world.sitting, self.whole = True, False
        self.play.fighter.needs_rest = lambda: self.s.world.sitting  # as the real one: who sits is looked after
        self.play.rooms = SimpleNamespace(
            asked_rest=time.time(), said=[], kept=None, tick=lambda now: False, own_rest=lambda on: None,
            rests_as_asked=lambda now: not self.whole, sit=self.sit)

    def sit(self, down, now=None):
        if down != self.s.world.sitting:
            self.s.world.sitting = down
            self.s.sent.append(STAND)

    def test_it_stays_down_until_all_are_whole(self):
        """2026-12-26: the mage got up (whole itself) and sat down (the healer was not) for over a minute."""
        now = self.play.rooms.asked_rest
        for i in range(1, 20):
            self.play.tick(now + i)
            self.assertEqual(self.play.note, "rests (asked)")
        self.assertEqual((self.play.fighter.ticks, self.s.sent), (0, []), "neither up nor down again")
        self.whole = True
        self.play.tick(now + 20)
        self.assertEqual((self.play.fighter.ticks, self.play.rooms.asked_rest), (1, 0.0), "its own rest gets it up")

    def test_go_on_ends_it(self):
        now = self.play.rooms.asked_rest
        self.play.waiting.told_to_go_after = lambda since: True
        self.play.tick(now + 1)
        self.assertEqual((self.play.fighter.ticks, self.play.rooms.asked_rest), (1, 0.0))

    def test_a_fight_comes_before_it(self):
        self.s.mob(10, 300, 0)
        now = self.play.rooms.asked_rest
        self.play.listen(attack(10, HEALER), now + 1)
        self.play.tick(now + 1)
        self.assertEqual((self.play.note, self.play.fighter.ticks), ("fight", 1))


class GuardTest(unittest.TestCase):
    def test_hidden_monster_on_the_healer_is_taken_at_once_even_sitting(self):
        s, play = make()
        s.mob(10, 300, 0, name="Lith Scout", hidden=True)  # kept off the radar a moment ago
        s.world.sitting = True
        now = time.time()
        play.listen(attack(10, HEALER), now)
        play.tick(now)
        self.assertIn(10, s.char.radar.entries, "back on the radar")
        self.assertIn(STAND, s.sent)
        self.assertIn(USE_SKILL, s.sent)
        self.assertEqual(s.world.target_id, 10)
        self.assertEqual(play.wanted(now), {10}, "the model sees only the monster on the healer")

    def test_aggression_goes_round_the_monsters_on_the_healer(self):
        s, play = make()
        s.mob(10, 300, 0)
        s.mob(11, 250, 50)
        now = time.time()
        play.listen(attack(10, HEALER), now)
        play.listen(attack(11, HEALER), now + 0.1)
        play.tick(now + 0.2)
        first = s.world.target_id
        play.tick(now + 1.5)  # Aggression again a moment later: the other one
        self.assertEqual({first, s.world.target_id}, {10, 11})

    def test_without_aggression_it_attacks(self):
        s, play = make(role="dps")
        s.mob(10, 300, 0)
        now = time.time()
        play.listen(attack(10, HEALER), now)
        play.tick(now)
        self.assertNotIn(USE_SKILL, s.sent)
        self.assertIn(packets.build_attack_request(10, 0, 0, -5000), s.sent)

    def test_a_monster_on_the_character_alone_is_no_threat(self):
        s, play = make()
        s.mob(10, 50, 0)
        now = time.time()
        play.listen(attack(10, ME), now)
        self.assertEqual(play.threats(now), [])


class LeadTest(unittest.TestCase):
    def test_pulls_the_nearest_on_foot_by_the_healer(self):
        s, play = make(way="lead", blocked={(200, 150)})
        s.position = (-600, 0, -5000)
        s.mob(10, 200, 150, name="Behind a wall")  # nearest the healer, but no way
        s.mob(11, 500, 0, name="Reachable")
        s.mob(12, -1000, 0, name="Near me")  # near the character, past pull_radius of the healer
        s.mob(13, 300, 0, z=-3300, name="Above ground")
        play.tick(time.time())
        self.assertEqual(play.pull, 11)
        self.assertGreater(play._skip.get(10, 0.0), time.time(), "the walled one is given up for a while")

    def test_one_just_come_into_sight_is_not_pulled(self):
        s, play = make(way="lead")
        s.mob(11, 500, 0)
        s.unnoticed = {11}
        play.tick(time.time())
        self.assertEqual(play.pull, 0)
        s.unnoticed = set()
        play.tick(time.time())
        self.assertEqual(play.pull, 11)

    def test_nothing_new_while_one_is_on_its_way(self):
        """2026-12-31: 22 of 82 who died on a walk were on their way after the one in front, thousands behind it."""
        s, play = make(way="lead")
        s.mob(11, 500, 0)
        s.party.members[77] = {"name": "Late", "class_id": 9, "pos": (3000, 0, -5000), "cur_hp": 500, "max_hp": 500}
        now = time.time()
        play.tick(now)
        self.assertEqual((play.pull, play.note), (0, "waits for one on the way"))
        self.assertEqual(play._straggler(now + STRAGGLE_S + 1), "", "not for ever")
        self.assertEqual(play._straggler(now + STRAGGLE_S + STRAGGLE_AGAIN_S + 1), "Late")
        for at, hp, town in (((400, 0, 0), 500, False), ((9000, 0, 0), 500, False), ((3000, 0, 0), 0, False), ((3000, 0, 0), 500, True)):
            s.party.members[77].update(pos=at, cur_hp=hp)
            play._late, play.in_a_town = {}, lambda x, y, town=town: town
            self.assertEqual(play._straggler(now), "", (at, hp, town))

    def test_rests_when_the_room_is_clear(self):
        s, play = make(way="lead")
        s.char.cur_mp = 50  # a quarter
        s.mob(11, 2500, 0)  # outside the room
        play.tick(time.time())
        self.assertEqual(play.pull, 0)

    def test_the_far_end_of_the_room_before_a_rest(self):
        s, play = make(way="lead")
        said = []
        play.say = said.append
        s.char.cur_mp = 50  # a quarter: it would sit in a clear room
        s.mob(11, 1500, 0)  # past the pull radius, within the room
        play.tick(time.time())
        self.assertEqual(play.pull, 11)
        self.assertEqual(said, [], "the target is not announced: the party sees it")

    def test_the_directive_radius_is_not_stretched(self):
        s, play = make(way="lead")
        play._radius = 1000.0
        s.mob(11, 1500, 0)
        play.tick(time.time())
        self.assertEqual(play.pull, 0)

    def field(self, middle, radius, at, healer):
        s, play = make(way="lead")
        s.position, s.players[HEALER] = at, healer
        play._radius, play.field, play._field_from = radius, Point(*middle), Point(*middle)
        return s, play

    def test_the_field_does_not_wander_with_the_party(self):
        """2026-12-27: a field of 2500 was measured from the party; it hunted its way to the rim of a crater."""
        s, play = self.field((0, 0, -5000), 1000.0, (1100, 0, -5000), (1100, 0))
        for step, x in enumerate((1700, 1990, 2600)):
            s.mob(20 + step, x, 0)
            play.pull = 0
            play.tick(time.time())
            self.assertEqual(play.pull, 20 + step if x < 2000 else 0, x)
            s.npcs[20 + step].dead = step < 2
        self.assertLessEqual(play.field.distance(0, 0), 1000.0)
        self.assertIn(play.refused[0][1], ("far", "field"))

    def test_a_monster_that_leaves_the_field_is_let_go(self):
        s, play = self.field((0, 0, -5000), 1000.0, (900, 0, -5000), (900, 0))
        s.mob(12, 700, 0)
        now = time.time()
        play.tick(now)
        self.assertEqual(play.pull, 12)
        s.char.radar.entries[12]["x"] = 1300  # a little past the edge: goes on
        play.tick(now + 1)
        self.assertEqual(play.pull, 12)
        s.char.radar.entries[12]["x"] = 1500
        play.listen(attack(12, HEALER), now + 2)
        play._keep_pull(now + 2)
        self.assertEqual(play.pull, 12, "it hits one of the party: fought wherever it is")
        play.fight.seen.on_us.clear()
        play._keep_pull(now + 3)
        self.assertEqual(play.pull, 0)

    def test_the_field_goes_to_the_monsters_just_past_its_edge(self):
        """2026-12-28: a tank told to fight in 2500 around a point stood 31 s and 181 s, "no monsters", eight in sight."""
        for at, healer, mobs in (
                ((61300, 162268, -3024), (61269, 162022), [(62141, 161857, -3144), (62090, 161735, -3120), (62992, 162198, -3248)]),
                ((60092, 162450, -2944), (60519, 162066), [(61810, 162053, -3096), (61817, 162083, -3096), (62974, 162030, -3296)])):
            s, play = self.field((59200, 162600, -2872), 2500.0, at, healer)
            for i, (x, y, z) in enumerate(mobs):
                s.mob(10 + i, x, y, z=z)
            play.tick(time.time())
            self.assertIn(play.pull, (10, 11), at)
            self.assertTrue(any(n["kind"] == "field_moved" for n in s.notes))

    def test_too_long_a_way_is_far_and_not_no_way(self):
        """2026-12-28: monsters with a way just over 4000 were left out for two minutes as "no way" while the party came nearer."""
        s, play = self.field((0, 0, -5000), 5000.0, (0, 0, -5000), (0, 0))
        way = play.fighter.approach
        s.mob(11, 3000, 0)
        way.around[11] = 1100  # 4100 on foot
        now = time.time()
        play.tick(now)
        self.assertEqual((play.pull, play.refused[0][1], play._skip), (0, "far", {}))
        self.assertFalse(any(n["kind"] == "pull_given_up" for n in s.notes))
        play.tick(now + 1)
        self.assertEqual((way.asked.count(11), play.refused[0][1]), (1, "far"), "the way is not searched every tick")
        s.position, s.players[HEALER] = (300, 0, -5000), (300, 0)  # 3800 on foot
        play.tick(now + 6)
        self.assertEqual(play.pull, 11)

    def test_a_monster_past_the_longest_way_is_far_without_a_search(self):
        s, play = self.field((0, 0, -5000), 5000.0, (0, 0, -5000), (0, 0))
        s.mob(11, 4200, 0)
        play.tick(time.time())
        self.assertEqual((play.pull, play.refused[0][1], play.fighter.approach.asked), (0, "far", []))

    def test_a_detour_is_still_no_way(self):
        s, play = self.field((0, 0, -5000), 5000.0, (0, 0, -5000), (0, 0))
        s.mob(11, 1000, 0)
        play.fighter.approach.around[11] = 3500
        now = time.time()
        play.tick(now)
        self.assertEqual((play.pull, play.refused[0][1]), (0, "no_way"))
        self.assertGreater(play._skip[11], now + 100)

    def test_the_field_stays_while_there_is_something_on_it(self):
        s, play = self.field((0, 0, -5000), 1000.0, (900, 0, -5000), (900, 0))
        s.mob(11, 1100, 0)
        s.mob(12, 100, 0)
        play.tick(time.time())
        self.assertEqual((play.pull, play.field), (12, Point(0, 0, -5000)))

    def test_the_field_comes_to_the_fight_of_a_member(self):
        s, play = self.field((0, 0, -5000), 1000.0, (900, 0, -5000), (900, 0))
        s.mob(11, 1400, 0)
        play.listen(attack(11, HEALER), time.time())
        play.tick(time.time())
        self.assertAlmostEqual(play.field.x, 401, delta=2)

    def test_the_word_to_go_on_brings_the_field_to_the_party(self):
        s, play = self.field((0, 0, -5000), 1000.0, (1500, 0, -5000), (1500, 0))
        play._field_word = 100.0
        play.waiting.told_to_go_after = lambda at: at < 200.0
        play._field_to_the_word(300.0, play._party_spot())
        self.assertAlmostEqual(play.field.x, 501, delta=2)

    def test_a_slope_is_no_other_floor(self):
        """2026-12-28 13:24-13:28: 235 s on a hill, ten monsters 1700 off and 650 lower on the same open ground."""
        s, play = make(way="lead")
        s.position, s.players[HEALER] = (63669, 162897, -2736), (63638, 163083)
        play._radius = 3500.0
        s.mob(11, 63610, 161233, z=-3384)
        play.tick(time.time())
        self.assertEqual(play.pull, 11)
        s, play = make(way="lead", blocked={(1600, 0)})
        s.mob(11, 1600, 0, z=-4400)
        s.mob(12, 700, 0, z=-4500)
        play.tick(time.time())
        self.assertEqual(play.pull, 0, "no way up there, and one so steeply above")

    def test_the_reason_is_told_and_written_down(self):
        """2026-12-28: «мобів нема» with eight monsters in sight."""
        def told(*mobs, crowded=False):
            s, play = make(way="lead")
            said = []
            play.say = lambda text, holds=None: said.append(text)
            for i, (x, z, level) in enumerate(mobs):
                s.mob(10 + i, x, 0, z=z)
                s.char.radar.entries[10 + i]["level"] = level
            s.char.level = 45
            if crowded:
                play._out_of_camps = lambda found, home: []
            now = time.time()
            play.waiting._since = now - 60.0
            play.tick(now)
            return said, [n["why"] for n in s.notes if n["kind"] == "nothing_pulled"], play.pull

        self.assertEqual(told(), (["поруч нікого"], [], 0))
        self.assertEqual(told((700, -5000, 45), crowded=True), (["там забагато агресивних"], [{"camp": 1}], 0))
        self.assertEqual(told((700, -4000, 45)), (["моби є, але на іншій висоті"], [{"floor": 1}], 0))
        self.assertEqual(told((5000, -5000, 45)), (["моби є, але далеко"], [{"far": 1}], 0))
        self.assertEqual(told((700, -5000, 70)), (["ті моби нам зависокі"], [{"strong": 1}], 0))

    def test_off_the_field_with_nothing_to_fight_it_goes_back(self):
        s, play = make(way="lead")
        went = []
        play.nav.move_to = lambda to, **k: went.append(to)
        play._radius, play.field = 1000.0, Point(3000, 0, -5000)
        play.tick(time.time())
        self.assertEqual(went, [play.field])
        play.field = Point(500, 0, -5000)
        play.tick(time.time())
        self.assertEqual(len(went), 1, "on it already")

    def test_a_monster_in_a_hole_is_not_pulled(self):
        s, play = make(way="lead")
        s.mob(10, 300, 0)
        s.mob(11, 500, 0)
        play.fighter.approach.traps = {(300, 0)}
        play.tick(time.time())
        self.assertEqual(play.pull, 11)

    def test_a_pull_never_reached_is_given_up(self):
        s, play = make(way="lead")
        s.mob(11, 500, 0)
        now = time.time()
        play.tick(now)
        self.assertEqual(play.pull, 11)
        play.tick(now + DEFAULTS["pull_timeout_s"] + 1)
        self.assertNotEqual(play.pull, 11)
        self.assertGreater(play._skip.get(11, 0.0), now)


class TankRoleTest(unittest.TestCase):
    """A tank in a party spends its MP on holding the monsters and does not sit for it."""

    KNOWN = {18, AGGRESSION, 92, 110, 82, 70, 49, 196, 45}

    def _tank(self, mp=200, **kw):
        s, play = make(**kw)
        s.char.class_id, s.char.cur_mp = 5, mp
        s.char.skills = [{"id": k, "level": 21 if k == AGGRESSION else 9} for k in sorted(self.KNOWN)]  # level 46
        s.encoder._known_skills = set(self.KNOWN)
        return s, play

    def _offered(self, s, play):
        play._mp_budget()
        return self.KNOWN - s.encoder.excluded_skills

    def test_the_model_casts_only_the_part_of_a_tank(self):
        s, play = self._tank()
        self.assertEqual(self._offered(s, play), {92, 82}, "no damage, no heal; the hate is the guard's")
        s.char.buffs = [{"skill_id": 82}]
        self.assertEqual(self._offered(s, play), {92}, "not again while it is on")
        s.char.buffs = []
        s.char.cur_hp = 200
        self.assertEqual(self._offered(s, play), {92, 82, 110}, "about to die")
        s.char.cur_hp, s.char.cur_mp = 1000, 80
        self.assertEqual(self._offered(s, play), set(), "the rest of the MP is for the guard's hate")

    def test_a_nuker_casts_down_to_the_last_of_its_mp(self):
        s, play = self._tank(mp=100)
        s.char.class_id = 27
        self.assertEqual(self._offered(s, play), self.KNOWN)

    def test_others_and_the_lone_keep_their_skills(self):
        s, play = self._tank()
        play.tuning["tank_role_only"] = 0
        self.assertEqual(self._offered(s, play), self.KNOWN)
        s, play = self._tank()
        s.party.members.clear()
        self.assertEqual(self._offered(s, play), self.KNOWN)
        s, play = self._tank(role="dps")
        self.assertEqual(self._offered(s, play), self.KNOWN - {18, AGGRESSION, 110})

    def test_no_rest_for_mp_but_for_hp(self):
        s, play = self._tank(mp=10, way="lead")
        play._rest_rules(time.time(), False)
        cfg = s.executor.cfg
        self.assertEqual((cfg.rest_mp, cfg.rest_until), (0.0, 0.0))
        self.assertFalse(play.recovering())
        s.char.cur_hp = 500
        play._rest_rules(time.time(), False)
        self.assertEqual((cfg.rest_mp, cfg.rest_hp, cfg.rest_until), (0.0, DEFAULTS["sit_below"], DEFAULTS["rest_until"]))
        self.assertTrue(play.recovering())

    def test_one_aura_for_two_around_one_aggression_for_one(self):
        now = time.time()
        for spots, skill in ((((100, 0), (0, 100)), 18), (((100, 0), (400, 0)), AGGRESSION), (((100, 0),), AGGRESSION)):
            s, play = self._tank()
            for i, spot in enumerate(spots):
                s.mob(10 + i, *spot)
                play.listen(attack(10 + i, HEALER), now)
            play.tick(now)
            hates = [p for p in s.sent if p in (packets.build_use_skill(18), USE_SKILL)]
            self.assertEqual(hates, [packets.build_use_skill(skill)], spots)

    def test_no_hate_for_one_that_comes_already(self):
        s, play = self._tank()
        s.mob(10, 300, 0)
        now = time.time()
        play.listen(attack(10, HEALER), now)
        s.tracker.tracks[10] = SimpleNamespace(follows=ME)
        play.tick(now)
        self.assertNotIn(USE_SKILL, s.sent)


class HoldTest(unittest.TestCase):
    def test_guard_in_hold(self):
        s, play = make(way="hold")
        play.anchor = Point(0, 0, -5000)
        s.mob(10, 300, 0)
        now = time.time()
        play.listen(attack(10, HEALER), now)
        play.tick(now)
        self.assertIn(USE_SKILL, s.sent)

    def test_guard_without_mp_hits_the_monster_and_leaves_the_loot(self):
        s, play = make(way="hold")
        play.anchor = Point(0, 0, -5000)
        s.char.cur_mp = 2  # no Aggression
        s.mob(10, 300, 0)
        s.world.pending_loot = [{"object_id": 77, "x": 0, "y": 0}]
        seen = []
        play.fighter.tick = lambda now: seen.append(list(s.world.pending_loot))
        now = time.time()
        play.listen(attack(10, HEALER), now)
        play.tick(now)
        self.assertNotIn(USE_SKILL, s.sent)
        self.assertTrue(any(p[2] == packets.build_attack_request(10, 0, 0, 0)[2] for p in s.sent))
        self.assertEqual(seen, [[]])  # no loot while the monster is on the healer
        self.assertEqual([i["object_id"] for i in s.world.pending_loot], [77])  # and it is kept for later
        s.sent.clear()
        play.tick(now + 3.0)  # taken but not dead: hit again
        self.assertTrue(s.sent)

    def test_a_spot_behind_a_wall_is_given_up(self):
        s, play = make(way="hold")
        walks = []
        play.nav = SimpleNamespace(interrupted=False, move_to=lambda *a, **k: walks.append(a) or False)
        play.anchor = Point(500, 0, -5000)
        for _ in range(5):
            play._hold(lambda: False)
        self.assertEqual(len(walks), 2)
        self.assertEqual((play.anchor.x, play.anchor.y), (0, 0))

    def test_a_walk_back_that_was_stopped_does_not_count(self):
        s, play = make(way="hold")
        play.nav = SimpleNamespace(interrupted=True, move_to=lambda *a, **k: False)
        play.anchor = Point(500, 0, -5000)
        for _ in range(5):
            play._hold(lambda: False)
        self.assertEqual(play.anchor.x, 500)

    def test_no_attack_order_without_a_clear_line(self):
        s, play = make(way="hold", role="dps")
        s.mob(10, 300, 0)
        play.fighter.approach.clear = lambda mob: False
        now = time.time()
        play.listen(attack(10, HEALER), now)
        play.tick(now)
        self.assertEqual(s.world.target_id, 10)
        self.assertNotIn(packets.build_attack_request(10, 0, 0, -5000), s.sent)


class LeadToHealerTest(unittest.TestCase):
    """A leading tank goes to a healer that walked on, not to one in a town."""

    def test_lead_goes_to_a_healer_that_walked_on(self):
        s, play = make(way="lead")
        walks = []
        play.nav.move_to = lambda *a, **k: walks.append(a[0]) or True
        s.players.clear()
        s.party.members[HEALER]["pos"] = (1500, 0, -5000)  # the player went ahead, past healer_near
        play.tick(time.time())
        self.assertEqual([(p.x, p.y) for p in walks], [(1500, 0)])
        self.assertIn("goes to the healer", play.note)

    def test_lead_does_not_follow_a_healer_in_town(self):
        s, play = make(way="lead")
        walks = []
        play.nav.move_to = lambda *a, **k: walks.append(a[0]) or True
        s.players.clear()
        s.party.members[HEALER]["pos"] = (20000, 0, -3000)
        play.tick(time.time())
        self.assertEqual(walks, [])


class TakenTest(unittest.TestCase):
    def test_the_journal_tells_how_long_a_monster_was_in_sight(self):
        s = FakeSession()
        s.sighted, s._noticed = {10: 100.0}, {10: 101.5}
        s.mob(10, 300, 0)
        play = PartyPlay(s, FakeFighter(s), None, "lead", tuning=dict(DEFAULTS))
        play.fight.note_taken(10, 104.0)
        play.fight.note_taken(10, 109.0)
        taken = [n for n in s.notes if n["kind"] == "taken"]
        self.assertEqual([(n["sighted_at"], n["noticed_at"], n["taken_at"], n["pause_s"], n["far"]) for n in taken],
                         [(100.0, 101.5, 104.0, 4.0, 300)])
        play._engage(10)
        self.assertEqual(len([n for n in s.notes if n["kind"] == "taken"]), 1)


class CasterStrikesTest(unittest.TestCase):
    """2026-12-29: the party play sent mages to strike past the rule of the model, no staff while a spell is ready."""

    @classmethod
    def setUpClass(cls):
        skill_data.load_skill_data()

    def make(self, class_id=10, mp=200, reuse=0.0, skills=(1177, 1027)):
        s = FakeSession()
        s.char.class_id, s.char.cur_mp = class_id, mp
        e = s.encoder
        e.caster_classes = frozenset({10, 25, 38})
        e._own_slots = {i: skill_data.get_skill_info(k, 1) for i, k in enumerate(skills)}
        e._cooldown_until = {1177: time.time() + reuse}
        e._skill_usable = lambda skill, now: e._cooldown_until.get(skill, 0.0) <= now
        s.mob(10, 40, 0)
        s.world.target_id, s.world.target_alive = 10, lambda: True
        s.world.cast_until = s.world.last_hit_at = 0.0
        return s, PartyPlay(s, FakeFighter(s), None, "lead", tuning=dict(DEFAULTS))

    def struck(self, s):
        return packets.build_attack_request(10, *s.position) in s.sent

    def test_no_blow_with_a_spell_ready(self):
        for case, blow in (({}, False), ({"reuse": 5.0}, True), ({"mp": 0}, True), ({"skills": (1027,)}, True), ({"class_id": 0}, True)):
            with self.subTest(**case):
                s, play = self.make(**case)
                play._keep_hitting(time.time(), {10})
                self.assertEqual(self.struck(s), blow)
                s, play = self.make(**case)
                play._engage(10)
                self.assertEqual(self.struck(s), blow)
                self.assertEqual(s.world.target_id, 10, "the target in any case")

    def test_a_blow_asked_for_is_struck(self):
        s, play = self.make()
        play._engage(10, strike=True)
        self.assertTrue(self.struck(s))


if __name__ == "__main__":
    unittest.main()


class LeaderAwayTest(unittest.TestCase):
    def test_a_far_leader_is_not_walked_after(self):
        s, play = make()
        walks = []
        play.nav.move_to = lambda *a, **k: walks.append(a[0]) or True
        s.players.clear()
        s.party.members[HEALER]["pos"] = (20000, 0, -3000)  # scrolled to a town
        s.position = (500, 500, -5000)
        play.tick(time.time())
        self.assertEqual(walks, [])
        self.assertIn("away", play.note)
        self.assertEqual((play.anchor.x, play.anchor.y), (500, 500))


class SpoilerTest(unittest.TestCase):
    """The spoiler spoils the monster it fights until the server says so, then sweeps it when it dies."""

    def test_spoil_then_sweep(self):
        from l2_agent.mind.party_play import SPOIL, SWEEPER

        s = FakeSession()
        s.char.skills = [{"id": SPOIL}, {"id": SWEEPER}]
        s.system_messages = []
        s.mob(7, 100, 0)
        s.npcs[7].x, s.npcs[7].y, s.npcs[7].z = 100, 0, -5000
        s.world.target_id = 7
        s.world.target_alive = lambda: 7 in s.npcs and not s.npcs[7].dead
        fighter = FakeFighter()
        fighter.did = []
        play = PartyPlay(s, fighter, SimpleNamespace(geomap=FakeGeo()), "follow", leader="Healer", role="spoiler")
        now = time.time()
        self.assertTrue(play._spoiler(now))  # first cast, the fight waits
        self.assertEqual(s.sent, [packets.build_use_skill(SPOIL)])
        s.system_messages.append((now + 1.0, 612))
        self.assertFalse(play._spoiler(now + 3.5))  # spoiled: the fight goes on
        self.assertEqual(s.sent.count(packets.build_use_skill(SPOIL)), 1)
        s.npcs[7].dead = True
        self.assertTrue(play._spoiler(now + 5.0))
        self.assertIn(packets.build_use_skill(SWEEPER), s.sent)
        del s.npcs[7]  # the corpse is gone
        self.assertFalse(play._spoiler(now + 7.0))
        self.assertEqual(play._spoils, {})


class OtherPartiesTest(unittest.TestCase):
    """2026-12-30: three parties in the Ruins of Agony ran after the same monsters, blow for blow."""

    THEIR_TANK, THEIR_ROGUE = 501, 502

    def ground(self, *mobs):
        s, play = make(way="lead")
        s.players |= {self.THEIR_TANK: (900, 0), self.THEIR_ROGUE: (950, 50)}
        for oid, x in mobs:
            s.mob(oid, x, 0)
        s.mob(99, 960, 0)
        return s, play

    def test_a_monster_another_party_began_with_is_left_to_it(self):
        s, play = self.ground((11, 500))
        now = time.time()
        play.tick(now)
        self.assertEqual(play.pull, 11)
        play.listen(attack(self.THEIR_TANK, 11), now + 1)
        s.mob(12, -600, 0)
        play._keep_pull(now + 1.1)
        self.assertEqual((play.pull, 11 in s.world.ignored), (0, True), "the real world drops the target with it")
        self.assertTrue(any(n["kind"] == "pull_given_up" for n in s.notes))
        play._choose_pull(now + 1.2)
        self.assertEqual(play.pull, 12)

    def test_ours_stays_ours_when_they_join_in(self):
        s, play = self.ground((11, 500))
        now = time.time()
        play.tick(now)
        play.listen(attack(HEALER, 11), now + 1)
        play.listen(attack(self.THEIR_TANK, 11), now + 1.5)
        play._keep_pull(now + 2)
        self.assertEqual(play.pull, 11)
        self.assertFalse(play.theirs(11, now + 2))

    def test_what_hits_us_is_fought_whoever_began(self):
        s, play = self.ground((11, 500))
        now = time.time()
        play.listen(attack(self.THEIR_TANK, 11), now)
        self.assertTrue(play.theirs(11, now + 0.1))
        play.listen(attack(11, HEALER), now + 1)
        self.assertFalse(play.theirs(11, now + 1.1))

    def test_a_monster_that_came_back_is_a_new_one(self):
        s, play = self.ground((11, 500))
        now = time.time()
        play.listen(attack(self.THEIR_TANK, 11), now)
        self.assertFalse(play.theirs(11, now + 60))
        play.listen(attack(HEALER, 11), now + 60)
        play.listen(attack(self.THEIR_TANK, 11), now + 61)
        self.assertFalse(play.theirs(11, now + 62))

    def test_a_party_takes_the_next_one_on_its_own_side(self):
        s, play = self.ground((11, 650), (12, -700))
        now = time.time()
        play._choose_pull(now)
        self.assertEqual(play.pull, 11, "those who only stand there take nothing")
        play.pull = 0
        play.listen(attack(self.THEIR_TANK, 99), now)
        play._choose_pull(now + 1)
        self.assertEqual(play.pull, 12)
        play.pull = 0
        s.npcs[12].dead = True
        play._choose_pull(now + 2)
        self.assertEqual(play.pull, 11, "nothing else is left")

    def test_two_parties_at_one_spot_part(self):
        """Both see the last monster die at the same moment; each of the next ones is of one party only."""
        now, picks = time.time(), []
        for me, healer, other in (((0, 0, -5000), (60, 0), (200, 40)), ((200, 40, -5000), (180, 90), (0, 0))):
            s, play = make(way="lead")
            s.position, s.players = me, {HEALER: healer, self.THEIR_TANK: other}
            for oid, x, y in ((11, 500, 60), (12, -650, 0), (99, 100, 0)):
                s.mob(oid, x, y)
            play.listen(attack(self.THEIR_TANK, 99), now)
            s.npcs[99].dead = True
            play._choose_pull(now + 1)
            picks.append(play.pull)
        self.assertEqual(picks, [12, 11])

    def stand(self, s, play, now, seconds, *who):
        """So many seconds beside others who strike a monster every five; whether the spot is theirs at the end."""
        held = False
        for i in range(0, seconds, 5):
            for p in who:
                play.listen(attack(p, 99), now + i)
            held = play.strangers.hold_the_spot(now + i)
        return held

    def test_who_was_here_first_holds_the_spot(self):
        now = time.time()
        s, play = self.ground()
        self.assertFalse(self.stand(s, play, now, 40, self.THEIR_TANK), "somebody passes by")
        self.assertTrue(self.stand(s, play, now + 40, 60, self.THEIR_TANK))
        self.assertFalse(play.strangers.hold_the_spot(now + 400), "they are gone")
        s, play = self.ground()
        self.stand(s, play, now, 300)
        self.assertFalse(self.stand(s, play, now + 300, 200, self.THEIR_TANK), "we were here first")
        s.position = (4000, 0, -5000)  # ... and now we come to where they are
        s.players |= {self.THEIR_TANK: (4300, 0), self.THEIR_ROGUE: (4350, 0)}
        play.strangers._met.clear()
        self.assertTrue(self.stand(s, play, now + 500, 100, self.THEIR_TANK))

    def test_a_lone_hunter_and_our_clan_hold_nothing(self):
        now = time.time()
        s, play = self.ground()
        del s.players[self.THEIR_ROGUE]
        self.assertFalse(self.stand(s, play, now, 200, self.THEIR_TANK))
        s, play = self.ground()
        s.char.clan_id = 7
        s.player_info |= {p: {"name": "x", "clan_id": 7} for p in (self.THEIR_TANK, self.THEIR_ROGUE)}
        self.assertFalse(self.stand(s, play, now, 200, self.THEIR_TANK))

    def test_one_that_attacks_the_character_is_fought_whoever_began(self):
        s, play = self.ground((11, 500))
        now = time.time()
        play.listen(attack(self.THEIR_TANK, 11), now)
        s.char.radar.entries[11]["attacking_me_until"] = now + 5
        self.assertFalse(play.theirs(11, now + 1))

    def test_the_members_leave_it_too(self):
        s, play = self.ground((11, 300))
        play.way = "follow"
        now = time.time()
        s.player_targets[HEALER] = (11, now)
        self.assertIn(11, play.wanted(now))
        play.listen(attack(self.THEIR_TANK, 11), now + 1)
        self.assertNotIn(11, play.wanted(now + 2))


class AfterwardsTest(unittest.TestCase):
    def test_the_play_leaves_no_question_of_its_own_behind(self):
        """Its ``stop`` holds for ever once the mode is another one: it ended every walk of the lone hunter at once."""
        s, play = make()
        s.listeners, s.encoder = [], SimpleNamespace(excluded_skills=frozenset())
        s.executor = SimpleNamespace(cfg=SimpleNamespace(rest_mp=0.3, rest_hp=0.5, rest_until=0.9))
        asked = []

        def tick(now, stop):
            play.fighter.approach.interrupt = stop
            asked.append(play.fighter.approach.interrupt)
        play.tick, s.pump = tick, lambda _s: None
        self.assertEqual(play.run(lambda: bool(asked), 5.0), "stopped")
        self.assertIsNone(play.fighter.approach.interrupt)

"""
The way to a pet: the quests 419 and 420 played through the server's own scripts (:mod:`tests.java_quest`), and who wants which.

Run from ``l2_agent/``: ``python -m unittest tests.test_pet_quests``.
"""

import time
import unittest
from collections import Counter
from types import SimpleNamespace
from unittest.mock import patch

from l2_agent.hunting import HuntResult
from l2_agent.knowledge import Point
from l2_agent.market.desk import MarketDesk
from l2_agent.market.stock import StockPolicy
from l2_agent.persona import MOTIVES, TRAITS, Mood, Persona
from l2_agent.pets import quests as q
from l2_agent.pets.care import PetCare
from l2_agent.pets.choice import PetChoice
from l2_agent.pets.desk import PetDesk
from l2_agent.pets.goods import PetGoods
from l2_agent.pets.taste import HATCHLINGS, STAR, TWILIGHT, WIND, WOLF, PetTaste
from l2_agent.pets.trees import GHOST, TREES, FairyTrees
from l2_agent.pets.wish import PetWish
from l2_agent.playsim.pets import PetWorld
from l2_agent.quests import QuestRunner
from tests.java_quest import Body
from tests.test_second_quests import PLACES, Game

#: a class of each race, and the list and the proof Martin has for it
RACES = {1: 3418, 19: 3419, 32: 3420, 45: 3421, 54: 3422}


def player(**known) -> Persona:
    """The typical player, but for ``known``."""
    return Persona({t: known.get(t, 0.5) for t in TRAITS}, {m: known.get(m, 0.5) for m in MOTIVES})


class PetGame(Game):
    """A character at the quests for a pet."""

    def __init__(self, seed: int = 1, class_id: int = 1, level: int = 40, bag: dict | None = None):
        super().__init__(SimpleNamespace(base=class_id, quest_ids=(419, 420, 421), script="ElfHumanFighterChange1"), seed, level,
                         {57: 1_000_000, **(bag or {})})
        self.adena, self.party, self.hunted, self.visited = 1_000_000, None, Counter(), []
        # actions under way already: nothing to record
        self.journal = SimpleNamespace(_stack=[SimpleNamespace(kind="pet_quest")])
        self.knowledge.nearest_spawn = lambda npc, *a: SimpleNamespace(npc=npc) if npc in PLACES else None
        self.runner = QuestRunner(self, SimpleNamespace(visit=self.visit, go_to_npc=lambda npc: npc in PLACES, scope=None, fare=lambda spawn: 0,
                                                        interrupted=False),
                                  SimpleNamespace(follow=self.follow, choose=self.choose),
                                  SimpleNamespace(alone=True, go_to_monsters=lambda monsters, interrupt=None: object()))
        self.runner.refresh = lambda timeout=0.0: self.quests
        self.runner.hunt_spread = self.hunt_spread
        self.runner.hard_npc = lambda npc, bold=0: False

    @property
    def char(self):
        return SimpleNamespace(class_id=self.player.player_class.class_id, level=self.player.level, skills=[],
                               items=[{"item_id": i, "object_id": i, "count": n, "enchant": self.player.enchants.get(i, 0)}
                                      for i, n in self.player.bag.items()])

    def visit(self, npc_id):
        self.visited.append(npc_id)
        return super().visit(npc_id)

    def hunt_spread(self, facts, until, timeout, max_deaths=5, spot_s=0.0, spoil=()) -> HuntResult:
        self.fighter = SimpleNamespace(each_round=None)
        end = self.world_.now + timeout
        while not until() and self.world_.now < end:
            monster = self.world_.rng.choice(facts.kill_npcs)
            self.hunted[monster] += 1
            self.fight(Body(monster, self.position), until)
        return HuntResult(reason="done" if until() else "timeout")


class Clock:
    """The time of a fight that is played in no time."""

    def __init__(self):
        self.now = 1000.0

    def time(self) -> float:
        return self.now


class Grove:
    """The trees with a hatchling at them: a blow every two seconds, the tree strikes back, the guards fall to the owner."""

    def __init__(self, game: PetGame, blow: float = 40.0, hurts: float = 60.0):
        self.game, self.blow, self.hurts = game, blow, hurts
        self.clock, self.hp, self.ghosts, self.felled, self.at = Clock(), dict.fromkeys(TREES, 2200.0), 0, [], None
        self.strikes, self.lowest, self.hits, self.next_blow = None, 1.0, 0, 0.0
        self.pet = None
        self.control = control = SimpleNamespace(
            attack=self.attack, stop=self.stop, follow=lambda on=True: True, call=self.call, send_back=self.send_back)
        grove = self

        class Control(SimpleNamespace):
            pet = property(lambda _: grove.pet)
            kind = property(lambda _: SimpleNamespace(item=grove.game.player.summon.script_value) if grove.pet else None)
            obeys = property(lambda _: grove.pet is not None and grove.pet["hp"] > 0)

        self.control = Control(**vars(control))

        class Care(PetCare):
            health = property(lambda _: grove.pet["hp"] / 1700.0 if grove.pet else 1.0)

        care = Care(self.control, 0.5)
        care.drinks = lambda now: False
        game.world.char.radar.entries = {t: {"cur_hp": 2200.0, "max_hp": 2200.0} for t in TREES}
        game.find_npc = self.find
        game.pump = self.pump
        game.knowledge.spawn_points = lambda m, area=None: [Point(m * 10, 0, 0)]
        hunter = SimpleNamespace(must=False, go_to_monsters=self.go, hunt=self.hunt, fighter=SimpleNamespace(attackers=lambda: []),
                                 traveller=SimpleNamespace(walk=lambda *a, **k: True))
        self.trees = FairyTrees(hunter, SimpleNamespace(control=self.control, session=game, care=care, tick=self.mend))

    def go(self, monsters, interrupt=None):
        self.at, self.ghosts = monsters[0], 3
        self.game.player.place = (self.at * 10, 0, 0)
        self.clock.now += 300.0
        for tree in self.hp:
            self.hp[tree] = min(self.hp[tree] + 650.0, 2200.0)
            self.game.world.char.radar.entries[tree]["cur_hp"] = self.hp[tree]
        return object()

    def find(self, npc_id, near=None):
        if npc_id == GHOST:
            return SimpleNamespace(x=self.at * 10, y=0, z=0) if self.ghosts else None
        return SimpleNamespace(object_id=npc_id, x=npc_id * 10, y=0, z=0) if npc_id == self.at else self.game.world_.find(npc_id)

    def hunt(self, home, until, timeout, monsters):
        assert monsters == {GHOST}
        self.ghosts = 0

    def attack(self, target):
        assert not self.ghosts, "the guards are still there"
        self.strikes = self.pet["target_id"] = target

    def stop(self):
        self.strikes = None

    def mend(self, now, calm):
        self.pet["hp"] = min(self.pet["hp"] + 20.0, 1700.0)

    def pump(self, seconds):
        self.clock.now += seconds
        if self.strikes is None or self.clock.now < self.next_blow:
            return
        self.next_blow = self.clock.now + 2.0
        self.pet["attacking_until"] = self.clock.now + 1.0
        self.pet["hp"] -= 2 * self.hurts
        self.lowest = min(self.lowest, self.pet["hp"] / 1700.0)
        self.hits += 1
        self.hp[self.strikes] -= self.blow
        if self.hp[self.strikes] <= 0:
            self.felled.append(self.strikes)
        self.game.world.char.radar.entries[self.strikes]["cur_hp"] = self.hp[self.strikes]
        self.game.scripts[q.BIG_ADVENTURE].attacked(Body(self.strikes, self.game.position), by_servitor=True)

    def call(self, flute):
        self.pet = {"hp": 1700.0, "target_id": 0}
        self.game.player.summon = Body(1, self.game.position)
        self.game.player.summon.script_value = flute
        return True

    def send_back(self):
        self.pet = self.game.player.summon = None
        return True


def play(game: PetGame, quest: int, egg: q.Egg = q.EGGS[0], steps: int = 60) -> q.PetQuests:
    """To the end of the quest; fails when a step brings nothing."""
    pets = q.PetQuests(game.runner, lambda: egg, lambda goods: [game.player.bag.__setitem__(i, game.item_count(i) + n) for i, n in goods.items()])
    for n in range(steps):
        assert pets.advance(quest), f"step {n}: {pets.step(quest)} brought nothing"
        if quest not in game.quests:
            return pets
    raise AssertionError("no end to it")


class TheQuests(unittest.TestCase):
    def test_the_wolf_of_every_race(self):
        for class_id, paper in RACES.items():
            with self.subTest(class_id=class_id):
                game = PetGame(class_id=class_id, level=15)
                play(game, q.GET_A_PET)
                self.assertEqual(game.item_count(q.WOLF_COLLAR), 1)
                self.assertEqual(set(game.hunted), set(q.SLAYERS_LISTS[paper][1]))
                self.assertEqual(sum(game.hunted.values()), q.PROOFS)

    def test_the_friends_are_asked_once_and_again_after_a_login(self):
        game = PetGame()
        play(game, q.GET_A_PET)
        self.assertEqual([game.visited.count(f) for f in q.FRIENDS], [1, 1, 1])

    def test_a_wrong_answer_and_all_over(self):
        game = PetGame()
        pets = q.PetQuests(game.runner, lambda: q.EGGS[0], lambda goods: None)
        while not isinstance(pets.step(q.GET_A_PET), q.Exam):
            pets.advance(q.GET_A_PET)
        game.scripts[q.GET_A_PET].state.set("wrong", 1)  # one from an earlier try
        pets.advance(q.GET_A_PET)
        self.assertEqual(game.item_count(q.WOLF_COLLAR), 0)
        self.assertEqual(pets.step(q.GET_A_PET).npc_id, q.FRIENDS[0])
        while q.GET_A_PET in game.quests:
            pets.advance(q.GET_A_PET)
        self.assertEqual(game.item_count(q.WOLF_COLLAR), 1)

    def test_a_hatchling_by_every_egg(self):
        for egg in q.EGGS:
            with self.subTest(egg=egg.name):
                game = PetGame()
                play(game, q.LITTLE_WING, egg)
                self.assertEqual(sum(game.item_count(f) for f in q.FLUTES), 1)
                self.assertIn(egg.monster, game.hunted)

    def test_the_odds_of_the_eggs_are_the_servers(self):
        script = PetGame().scripts[q.LITTLE_WING]
        for egg in q.EGGS:
            got = Counter()
            for _ in range(1000):
                script.player.bag = {egg.egg: 1}
                script.script.call("giveRandomPet", script.player, False)
                got.update(q.FLUTES[i] for i in script.player.bag)
            for sort in HATCHLINGS:
                self.assertAlmostEqual(got[sort] / 1000.0, egg.chance(sort), delta=0.05, msg=f"{egg.name} {sort}")

    def test_what_it_lacks_for_the_stone(self):
        game = PetGame(bag={1870: 4, 1871: 30})
        pets = q.PetQuests(game.runner, lambda: q.EGGS[0], lambda goods: None)
        self.assertEqual(pets.lacks(), {1870: 6, 2130: 1, 1873: 3})
        game.player.bag[q.FAIRY_STONE] = 1
        self.assertEqual(pets.lacks(), {})


class TheStrider(unittest.TestCase):
    def game(self, flute=3500, level=55, **grove) -> tuple[Grove, q.PetQuests]:
        game = PetGame(level=60, bag={flute: 1})
        game.player.enchants[flute] = level
        grove = Grove(game, **grove)
        return grove, q.PetQuests(game.runner, lambda: None, lambda goods: None, grove.trees)

    def test_each_hatchling_becomes_its_strider(self):
        for flute, bugle in q.BUGLES.items():
            with self.subTest(flute=flute):
                grove, quests = self.game(flute, level=57)
                game = grove.game
                with patch("l2_agent.pets.trees.time", grove.clock):
                    for _ in range(400):
                        step = quests.step(q.BIG_ADVENTURE)
                        if isinstance(step, q.Trees) and grove.trees.next(grove.clock.now) is None:
                            grove.clock.now += 300.0
                            continue
                        self.assertTrue(quests.advance(q.BIG_ADVENTURE), step)
                        if q.BIG_ADVENTURE not in game.quests:
                            break
                self.assertEqual((game.item_count(flute), game.item_count(bugle), game.player.enchants[bugle]), (0, 1, 57))
                self.assertEqual(grove.felled, [])
                self.assertGreater(grove.lowest, 0.1)
                self.assertFalse(quests.memory.seen and q.BIG_ADVENTURE in game.quests)

    def test_it_shows_the_hatchling_again_after_a_login(self):
        grove, quests = self.game()
        game = grove.game
        quests.advance(q.BIG_ADVENTURE)
        quests.advance(q.BIG_ADVENTURE)
        self.assertEqual((game.quests[q.BIG_ADVENTURE], game.item_count(4325)), (2, 4))
        state = game.scripts[q.BIG_ADVENTURE].state
        state.setCond(3)
        state.set("iCond", 100)  # she has seen it, before the login
        quests.advance(q.BIG_ADVENTURE)
        self.assertEqual(game.item_count(4422), 0)
        quests.advance(q.BIG_ADVENTURE)
        self.assertEqual(game.item_count(4422), 1)
        self.assertIsNone(grove.pet)

    def test_who_goes_for_it(self):
        likes, not_ = player(status=0.8, exploration=0.8), player(status=0.2, exploration=0.2)
        for persona, flutes, level, wanted in ((likes, {3501: 55}, 52, True), (likes, {3501: 54}, 52, False), (not_, {3501: 60}, 52, False),
                                               (likes, {3501: 55, 3502: 20}, 52, False), (likes, {3501: 55}, 44, False)):
            with self.subTest(flutes=flutes, level=level):
                game = PetGame(level=level, bag=dict.fromkeys(flutes, 1))
                game.player.enchants.update(flutes)
                book = SimpleNamespace(called_by=lambda i: SimpleNamespace(item=i, first_level=35, foods=(4038,)) if i in q.FLUTES else None,
                                       food_an_hour=lambda *a: 1000.0, fills=lambda i: 10)
                choice = PetChoice(game, PetTaste(persona), book, lambda item: 100.0)
                wish = PetWish(game, choice.taste, Mood(persona), choice)
                quests = q.PetQuests(game.runner, choice.egg, lambda goods: None, Grove(game).trees)
                desk = PetDesk(wish, quests, None, lambda item: True)
                self.assertEqual(desk.quest(), q.BIG_ADVENTURE if wanted else None)
                self.assertEqual(bool(desk.options()), wanted)


class TheWish(unittest.TestCase):
    def desk(self, persona, game=None, merchant=lambda item: True, **options) -> PetDesk:
        game = game or PetGame()
        book = SimpleNamespace(called_by=lambda i: SimpleNamespace(item=i, first_level=15, foods=(2515,))
                               if i in (q.WOLF_COLLAR, *q.FLUTES) else None, food_an_hour=lambda *a: 1000.0, fills=lambda i: 10)
        choice = PetChoice(game, PetTaste(persona), book, lambda item: 100.0)
        wish = PetWish(game, choice.taste, Mood(persona), choice)
        quests = q.PetQuests(game.runner, choice.egg, lambda goods: None)
        desk = PetDesk(wish, quests, PetGoods(quests, lambda: desk.after_hatchling(), lambda item: 200.0, merchant), merchant, **options)
        return desk

    def test_the_typical_player_has_none(self):
        self.assertEqual(self.desk(player()).options(), [])

    def test_who_plays_alone_and_likes_animals_gets_a_wolf(self):
        desk = self.desk(player(teamplay=0.2, agreeableness=0.8, conscientiousness=0.7), PetGame(level=16))
        self.assertEqual(desk.quest(), q.GET_A_PET)
        self.assertEqual(desk.options()[0][0], ("pet", "quest"))
        while desk.quest():
            self.assertTrue(desk.run("quest"))
        self.assertEqual(desk.session.item_count(q.WOLF_COLLAR), 1)
        self.assertEqual(desk.options(), [])

    def test_the_kind_follows_the_character(self):
        cases = {WIND: dict(risk=0.9, pvp=0.8), STAR: dict(risk=0.1, conscientiousness=0.8), TWILIGHT: dict(progress=0.9, exploration=0.9, status=0.8)}
        for sort, traits in cases.items():
            with self.subTest(sort=sort):
                taste = PetTaste(player(**traits))
                self.assertEqual(max(HATCHLINGS, key=taste.likes), sort)
        self.assertEqual(self.desk(player(risk=0.9, pvp=0.8)).choice.egg().name, "Zwov")
        self.assertEqual(self.desk(player(progress=0.9, exploration=0.9, status=0.8)).choice.egg().name, "Exarion")

    def test_it_waits_for_what_it_cannot_do_yet(self):
        keen = player(agreeableness=0.9, conscientiousness=0.9, status=0.9, risk=0.9)
        young = self.desk(keen, PetGame(level=33))
        self.assertEqual((young.wish.wants().sort, young.options()), (WIND, []))
        poor = PetGame()
        poor.adena = 3000
        self.assertEqual(self.desk(keen, poor).options(), [])
        self.assertEqual(self.desk(keen, keeps=lambda: False).options(), [])
        self.assertEqual(self.desk(keen, calm=lambda quest: False).options(), [])
        self.assertTrue(self.desk(keen).options())

    def test_the_goods_come_from_players_when_no_merchant_has_them(self):
        keen = player(agreeableness=0.9, conscientiousness=0.9, status=0.9, risk=0.9)
        game = PetGame()
        desk = self.desk(keen, game, merchant=lambda item: item == 2130)
        while not isinstance(desk.quests.step(q.LITTLE_WING), q.Bring):
            desk.run("quest")
        self.assertEqual(desk.options(), [])
        self.assertEqual(desk.goods.wants(), {1870: (10, 300), 1871: (10, 300), 1873: (3, 300)})
        self.assertEqual(desk.goods.keeps(), q.STONE_GOODS)
        self.assertEqual(set(desk.goods.hopes()), set(q.STONE_GOODS))
        game.player.bag.update(q.STONE_GOODS)
        self.assertEqual(desk.goods.wants(), {})
        while desk.quest():
            self.assertTrue(desk.run("quest"))
        self.assertEqual(desk.goods.keeps(), {})

    def test_the_market_keeps_them_and_asks_for_them(self):
        desk = MarketDesk.__new__(MarketDesk)
        rows = {i: {"name": str(i), "price": 200, "etcitem_type": "MATERIAL", "type": "EtcItem"} for i in q.STONE_GOODS}
        desk.stock = StockPolicy(rows.get)
        desk.take_goods(self.desk(player(agreeableness=0.9, status=0.9, risk=0.9, conscientiousness=0.9)).goods)
        left = desk.stock.batches([{"item_id": 1870, "count": 25, "object_id": 1}, {"item_id": 1873, "count": 3, "object_id": 2}])
        self.assertEqual([(b.item_id, b.count) for b in left], [(1870, 15)])
        self.assertFalse(callable(desk.quest_goods))

    def test_company_and_mood(self):
        desk = self.desk(player(agreeableness=0.9, conscientiousness=0.9, status=0.9, risk=0.9))
        wish, now = desk.wish, time.time()
        pick = wish.wants()
        alone, fresh = wish.strength(pick), wish.score(pick, False)
        desk.session.party = SimpleNamespace(members={1: {}})
        wish.tick(now + 8 * 3600.0)
        self.assertLess(wish.strength(pick), alone)
        wish.mood.tilt = 0.8
        self.assertLess(wish.score(pick, False), fresh)

    def test_some_get_one_and_some_do_not(self):
        world = PetWorld(600, seed=3)
        self.assertTrue(0.12 < world.share(WOLF) < 0.28, world.text())
        self.assertTrue(0.12 < world.share(*HATCHLINGS) < 0.3, world.text())
        for sort in (WOLF, *HATCHLINGS):
            self.assertGreater(world.share(sort), 0.0)


if __name__ == "__main__":
    unittest.main()

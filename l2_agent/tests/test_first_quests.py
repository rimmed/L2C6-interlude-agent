"""
The plans of the first class change played through the server's own scripts (:mod:`tests.java_quest`): every first class
does its quest and changes the class, at every master. What a fight or a walk is worth is not tested here.

Run from ``l2_agent/``: ``python -m unittest tests.test_first_quests``.
"""

import re
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from l2_agent.gear import GearRater
from l2_agent.profession import PROFESSIONS, Career
from l2_agent.quests import QuestRunner
from l2_agent.regions import FISTS
from tests.java_quest import SCRIPTS
from tests.test_second_quests import PLACES, Game

GLOVES, SWORD, CESTUS = 2368, 1, 256
WEAPONS = {GLOVES: ("DUALFIST", "lrhand", 7.0), SWORD: ("SWORD", "rhand", 24.0), CESTUS: ("DUALFIST", "lrhand", 29.0)}


def weapon_row(item_id: int) -> dict | None:
    if item_id not in WEAPONS:
        return None
    kind, hands, attack = WEAPONS[item_id]
    return {"item_id": item_id, "type": "Weapon", "weapon_type": kind, "bodypart": hands, "crystal_type": None, "for_npc": None,
            "armor_type": None, "is_magic_weapon": None, "stats": {"pAtk": attack, "mAtk": 1.0}, "price": 1.0}


class FirstGame(Game):
    """The fake session with a weapon in hand."""

    def __init__(self, profession, seed: int, level: int = 20, weapon: int = CESTUS):
        super().__init__(profession, seed, level, bag={})
        self.player.weapon = weapon
        self.player.getActiveWeaponItem = lambda: SimpleNamespace(getItemType=lambda: WEAPONS[weapon][0])
        self.knowledge.item = weapon_row
        self.spoiled: tuple[int, ...] = ()

    def fight(self, monster, until) -> None:
        monster.getSpoilerObjectId = lambda: self.player.getObjectId() if monster.npc_id in self.spoiled else 0
        super().fight(monster, until)

    def hunt_spread(self, facts, until, timeout, max_deaths=5, spot_s=0.0, spoil=()):
        self.spoiled = spoil
        return super().hunt_spread(facts, until, timeout, max_deaths, spot_s, spoil)

    @property
    def char(self):
        c = super().char
        c.items = [{"item_id": self.player.weapon, "object_id": 1, "equipped": 1}]
        return c


def advance(game: FirstGame, it: Career) -> None:
    """One step with the weapon in hand it wants, as ``Character._do_career`` does it."""
    own, game.player.weapon = game.player.weapon, it.weapon() or game.player.weapon
    it.advance()
    game.player.weapon = own


def career(game: FirstGame, profession, master: int) -> Career:
    def go_to(npc_id):
        return npc_id not in game.brought and npc_id in PLACES

    traveller = SimpleNamespace(visit=game.visit, scope=None, nearest_anywhere=lambda npcs: master, go_to_npc=go_to)
    fighter = game.fighter = SimpleNamespace(deaths=0, each_round=None)
    hunter = SimpleNamespace(fighter=fighter, hunt=lambda home, **kw: game.hunt(home, **kw), go_to_monsters=lambda monsters: object())
    talker = SimpleNamespace(follow=game.follow, choose=game.choose)
    quests = QuestRunner(game, traveller, talker, hunter)
    quests.refresh = lambda timeout=0.0: game.quests
    quests.hunt_spread = game.hunt_spread
    return Career(game, profession, quests, hunter, traveller, talker)


class PlansThroughTheScripts(unittest.TestCase):
    def play(self, class_id: int, seed: int, master: int, **how) -> tuple[FirstGame, Career]:
        profession = PROFESSIONS[class_id]
        game = FirstGame(profession, seed, **how)
        it = career(game, profession, master)
        steps = 0
        while it.due() and not it.has_proof() and steps < 120:
            advance(game, it)
            steps += 1
        return game, it

    def test_every_class_gets_its_proof_and_changes(self):
        for class_id, profession in PROFESSIONS.items():
            for seed, master in enumerate(profession.masters):
                with self.subTest(profession.name, master=master):
                    game, it = self.play(class_id, seed, master)
                    self.assertTrue(it.has_proof(), (game.quests, it.next_step(), game.player.bag))
                    self.assertTrue(it.change())
                    self.assertEqual(game.char.class_id, class_id)

    def test_it_goes_on_from_every_talk_and_hunt(self):
        """Nothing but the server's state is kept: a new career after every step gets there as well."""
        for class_id, profession in PROFESSIONS.items():
            with self.subTest(profession.name):
                game = FirstGame(profession, 7)
                for _ in range(120):
                    it = career(game, profession, profession.masters[0])
                    if it.has_proof():
                        break
                    advance(game, it)
                self.assertTrue(it.has_proof(), (game.quests, it.next_step()))

    def test_the_items_and_monsters_are_those_of_the_script(self):
        for profession in PROFESSIONS.values():
            source = next(SCRIPTS.glob(f"quests/Q00{profession.quest_id}_*/*.java")).read_text(encoding="utf-8")
            with self.subTest(profession.name):
                self.assertRegex(source, rf"addStartNpc\(\w+\)")
                self.assertTrue(re.search(rf"= {profession.start_npc};", source))
                self.assertTrue(re.search(rf"= {profession.proof};", source))


class MonksFists(unittest.TestCase):
    """The monk's quest ends at the first kill with another weapon."""

    def test_the_script_ends_the_quest(self):
        game = FirstGame(PROFESSIONS[47], 1, weapon=SWORD)
        it = career(game, PROFESSIONS[47], 30500)
        with patch.object(Career, "_armed", return_value=True):
            for _ in range(3):
                it.advance()
        self.assertEqual(game.quests, {})

    def test_it_does_not_begin_without_fists(self):
        profession = PROFESSIONS[47]
        for weapon, due in ((SWORD, False), (CESTUS, True)):
            self.assertEqual(career(FirstGame(profession, 1, weapon=weapon), profession, 30500).due(), due)
        self.assertTrue(career(FirstGame(PROFESSIONS[45], 1, weapon=SWORD), PROFESSIONS[45], 30500).due())

    def test_what_it_fights_with(self):
        def rater(*bag, worn=SWORD):
            items = [{"item_id": i, "object_id": i, "equipped": int(i == worn)} for i in bag]
            return GearRater(SimpleNamespace(knowledge=SimpleNamespace(item=weapon_row),
                                             char=SimpleNamespace(class_id=44, level=19, skills=[], items=items)))

        for bag, best in (((SWORD, CESTUS), {"weapon": CESTUS}), ((SWORD, GLOVES), {})):
            gear = rater(*bag)
            self.assertEqual(gear.best_in_bag(), {})  # any fighter keeps its sword
            gear.favourite = FISTS
            self.assertEqual({slot: i["item_id"] for slot, i in gear.best_in_bag().items()}, best)
        gear = rater(SWORD)
        gear.favourite = FISTS
        self.assertGreater(gear.better(weapon_row(CESTUS)), 0.0)  # the shop's are worth buying
        self.assertGreater(career(FirstGame(PROFESSIONS[47], 1), PROFESSIONS[47], 30500).favourite(), "")
        self.assertEqual(career(FirstGame(PROFESSIONS[47], 1, level=18), PROFESSIONS[47], 30500).favourite(), "")


if __name__ == "__main__":
    unittest.main()

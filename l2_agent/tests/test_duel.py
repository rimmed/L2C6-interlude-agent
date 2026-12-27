"""The duel of the servitors (:meth:`SecondCareer._fight_duel`) when the other one is not there yet."""
import unittest
from types import SimpleNamespace
from unittest import mock

from l2_agent import second_career
from l2_agent.mind.servitor import ServitorKeeper
from l2_agent.second_career import SecondCareer
from l2_agent.second_quests import Duel

STEP = Duel(1, 27102, 99)


class Rival(unittest.TestCase):
    """The rival comes back after ``back`` seconds of waiting; the servitor wins with the first order."""

    def fight(self, back: float) -> tuple[list[float], int]:
        """Run the duel; how long it waited for the rival, and the crystals won."""
        waits, bag, here = [], [], [back <= 0]
        rival = SimpleNamespace(object_id=5, x=0, y=0, z=0)

        def wait_until(done, timeout):
            if not here[0]:
                waits.append(timeout)
                here[0] = back <= timeout
            return done()

        s = SimpleNamespace(
            find_npc=lambda _: rival if here[0] else None, wait_until=wait_until, position=(0, 0, 0),
            pump=lambda _: None, idle=lambda _: None, send=lambda p: bag.append(p) if p == "attack" else None,
            item_count=lambda _: len(bag), world=SimpleNamespace(dead=False, target_id=0),
            knowledge=SimpleNamespace(npc_name=str))
        career = SimpleNamespace(session=s, hunter=SimpleNamespace(go_to_monsters=lambda *_: 1),
                                 _without_servitor=lambda *_: False,
                                 traveller=SimpleNamespace(walk=lambda *a, **k: None))
        keeper = SimpleNamespace(pet=lambda: {"max_hp": 10, "cur_hp": 10}, tick=lambda *a, **k: None)
        with mock.patch.object(second_career.packets, "build_request_action_use", lambda _: "attack"):
            SecondCareer._fight_duel(career, STEP, SimpleNamespace(name="Q230"), lambda: False, keeper)
        return waits, len(bag)

    def test_there(self):
        """No waiting."""
        self.assertEqual(self.fight(0), ([], 1))

    def test_comes_back(self):
        """Its 180 s are waited out, then the duel is fought."""
        self.assertEqual(self.fight(180), ([second_career.RIVAL_BACK_S], 1))

    def test_never(self):
        """No duel without the rival."""
        self.assertEqual(self.fight(1000)[1], 0)

    def test_mended_first(self):
        """2026-12-27: the last duel was begun with 80 % and lost: the servitor is healed until it is whole."""
        sent, pet = [], {"max_hp": 100, "cur_hp": 80}
        s = SimpleNamespace(char=SimpleNamespace(skills=[{"id": 1127, "level": 9}], cur_mp=500), send=sent.append,
                            world=SimpleNamespace(cast_until=0.0),
                            encoder=SimpleNamespace(_cooldown_until={}, note_skill_used=lambda k, now: pet.update(cur_hp=100)))
        fights = []

        class Over(Exception):
            """The duel would begin."""

        def find_npc(_):
            fights.append(pet["cur_hp"])
            raise Over

        s.find_npc, s.pump, s.world.dead = find_npc, lambda _: None, False
        career = SimpleNamespace(session=s, _without_servitor=lambda *_: False, hunter=SimpleNamespace(
            go_to_monsters=lambda *_: 1, fighter=SimpleNamespace(attackers=list)))
        career._heal_servitor = lambda: SecondCareer._heal_servitor(career)
        keeper = SimpleNamespace(pet=lambda: pet, tick=lambda *a, **k: False)
        with self.assertRaises(Over), mock.patch.object(second_career, "mp_cost", lambda *_: 50):
            SecondCareer._fight_duel(career, STEP, SimpleNamespace(name="Q230"), lambda: False, keeper)
        self.assertEqual((len(sent), fights), (1, [100]))


class NoServitor(unittest.TestCase):
    """The servitor fell on the way."""

    def aside(self, wait: float) -> tuple[bool, dict]:
        """Whether the duel is put off when a call takes ``wait`` seconds to come back, and until when."""
        career = SimpleNamespace(_aside={}, _got_there=True)
        with mock.patch.object(second_career.time, "time", lambda: 1000.0):
            off = SecondCareer._without_servitor(career, SimpleNamespace(name="Q230", id=230),
                                                 SimpleNamespace(ready_in=lambda _: wait))
        return off, career._aside

    def test_put_off(self):
        """Hours: the quest waits, the character does something else."""
        self.assertEqual(self.aside(7200.0), (True, {230: 8200.0}))

    def test_soon(self):
        """Seconds are waited out on the spot."""
        self.assertEqual(self.aside(20.0), (False, {}))

    def test_called_sooner(self):
        """The delay ends early: the quest is open at once."""
        quest, left = SimpleNamespace(quest_id=230), [500.0]
        keeper = ServitorKeeper(None)
        keeper.ready_in = lambda _: left[0]
        career = SimpleNamespace(_aside={230: float("inf")}, _lacks_servitor=230, _missing=lambda: [quest],
                                 session=SimpleNamespace(quests={230: 3}, servitor_keeper=keeper))
        self.assertIsNone(SecondCareer.quest.fget(career))
        left[0] = 0.0
        self.assertIs(SecondCareer.quest.fget(career), quest)

    def test_ready_in(self):
        """The keeper counts from the servitor that is out or the call that comes back first."""
        session = SimpleNamespace(char=SimpleNamespace(pet=None, skills=[{"id": 1111, "level": 4}]),
                                  encoder=SimpleNamespace(_cooldown_until={1111: 500.0}))
        keeper = ServitorKeeper(session)
        self.assertEqual(keeper.ready_in(100.0), 400.0)
        self.assertEqual(keeper.ready_in(600.0), 0.0)
        session.char.pet = {"object_id": 3}
        self.assertEqual(keeper.ready_in(100.0), 0.0)


if __name__ == "__main__":
    unittest.main()

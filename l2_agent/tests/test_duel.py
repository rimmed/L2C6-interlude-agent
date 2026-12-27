"""The duel of the servitors (:meth:`SecondCareer._fight_duel`) when the other one is not there yet."""
import unittest
from types import SimpleNamespace
from unittest import mock

from l2_agent import second_career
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
        career = SimpleNamespace(session=s, hunter=SimpleNamespace(go_to_monsters=lambda _: 1),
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


if __name__ == "__main__":
    unittest.main()

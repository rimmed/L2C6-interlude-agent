"""The summon in the client's picture of the world (:class:`l2_actor.world.WorldState`) after the server took it away."""
import unittest
from types import SimpleNamespace

from l2_actor.world import PET_ECHO_S, WorldState


class PetEcho(unittest.TestCase):
    """2026-12-27: a Warlock's servitor left, one more PetInfo came, and it never called another one."""

    def world(self) -> WorldState:
        """A world whose summon 7 left at 100.0."""
        world = WorldState.__new__(WorldState)
        world.char, world._pet_gone = SimpleNamespace(pet=None), (7, 100.0)
        return world

    def test_echo(self):
        """The state told right after the summon left brings nothing back."""
        world = self.world()
        self.assertEqual(world._on_pet_info({"object_id": 7}, 100.1), [])
        self.assertIsNone(world.char.pet)

    def test_new_one(self):
        """Another summon is there at once, one with the same id later."""
        for object_id, at in ((8, 100.1), (7, 100.0 + PET_ECHO_S)):
            world = self.world()
            self.assertEqual(world._on_pet_info({"object_id": object_id}, at), ["summoned"])
            self.assertEqual(world.char.pet["object_id"], object_id)


if __name__ == "__main__":
    unittest.main()

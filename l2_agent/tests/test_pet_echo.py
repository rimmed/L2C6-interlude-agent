"""The summon in the client's picture of the world (:class:`l2_actor.world.WorldState`) after the server took it away."""
import struct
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

    def test_how_long_it_lives(self):
        """
        2026-12-27: the servitor of the day before came back at login with the 39 min it had left. The first PetInfo tells
        the whole hour, the server's count of every 5 s the rest.
        """
        world = self.world()
        world.server_speed = 1.0
        world._on_pet_info({"object_id": 9, "summon_type": 1, "left": 3600000, "lasts": 3600000}, 200.0)
        self.assertEqual(world.char.pet["ends_at"], 3800.0)
        world.handle(b"\xd1" + struct.pack("<ii", 3600000, 2340000), 201.0)
        self.assertEqual(world.char.pet["ends_at"], 2541.0)
        world._on_pet_info({"object_id": 9, "summon_type": 2, "left": 10, "lasts": 100}, 202.0)
        self.assertEqual(world.char.pet["ends_at"], 2541.0, "a pet's food is not its life")


if __name__ == "__main__":
    unittest.main()

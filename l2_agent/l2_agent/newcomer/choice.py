"""The character an agent has decided to make."""

from __future__ import annotations

from dataclasses import asdict, dataclass

#: the fields of ``packets.build_character_create``
LOOK = ("name", "race", "female", "class_id", "hair_style", "hair_color", "face")


@dataclass
class CharacterChoice:
    """Everything the character creation asks for, and what the player means to become."""

    name: str
    race: int
    female: bool
    #: the starting class
    class_id: int
    hair_style: int
    hair_color: int
    face: int
    #: the first class it is made for (``profession.PROFESSIONS``)
    profession: int
    #: why, for the log
    reason: str = ""

    def packet(self) -> dict:
        """The arguments of ``packets.build_character_create``."""
        return {k: v for k, v in asdict(self).items() if k in LOOK}

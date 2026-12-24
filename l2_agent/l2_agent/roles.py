"""
Who can do what in a party, by skills: a character's own skills are in its skill list; of the other members the server
tells only the class and the level, so theirs come from the skill trees - the classes that learn a skill (a class keeps
what its parents learnt) and from which level. ``tests/test_party_dancer.py`` checks the table against the datapack.
"""

from __future__ import annotations

RESURRECTION, AGGRESSION, SPOIL, DANCE, SONG = 1016, 28, 254, 271, 267

#: skill -> class -> the level it is learnt at (Dance of the Warrior and Song of Warding: the first dance and song)
LEARNT: dict[int, dict[int, int]] = {
    RESURRECTION: {15: 20, 16: 20, 17: 20, 97: 20, 98: 20, 29: 20, 30: 20, 105: 20, 42: 20, 43: 20, 112: 20},
    AGGRESSION: {4: 24, 5: 24, 6: 24, 90: 24, 91: 24, 19: 24, 20: 24, 21: 24, 99: 24, 100: 24,
                 32: 24, 33: 24, 34: 24, 106: 24, 107: 24},
    SPOIL: {54: 10, 55: 10, 117: 10},
    DANCE: {34: 40, 107: 40},
    SONG: {21: 40, 100: 40},
}


def learns(class_id: int | None, skill: int, level: int | None = None) -> bool:
    """Whether a character of the class has the skill (at ``level``, when it is known)."""
    at = LEARNT[skill].get(int(class_id or 0))
    return at is not None and (not level or level >= at)


def heals(member: dict) -> bool:
    """
    Whether a party member is a healer: it has Resurrection. The heals themselves tell nothing, a sorcerer keeps those
    of its first class.
    """
    return learns(member.get("class_id"), RESURRECTION, member.get("level"))


def role_of(class_id: int) -> str:
    """The party role: ``healer`` (raises the dead), ``tank`` (Aggression, no dances or songs), ``spoiler`` or ``dps``."""
    if learns(class_id, RESURRECTION):
        return "healer"
    if learns(class_id, AGGRESSION) and not learns(class_id, DANCE) and not learns(class_id, SONG):
        return "tank"
    return "spoiler" if learns(class_id, SPOIL) else "dps"

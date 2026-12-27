"""
Who can do what in a party, by skills: a character's own skills are in its skill list; of the other members the server
tells only the class and the level, so theirs come from the skill trees - the classes that learn a skill (a class keeps
what its parents learnt) and from which level. ``tests/test_party_dancer.py`` checks the table against the datapack.
"""

from __future__ import annotations

from l2_client.tools.data import skill_data

RESURRECTION, AGGRESSION, SPOIL, DANCE, SONG = 1016, 28, 254, 271, 267

#: skill -> class -> the level it is learnt at (Dance of the Warrior and Song of Warding: the first dance and song)
#: a buff with less than this many seconds left is as good as gone
SOON_S = 30
LEARNT: dict[int, dict[int, int]] = {
    RESURRECTION: {15: 20, 16: 20, 17: 20, 97: 20, 98: 20, 29: 20, 30: 20, 105: 20, 42: 20, 43: 20, 112: 20},
    AGGRESSION: {4: 24, 5: 24, 6: 24, 90: 24, 91: 24, 19: 24, 20: 24, 21: 24, 99: 24, 100: 24,
                 32: 24, 33: 24, 34: 24, 106: 24, 107: 24},
    SPOIL: {54: 10, 55: 10, 117: 10},
    DANCE: {34: 40, 107: 40},
    SONG: {21: 40, 100: 40},
}

#: healers, buffers and the orc shamans, from the first class change on. The combat model was not trained on them: in a
#: run of 100 agents for ten hours each of them died 14.1 times, each of the others 5.4 times
SUPPORTS = frozenset((15, 16, 17, 29, 30, 42, 43, 50, 51, 52, 97, 98, 105, 112, 115, 116))
#: from this level on a support does not hunt without a party. In the eight hours of 2026-12-27 those of level 20-29 killed
#: as many alone as the others (150-310 an hour) and died 1-2.3 times an hour, those of 30-39 died 4-6 times (the orc
#: shamans once, with half the kills) against 0.3 of the others; at 58 a bishop killed none in half an hour and died four times
SUPPORT_ALONE_TO = 29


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


def hunts_alone(class_id: int, level: int) -> bool:
    """Whether the character can fight monsters without a party: the combat model was not trained on the supports."""
    return class_id not in SUPPORTS or level <= SUPPORT_ALONE_TO


def role_of(class_id: int) -> str:
    """The party role: ``healer`` (raises the dead), ``tank`` (Aggression, no dances or songs), ``spoiler`` or ``dps``."""
    if learns(class_id, RESURRECTION):
        return "healer"
    if learns(class_id, AGGRESSION) and not learns(class_id, DANCE) and not learns(class_id, SONG):
        return "tank"
    return "spoiler" if learns(class_id, SPOIL) else "dps"


def party_role(class_id: int) -> str:
    """
    What the character calls itself when it looks for a party: as :func:`role_of`, and ``support`` for who raises nobody
    but makes the others stronger - the orc shamans, the singers and the dancers with what becomes of them. In the fight
    itself they play as any other who hits.
    """
    supports = class_id in SUPPORTS or learns(class_id, DANCE) or learns(class_id, SONG)
    role = role_of(class_id)
    return "support" if supports and role != "healer" else role


#: what a tank's skills do (the effects of the skill data): the monsters go for it, or stand still
HATE_EFFECTS = frozenset({"GetAgro", "TargetMe", "AddHate"})
STUN_EFFECTS = frozenset({"Stun"})
#: the self-made defence: abnormal types of Ultimate Defense and Majesty
DEFENCE_TYPES = frozenset({"PD_UP_SPECIAL", "MAJESTY"})


def _data(skill: int, level: int = 1) -> tuple:
    """(attributes, description) of a skill, ``None`` for an unknown one."""
    skill_data.load_skill_data()  # once a process
    return skill_data.skill_attrs(skill), skill_data.get_skill_info(skill, level)


def mp_cost(skill: int, level: int = 1) -> float:
    info = _data(skill, level)[1]
    return info.mp_cost if info is not None else 0.0


def taunts(skill: int) -> bool:
    """Whether the skill turns monsters to its caster and does nothing else (Aggression, Aura of Hate)."""
    attrs, info = _data(skill)
    return attrs is not None and info is not None and info.category == "debuff" and bool(attrs.effects & HATE_EFFECTS)


def roots_caster(skill: int) -> bool:
    """Whether its caster stands rooted for as long as it lasts (Ultimate Defense: 30 s)."""
    attrs, _ = _data(skill)
    return attrs is not None and "ImmobileBuff" in attrs.effects


def tanks(skill: int) -> bool:
    """
    Whether the skill is a tank's part: hate, a stun, its own defence. Not one that deals damage besides, it costs the
    MP the hate needs.
    """
    attrs, info = _data(skill)
    if attrs is None or info is None:
        return False
    if info.category == "debuff":
        return bool(attrs.effects & (HATE_EFFECTS | STUN_EFFECTS))
    return info.category == "buff" and info.target == "self" and attrs.abnormal_type in DEFENCE_TYPES

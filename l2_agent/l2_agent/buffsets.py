"""
What a buffer casts on its main character: the dances of a Blade Dancer and the songs of a Sword Singer (on the
party: the main character must be in its party and within ``PARTY_RANGE``), the buffs of a mystic (Prophet, Elders,
a Cleric on the way there: on the main character as the target, no party needed).

The sets are those players take for a fighter or for a mystic main character, in the order they are cast; a buffer
casts the ones it knows.
"""

from __future__ import annotations

from dataclasses import dataclass

#: dances and songs reach the party members this close (affectRange of the skills)
PARTY_RANGE = 1000.0
#: a buff on one target is cast from this close
TARGET_RANGE = 550.0
#: they last this long (seconds): dances and songs, the buffs of the mystics
PARTY_LASTS_S, TARGET_LASTS_S = 120.0, 1200.0

#: Blade Dancer dances: Warrior, Fire, Fury, Vampire, Protection, Earth Guard | Mystic, Concentration
DANCES_FIGHTER = (271, 274, 275, 310, 311, 309)
DANCES_MYSTIC = (273, 276, 309, 311)
#: Sword Singer songs: Earth, Warding, Wind, Hunter, Vitality, Champion | Warding, Wind, Meditation, Earth, Vitality
SONGS_FIGHTER = (264, 267, 268, 269, 304, 364)
SONGS_MYSTIC = (267, 268, 363, 264, 304)
#: what a dancer or a singer keeps on the party while it fights itself, most worth first: the skill, the share of its MP
#: it must have, and for whom ("fighter", "mystic": one that deals damage, "" anybody). Fury, Warrior, Fire, Hunter |
#: Mystic, Concentration | Earth, Vampire, Champion, Vitality, Inspiration, Meditation, Warding; Light (holy) only
#: against the undead
BATTLE = ((275, 0.0, "fighter"), (271, 0.0, "fighter"), (274, 0.0, "fighter"), (269, 0.0, "fighter"),
          (273, 0.0, "mystic"), (276, 0.2, "mystic"), (264, 0.2, ""), (310, 0.3, "fighter"), (364, 0.3, "fighter"),
          (304, 0.4, ""), (272, 0.4, "fighter"), (363, 0.4, "mystic"), (267, 0.6, ""), (277, 0.6, "fighter"))
DANCE_OF_LIGHT = 277
#: mystic buffs: Might, Shield, Haste, Wind Walk, Guidance, Death Whisper, Focus, Bless the Body, Bless the Soul,
#: Mental Shield, Magic Barrier, Vampiric Rage, Berserker Spirit, Agility | Acumen, Empower, Concentration, Wild Magic
BUFFS_FIGHTER = (1068, 1040, 1086, 1204, 1240, 1242, 1077, 1045, 1048, 1035, 1036, 1268, 1062, 1087)
BUFFS_MYSTIC = (1085, 1059, 1078, 1303, 1040, 1204, 1048, 1045, 1035, 1036, 1062)

#: the classes of the mystic lines (they want the mystic sets)
MYSTIC_CLASSES = frozenset((*range(10, 18), *range(25, 31), *range(38, 44), *range(49, 53), *range(94, 99), 103, 104,
                            105, 110, 111, 112, 115, 116))

DANCES = frozenset(DANCES_FIGHTER + DANCES_MYSTIC + (272, 277, 307, 365, 366))
SONGS = frozenset(SONGS_FIGHTER + SONGS_MYSTIC + (265, 266, 270, 305, 306, 308, 349))


@dataclass(frozen=True)
class Buff:
    """One skill of a set: on the party (dance, song) or on the main character as the target."""

    skill_id: int
    party: bool

    @property
    def lasts_s(self) -> float:
        return PARTY_LASTS_S if self.party else TARGET_LASTS_S


def for_class(known: set[int], main_is_mystic: bool) -> list[Buff]:
    """The set a buffer with the skills ``known`` casts on a fighter or a mystic main character, in order."""
    if known & DANCES or known & SONGS:
        order = (DANCES_MYSTIC + SONGS_MYSTIC) if main_is_mystic else (DANCES_FIGHTER + SONGS_FIGHTER)
        return [Buff(sid, True) for sid in dict.fromkeys(order) if sid in known]
    order = BUFFS_MYSTIC if main_is_mystic else BUFFS_FIGHTER
    return [Buff(sid, False) for sid in order if sid in known]

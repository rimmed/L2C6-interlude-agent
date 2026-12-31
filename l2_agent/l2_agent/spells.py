"""
Whether a mystic's spells still hurt a monster. The server lets a spell of a low magic level fail at a monster of a high
one: 1.3 ** (the monster's level - the magic level) percent of the casts, so 18 levels over it no cast lands. A summoner
learns no attack spell after the first class: at level 61 (2026-12-27) its spells of magic level 35 did 1 damage each to
a monster of level 59 until it died.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from functools import lru_cache

from l2_client import packets
from l2_client.packets import GameServerPacket as G
from l2_client.tools.data import skill_data

from .regions import is_mage
from .roles import SUPPORTS

#: "$s1 has resisted your $s2": the spell did 1 damage or nothing
RESISTED = 139
#: monsters up to so many levels over the magic level are for the spell: about one cast in seven fails there
REACH = 10
#: a spell is left out against a kind of monster after so many resisted casts, when they are this share of all; it is
#: tried again after so long
VAIN_FROM, VAIN_SHARE, FORGET_S = 3, 0.6, 900.0
ORC_MYSTIC = 49


def reach(char) -> int | None:
    """The highest level of the monsters the character's attack spells are for; ``None``: no mystic, or none known."""
    if not is_mage(getattr(char, "class_id", None) or 0) or char.class_id in SUPPORTS:
        return None
    return _reach(tuple((int(k["id"]), int(k.get("level", 1))) for k in getattr(char, "skills", ()) if "id" in k))


@lru_cache(maxsize=64)
def _reach(skills: tuple[tuple[int, int], ...]) -> int | None:
    skill_data.load_skill_data()
    infos = (skill_data.get_skill_info(*k) for k in skills)
    levels = [i.magic_level for i in infos if i is not None and i.is_magic and i.category == "attack" and i.power > 0 and i.magic_level > 0]
    return max(levels) + REACH if levels else None


def count_as_caster(session) -> None:
    """
    An orc mystic fights with its staff until it has a spell to attack with (Life Drain, from level 7 on), as the model
    does by itself: from then on it is a caster like the other mystics, no staff while the spell is ready and a rest for MP.
    """
    if getattr(session.char, "class_id", None) != ORC_MYSTIC:
        return
    encoder, cfg = session.encoder, session.executor.cfg
    if ORC_MYSTIC in cfg.caster_classes or reach(session.char) is None:
        return
    encoder.caster_classes = encoder.caster_classes | {ORC_MYSTIC}
    cfg.caster_classes = cfg.caster_classes | {ORC_MYSTIC}


def spell_ready(session, now: float) -> bool:
    """
    Whether a caster (``CombatPolicy.caster_classes``) has a spell to attack with at once: its reuse is over, the MP is
    there. The model is not let strike with the staff then, and neither may the code around it.
    """
    encoder, char = session.encoder, session.char
    if getattr(char, "class_id", None) not in getattr(encoder, "caster_classes", ()):
        return False
    return any(i.category == "attack" and i.mp_cost <= char.cur_mp and encoder._skill_usable(i.skill_id, now)
               and skill_data.target_race(i.skill_id) is None and not skill_data.burns_mana_only(i.skill_id)
               for i in encoder._own_slots.values())


class Resists:
    """The casts of one character that its monsters resisted: one for a session (:meth:`of`)."""

    def __init__(self, session, clock: Callable[[], float] = time.time):
        self.session = session
        self.clock = clock
        #: (skill, template id of the monster) -> [casts, the resisted ones, when the last was]
        self._casts: dict[tuple[int, int], list] = {}
        #: skill -> the kind of monster of its last cast
        self._at: dict[int, int] = {}
        session.listeners.append(self.note)

    @classmethod
    def of(cls, session) -> Resists:
        found = getattr(session, "resists", None)
        if not isinstance(found, cls):
            found = session.resists = cls(session)
        return found

    def kind(self, object_id: int | None) -> int:
        """The template id of a monster in sight, 0: none."""
        return (self.session.world.char.radar.entries.get(object_id) or {}).get("npc_id") or 0

    def note(self, body: bytes, now: float) -> None:
        """A packet of the server."""
        if body[0] == G.MAGIC_SKILL_USE:
            cast = packets.parse_magic_skill_use(body)
            if cast and cast["caster_id"] == self.session.char.object_id:
                npc = self._at[cast["skill_id"]] = self.kind(cast["target_id"])
                if npc:
                    self._row(cast["skill_id"], npc, now)[0] += 1
        elif body[0] == G.SYSTEM_MESSAGE:
            msg = packets.parse_system_message(body)
            if msg and msg["msg_id"] == RESISTED:
                skill = next((p[0] for p in msg["params"] if isinstance(p, tuple)), 0)
                if self._at.get(skill):
                    row = self._row(skill, self._at[skill], now)
                    row[1], row[2] = row[1] + 1, now

    def _row(self, skill: int, npc: int, now: float) -> list:
        row = self._casts.setdefault((skill, npc), [0, 0, now])
        if now - row[2] > FORGET_S:
            row[:] = [0, 0, now]
        return row

    def vain(self, skill: int, npc: int) -> bool:
        """Whether this kind of monster resists the spell time after time."""
        casts, resisted, at = self._casts.get((skill, npc), (0, 0, 0.0))
        return resisted >= VAIN_FROM and resisted >= VAIN_SHARE * casts and self.clock() - at <= FORGET_S

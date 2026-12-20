"""
Reminding the party's buffer of the buffs, as players do ("баф злетів", "ребаф плз", "Sel, баф"): an agent whose buff
from a support class fell off (or ends within ``SOON_S``) says so in the party chat in a pause between the fights, and
thanks when it is buffed again. Not more than once in ``AGENT_EVERY_S`` per agent, one agent per buffer at a time
(``BUFFER_EVERY_S``), never without a buffer in the party.

The buffs come from the agent's ``status.json`` (``buffs``: skill id and seconds left, :meth:`Mind._buffs`).
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

#: the buffs of the support classes (cleric / elder / prophet / shaman lines): a "fallen" one of these is asked for
SUPPORT_BUFFS = frozenset({
    1035, 1036, 1040, 1043, 1044, 1045, 1048, 1059, 1062, 1068, 1073, 1077, 1078, 1085, 1086, 1087, 1204, 1240, 1242,
    1243, 1257, 1259, 1268, 1303, 1304,
    1002, 1006, 1007, 1009, 1251, 1252, 1253, 1260, 1261, 1282, 1284,  # the orc shamans' chants
})
#: classes that buff the party: clerics, elders, prophets and their 3rd classes, shamans, warcryers, overlords
BUFFERS = frozenset({15, 16, 17, 29, 30, 42, 43, 49, 50, 51, 52, 97, 98, 105, 112, 115, 116})
SOON_S = 30
AGENT_EVERY_S = 120.0
BUFFER_EVERY_S = 60.0
#: a reminder nobody answered is said again after this long
AGAIN_S = 300.0
#: thanks only for a rebuff within this long of the reminder
THANKS_WITHIN_S = 120.0
ASK = ("баф злетів", "ребаф плз", "бафни, будь ласка", "{short}, баф", "баф спав", "{short}, ребаф)", "бафни плз")
THANKS = ("дяк", "дякую", "дяк)", "о, дяк", "дякую)")


@dataclass
class _Agent:
    had: set[int] = field(default_factory=set)  # support buffs seen on the agent
    asked_at: float = -1e9
    asked_for: set[int] = field(default_factory=set)


class BuffReminder:
    """One per society: decides who of its agents reminds whom of which buff, and the words."""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self.agents: dict[str, _Agent] = {}
        self.buffer_asked_at: dict[str, float] = {}

    @staticmethod
    def buffer_of(status: dict) -> str:
        """The name of a buffer in the agent's party ("" without one)."""
        me = status.get("name")
        return next((m["name"] for m in status.get("party") or []
                     if int(m.get("class_id") or 0) in BUFFERS and m.get("name") != me), "")

    @staticmethod
    def in_a_pause(status: dict) -> bool:
        """Not in a fight: nothing attacks it, its play is not a fight, no target alive."""
        if status.get("dead") or (status.get("play") or "") in ("fight", "spoil"):
            return False
        if any(m.get("attacks_me") for m in status.get("monsters") or []):
            return False
        return not status.get("target")

    def line(self, name: str, status: dict, now: float) -> str | None:
        """What the agent says about its buffs now, or ``None``."""
        agent = self.agents.setdefault(name, _Agent())
        buffs = {int(b["id"]): b.get("left") for b in status.get("buffs") or [] if int(b.get("id", 0)) in SUPPORT_BUFFS}
        if agent.asked_for and agent.asked_for & {i for i, left in buffs.items() if left is None or left > SOON_S}:
            fresh = now - agent.asked_at <= THANKS_WITHIN_S
            agent.asked_for = set()
            agent.had |= set(buffs)
            if fresh:
                return self.rng.choice(THANKS)
        agent.had |= set(buffs)
        buffer = self.buffer_of(status)
        if not buffer:
            agent.had = set(buffs)  # no buffer: the old ones are not asked for
            return None
        wanted = {i for i in agent.had if i not in buffs or (buffs[i] is not None and buffs[i] <= SOON_S)}
        if not wanted or not self.in_a_pause(status):
            return None
        every = AGAIN_S if agent.asked_for else AGENT_EVERY_S  # not answered: asked again only after a while
        if now - agent.asked_at < every or now - self.buffer_asked_at.get(buffer, -1e9) < BUFFER_EVERY_S:
            return None
        agent.asked_at, agent.asked_for = now, wanted
        self.buffer_asked_at[buffer] = now
        return self.rng.choice(ASK).format(short=buffer[:3])

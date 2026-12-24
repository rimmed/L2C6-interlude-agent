"""
Reminding the party's supports of the buffs, as players do: an agent whose buff from a support class fell off (or ends
within ``SOON_S``) says so in the party chat in a pause between the fights - "баф злетів", "Sel, баф" to the buffer,
"пісні злетіли", "SS, заспівай" to the sword singer, "дансер, танці плз" to the blade dancer - and thanks when it is
given again. Not more than once in ``AGENT_EVERY_S`` per agent and kind, one agent per support at a time
(``GIVER_EVERY_S``), never without such a support in the party.

The buffs come from the agent's ``status.json`` (``buffs``: skill id and seconds left, :meth:`Mind._buffs`).
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from ..roles import DANCE, LEARNT, SONG


@dataclass(frozen=True)
class Kind:
    """A kind of party buffs: the skills, the classes that give them, the words of a reminder."""

    name: str
    skills: frozenset[int]
    givers: frozenset[int]
    ask: tuple[str, ...]


#: buffs of the cleric / elder / prophet / shaman lines (and the orc shamans' chants)
BUFFS = Kind("buff", frozenset({
    1035, 1036, 1040, 1043, 1044, 1045, 1048, 1059, 1062, 1068, 1073, 1077, 1078, 1085, 1086, 1087, 1204, 1240, 1242,
    1243, 1257, 1259, 1268, 1303, 1304,
    1002, 1006, 1007, 1009, 1251, 1252, 1253, 1260, 1261, 1282, 1284, 1308, 1309, 1310, 1362, 1363, 1390, 1391,
    1413}),
    frozenset({15, 16, 17, 29, 30, 42, 43, 49, 50, 51, 52, 97, 98, 105, 112, 115, 116}),
    ("баф злетів", "ребаф плз", "бафни, будь ласка", "{short}, баф", "баф спав", "{short}, ребаф)", "бафни плз"))
#: songs of the sword singer / sword muse (Song of Earth ... Champion; not Silence)
SONGS = Kind("songs", frozenset({264, 265, 266, 267, 268, 269, 270, 304, 305, 306, 308, 349, 363, 364}),
             frozenset(LEARNT[SONG]),
             ("пісні злетіли", "SS, заспівай", "{short}, пісні плз", "{short}, ребаф пісень", "заспівай, будь ласка",
              "пісні спали"))
#: dances of the blade dancer / spectral dancer (Warrior ... Protection; not Medusa)
DANCES = Kind("dances", frozenset({271, 272, 273, 274, 275, 276, 277, 307, 309, 310, 311}),
              frozenset(LEARNT[DANCE]),
              ("танці злетіли", "дансер, танці плз", "{short}, танці плз", "{short}, ребаф танців", "станцюй плз",
               "танці спали"))
KINDS = (BUFFS, SONGS, DANCES)
SOON_S = 30
#: per agent and kind (songs and dances last 2 min: never more often than that)
AGENT_EVERY_S = 120.0
#: one agent per support at a time
GIVER_EVERY_S = 60.0
#: a reminder nobody answered is said again after this long
AGAIN_S = 300.0
#: thanks only for a rebuff within this long of the reminder
THANKS_WITHIN_S = 120.0
THANKS = ("дяк", "дякую", "дяк)", "о, дяк", "дякую)")


@dataclass
class _Track:
    had: set[int] = field(default_factory=set)  # buffs of the kind seen on the agent
    asked_at: float = -1e9
    asked_for: set[int] = field(default_factory=set)


class BuffReminder:
    """One per society: decides who of its agents reminds whom of which buffs, and the words."""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self.tracks: dict[tuple[str, str], _Track] = {}
        self.giver_asked_at: dict[tuple[str, str], float] = {}

    @staticmethod
    def giver_of(status: dict, kind: Kind = BUFFS) -> str:
        """The name of a party member who gives this kind of buffs ("" without one)."""
        me = status.get("name")
        return next((m["name"] for m in status.get("party") or []
                     if int(m.get("class_id") or 0) in kind.givers and m.get("name") != me), "")

    @staticmethod
    def in_a_pause(status: dict) -> bool:
        """Not in a fight: nothing attacks it, its play is not a fight, no target alive."""
        if status.get("dead") or (status.get("play") or "") in ("fight", "spoil"):
            return False
        if any(m.get("attacks_me") for m in status.get("monsters") or []):
            return False
        return not status.get("target")

    def line(self, name: str, status: dict, now: float) -> str | None:
        """What the agent says about its buffs now (the first kind with something to say), or ``None``."""
        for kind in KINDS:
            text = self._line(kind, name, status, now)
            if text:
                return text
        return None

    def _line(self, kind: Kind, name: str, status: dict, now: float) -> str | None:
        track = self.tracks.setdefault((name, kind.name), _Track())
        buffs = {int(b["id"]): b.get("left") for b in status.get("buffs") or [] if int(b.get("id", 0)) in kind.skills}
        if track.asked_for and track.asked_for & {i for i, left in buffs.items() if left is None or left > SOON_S}:
            fresh = now - track.asked_at <= THANKS_WITHIN_S
            track.asked_for = set()
            track.had |= set(buffs)
            if fresh:
                return self.rng.choice(THANKS)
        track.had |= set(buffs)
        giver = self.giver_of(status, kind)
        if not giver:
            track.had = set(buffs)  # nobody to give them: the old ones are not asked for
            return None
        wanted = {i for i in track.had if i not in buffs or (buffs[i] is not None and buffs[i] <= SOON_S)}
        if not wanted or not self.in_a_pause(status):
            return None
        every = AGAIN_S if track.asked_for else AGENT_EVERY_S  # not answered: asked again only after a while
        if now - track.asked_at < every or now - self.giver_asked_at.get((giver, kind.name), -1e9) < GIVER_EVERY_S:
            return None
        track.asked_at, track.asked_for = now, wanted
        self.giver_asked_at[(giver, kind.name)] = now
        return self.rng.choice(kind.ask).format(short=giver[:3])

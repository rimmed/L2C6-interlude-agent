"""What goes on around a character while it talks, from its ``status.json`` (the society) or its session (the mind)."""

from __future__ import annotations

from dataclasses import dataclass, field

#: this share of MP or HP is little
LOW_MP, LOW_HP = 0.2, 0.4


@dataclass(frozen=True)
class ChatSituation:
    """The moment a line is heard or said in."""

    fight: bool = False
    rest: bool = False
    dead: bool = False
    #: shares of the own HP and MP
    hp: float = 1.0
    mana: float = 1.0
    #: the room of a catacomb the character is in, 0: none
    room: int = 0
    #: it goes first
    leads: bool = False
    #: it was told to stand
    held: bool = False
    #: member -> its share of MP, where known
    party_mana: dict[str, float] = field(default_factory=dict)

    @property
    def busy(self) -> bool:
        """The hands are on the keys of the fight: a word at most."""
        return self.fight and not self.dead

    @classmethod
    def of_status(cls, status: dict) -> "ChatSituation":
        """From the agent's ``status.json``."""
        play = str(status.get("play") or "")
        step = str((status.get("step") or [""])[-1])
        fight = play in ("fight", "spoil") or play.startswith(("aggression", "hate on", "pulls")) \
            or any(m.get("attacks_me") for m in status.get("monsters") or [])
        rooms = status.get("rooms") or {}
        room = rooms.get("room")
        return cls(fight=fight and not status.get("dead"), rest=bool(status.get("sitting")), dead=bool(status.get("dead")),
                   hp=_share(status.get("hp")), mana=_share(status.get("mp")), room=room if isinstance(room, int) else 0,
                   leads=step == "lead" or play.startswith(("pulls", "hit:")) or rooms.get("leads") is True,
                   held=any(d.get("kind") == "hold" and d.get("id") != "default" for d in status.get("directives") or []),
                   party_mana={m["name"]: m["mp"] / 100 for m in status.get("party") or []
                               if m.get("name") and isinstance(m.get("mp"), (int, float))})

    @classmethod
    def of_session(cls, session, fight: bool = False, leads: bool = False) -> "ChatSituation":
        """From the character itself."""
        c, w = session.char, session.world
        dead = bool(getattr(w, "dead", False))
        return cls(fight=fight and not dead, rest=bool(w.sitting), dead=dead, hp=_share((c.cur_hp, c.max_hp)),
                   mana=_share((c.cur_mp, c.max_mp)), leads=leads)


def _share(pair) -> float:
    try:
        return min(max(pair[0] / pair[1], 0.0), 1.0) if pair[1] else 1.0
    except (TypeError, IndexError):
        return 1.0

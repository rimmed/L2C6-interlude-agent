"""
What the agent did and whether the server did it: one JSON line per action in ``journal/<account>.jsonl``, for the
watcher (:mod:`l2_agent.watcher`).

An action is something a player would name ("buy", "talk", "learn"). Its status is

* ``ok``: the server's packets show the effect (the item in the bag, the dialog, the skill in the list);
* ``refused``: the server said no for a reason of the game (too low a level, too little adena);
* ``interrupted``: something else came first (a monster, death);
* ``failed``: nothing came back, or not what the action is for. That is what the watcher looks for: a packet that is
  missing, built wrong or not understood.

A failed action carries the packets around it (both directions, :data:`RING` of them) and the system messages, so the
cause can be read without running it again. Packets the client has no handler for are counted by opcode.
"""

from __future__ import annotations

import functools
import logging
import struct
import time
from collections import Counter, deque
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from l2_client import packets
from l2_client.packets import GameClientPacket
from l2_client.packets import GameServerPacket as G

from .store.agent_store import CharacterStore
from .store.eventlog import EventLog

log = logging.getLogger(__name__)

#: packets kept for the report of a failed action, and how many bytes of each
RING, HEAD = 80, 160
#: packets that come all the time and say nothing about an action: not kept in the ring
NOISE = {G.NPC_INFO, G.CHAR_INFO, G.NET_PING, G.DELETE_OBJECT, 0x01, 0x05, 0x0E, 0x47, 0x60, 0x2B, 0x2C, 0x2E}
#: packets the client knows and needs nothing of: sounds, effects, the sky, rotations, other players' gear
IGNORABLE = {0x74: "TradeUpdate", 0x44: "ShortCutRegister", 0x8B: "AcquireSkillInfo", 0xF7: "AgitDecoInfo",
             0x1C: "SunRise", 0x1D: "SunSet", 0x29: "TargetSelected", 0x2A: "TargetUnselected", 0x2B: "AutoAttackStart",
             0x2C: "AutoAttackStop", 0x2D: "SocialAction", 0x2E: "ChangeMoveType", 0x45: "ShortCutInit",
             0x49: "MagicSkillCanceld", 0x4C: "DoorInfo", 0x4D: "DoorStatusUpdate", 0x62: "BeginRotation",
             0x63: "StopRotation", 0x6D: "SetupGauge", 0x76: "MagicSkillLaunched", 0x98: "PlaySound",
             0x99: "StaticObject", 0xA6: "MyTargetSelected", 0xC7: "SpecialCamera", 0xCE: "RelationChanged",
             0xE4: "HennaInfo", 0xE7: "SendMacroList", 0xF8: "SignsSky", 0x02: "NpcSay", 0x4B: "EquipUpdate",
             0xEC: "ClientSetTime", 0xFA: "FriendList", 0xF4: "ShortBuffStatusUpdate",
             0xFE12: "ExAutoSoulShot", 0xFE1A: "ExShowQuestMark"}

#: "$s1 hit you for $s2 damage", and how old the last of them may be at a death
HIT_YOU, KILLER_S = (36, 37), 30.0

OK, REFUSED, INTERRUPTED, FAILED = "ok", "refused", "interrupted", "failed"


class Action:
    """One action under way: what it is and how it ended."""

    def __init__(self, kind: str, details: dict):
        self.kind = kind
        self.details = details
        self.status = OK
        self.reason = ""
        #: (status, reason) the method itself gave for coming to nothing, see :meth:`Journal.hint`
        self.hinted: tuple[str, str] | None = None

    def end(self, status: str, reason: str = "", **details) -> None:
        self.status, self.reason = status, reason
        self.details.update(details)


class Journal:
    """The action log of one character."""

    def __init__(self, path: Path | None = None):
        self.path = path
        self.events = EventLog("journal", path) if path is not None else None
        self.ring: deque[tuple[float, str, int, int, str]] = deque(maxlen=RING)
        #: incoming opcodes without a handler -> times seen
        self.unknown: Counter = Counter()
        self.sent: Counter = Counter()
        self.messages: deque[tuple[float, int, list]] = deque(maxlen=60)
        self.action_fails: deque[float] = deque(maxlen=60)
        self._stack: list[Action] = []
        #: adds level, position, ... to each line (set by the session)
        self.context: Callable[[], dict] = dict

    def keep_in(self, store: CharacterStore) -> None:
        """Whose history it is."""
        if self.events is not None:
            self.events.store = store

    # ------------------------------------------------------------------
    # Packets
    # ------------------------------------------------------------------

    def note_sent(self, data: bytes) -> None:
        opcode = data[2]
        self.sent[opcode] += 1
        if opcode not in (GameClientPacket.NET_PING, GameClientPacket.MOVE_TO_LOCATION, GameClientPacket.VALIDATE_POSITION):
            self.ring.append((time.time(), ">", opcode, len(data) - 2, data[2:2 + HEAD].hex()))

    def note_received(self, body: bytes, now: float, handled: set[int]) -> None:
        opcode = body[0]
        if opcode == 0x25:
            self.action_fails.append(now)
        elif opcode == G.SYSTEM_MESSAGE:
            try:
                msg = packets.parse_system_message(body)
                self.messages.append((now, msg.get("msg_id", 0), msg.get("params", [])))
            except (struct.error, AttributeError):
                pass
        if opcode not in NOISE:
            self.ring.append((now, "<", opcode, len(body), body[:HEAD].hex()))
        key = opcode if opcode != G.EX_PACKET or len(body) < 3 else (opcode << 8) | body[1]
        if key not in handled and key not in IGNORABLE and opcode != 0x25:
            self.unknown[key] += 1
            if self.unknown[key] == 1:
                self.write({"kind": "unknown_packet", "status": "note", "opcode": hex(key), "size": len(body),
                            "head": body[:HEAD].hex()})

    def quests(self, before: dict[int, int] | None, now: dict[int, int]) -> None:
        """What changed in the server's list of started quests ({id: cond}); ``before`` is ``None`` at the login."""
        if before is None:
            self.write({"kind": "quest_log", "status": "note", "has": now})
        elif before != now:
            self.write({"kind": "quest_log", "status": "note", "started": sorted(set(now) - set(before)),
                        "gone": sorted(set(before) - set(now)),
                        "advanced": {q: c for q, c in now.items() if before.get(q, c) != c}})

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    @contextmanager
    def action(self, kind: str, **details):
        """``with journal.action("buy", npc=...) as a: ... a.end("failed", "no list")``; an exception is a failure."""
        action = Action(kind, details)
        started = time.time()
        self._stack.append(action)
        try:
            yield action
        except KeyboardInterrupt:
            action.end(INTERRUPTED, "stopped")
            raise
        except BaseException as exc:
            action.end(FAILED, f"{type(exc).__name__}: {exc}")
            raise
        finally:
            self._stack.pop()
            self._finish(action, started)

    def hint(self, status: str, reason: str) -> None:
        """Why the action under way comes to nothing, from the place that knows (e.g. too little adena)."""
        if self._stack:
            self._stack[-1].hinted = (status, reason)

    def tell(self, **details) -> None:
        """More about the action under way, for its line."""
        if self._stack:
            self._stack[-1].details.update(details)

    def killer(self, now: float, within_s: float = KILLER_S) -> str | None:
        """Who hit the character last, a monster or a player: the server names it with each hit."""
        return next((str(p[0]) for t, m, p in reversed(self.messages) if m in HIT_YOU and p and now - t <= within_s), None)

    def _finish(self, action: Action, started: float) -> None:
        now = time.time()
        line = {"kind": action.kind, "status": action.status, "reason": action.reason, "seconds": round(now - started, 2),
                "within": [a.kind for a in self._stack], **action.details}
        if action.status == FAILED:
            line["messages"] = [[m, p] for t, m, p in self.messages if t >= started]
            line["action_fails"] = sum(1 for t in self.action_fails if t >= started)
            line["packets"] = [[round(t - started, 2), way, hex(op), size, head] for t, way, op, size, head in self.ring
                               if t >= started - 1.0]
        self.write(line)

    def write(self, line: dict) -> None:
        if self.path is None:
            return
        try:
            line = {"time": round(time.time(), 2), **self.context(), **line}
            self.events.write(line)
        except OSError as exc:  # a full disk must not end the agent
            log.warning("Journal: %s", exc)


def judge_result(obj, result, _details: dict) -> tuple[str, str]:
    """The usual judge: a truthy result is the effect, a falsy one nothing; a dead character was interrupted."""
    if result:
        return OK, ""
    world = obj.session.world
    return (INTERRUPTED, "dead") if world is not None and world.dead else (FAILED, "no effect")


def recorded(kind: str, describe: Callable[..., dict], judge: Callable[..., tuple] = judge_result):
    """
    Records a method of an object with a ``session`` as an action. ``describe(self, *args, **kw)`` gives its details,
    ``judge(self, result, details)`` its (status, reason) once it is over. A call within the same kind (a walk's legs)
    is part of the outer one.
    """

    def wrap(method):
        @functools.wraps(method)
        def call(self, *args, **kw):
            journal = self.session.journal
            if any(a.kind == kind for a in journal._stack):
                return method(self, *args, **kw)
            with journal.action(kind, **describe(self, *args, **kw)) as action:
                result = method(self, *args, **kw)
                status, reason = judge(self, result, action.details)
                action.end(*(action.hinted if status == FAILED and action.hinted else (status, reason)))
                return result
        return call
    return wrap

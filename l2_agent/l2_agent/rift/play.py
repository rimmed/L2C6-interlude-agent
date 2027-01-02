"""
The trip of a party through the Dimensional Rift, for one character of it: together in the waiting room, the leader's word with
the Rift Post, room after room until the server or the leader puts everybody back. A part of ``PartyPlay``, in the place where a
trip to a raid boss stands (:class:`..raid.play.RaidPlay`) and with the same questions to it.

Nobody is told anything behind the scenes: where the party is each sees by itself, and the leader alone talks to the guardians.
"""

from __future__ import annotations

import logging
import time
from typing import Callable

from l2_client.packets import GameServerPacket as G

from .book import RiftBook, Room, Tier
from .gate import RiftGate
from .room import RESTED, RESTS_HP, RESTS_MP, SHAKES_S, RoomFight

log = logging.getLogger(__name__)

EARTHQUAKE = 0xC4
#: all stand ready in the waiting room, and nobody has buffed any more, for so long before the leader speaks to the Rift Post
READY_S = 6.0
#: ... and have this share of HP and MP
WHOLE = 0.85
#: nobody gets the party ready within so long: home
PATIENCE_S = 900.0
#: a refusal of the Rift Post is followed by another try after so long
AGAIN_S = 20.0
#: all of us are back in the waiting room for so long: it was the last room (the party window is a little late)
BACK_S = 12.0
#: the leader asks the guardian again after so long
ASKS_S = 5.0
#: what the Rift Post says that will not get better by waiting
HOPELESS = frozenset({"no fragments", "too few", "no party", "not the leader", "no such tier"})
WORDS = {"enter": "всі тут, заходимо", "change": "ця кімната не для нас, міняю", "give_up": "виходимо", "boss": "б'ємо {boss}!",
         "done": "все, вийшли. дякую всім", "no fragments": "комусь бракує фрагментів", "full": "там все зайнято, чекаємо"}


class RiftPlay:
    """What the character does on a trip into one tier."""

    def __init__(self, play, tier: Tier, book: RiftBook):
        self.play, self.session = play, play.session
        self.tier, self.book = tier, book
        self.phase, self.since, self.why, self.note = "wait", time.time(), "", ""
        self.fight: RoomFight | None = None
        #: the rooms seen, in order
        self.rooms: list[int] = []
        #: the ground the directive named, for after the trip
        self.field = (play.field, play._radius)
        self.deaths = 0
        self._fallen: set[int] = set()
        self._ready_since = self._asked_at = self._back_since = self._buffed_at = 0.0
        self._began, self._exp = time.time(), getattr(play.session.char, "exp", 0) or 0
        self._said: set[tuple] = set()

    @classmethod
    def of(cls, play, tier: int) -> RiftPlay | None:
        """The trip of the session to this tier: a new play of the party goes on with it."""
        book = RiftBook(getattr(play.session, "knowledge", None))
        found = next((t for t in book.tiers if t.number == tier), None)
        if found is None:
            log.warning("No tier %s of the Rift in the book", tier)
            return None
        old = getattr(play.session, "rift", None)
        if old is not None and type(old).__name__ == cls.__name__ and old.tier.number == tier and old.on:
            old.__class__, old.play, old.field = cls, play, (play.field, play._radius)
            if old.fight is not None:
                old.fight.play = play
            return old
        play.session.rift = trip = cls(play, found, book)
        return trip

    # -- what is asked by the party play ------------------------------------------------------------------------------

    @property
    def on(self) -> bool:
        return self.phase != "over"

    @property
    def leads(self) -> bool:
        return self.play.way == "lead"

    @property
    def hunts(self) -> bool:
        """In a room with monsters: the party play chooses them as on any ground."""
        return self.fight is not None and self.fight.boss is None and not self.fight.before_jump(time.time())

    @property
    def fights(self) -> bool:
        return self.fight is not None and self.fight.fights_boss

    @property
    def holds(self) -> bool:
        return self.fight is not None and self.fight.main

    @property
    def roles(self):
        return self.fight.roles

    @property
    def recovers(self) -> bool:
        return self.on and (self.fight is None or self.fight.calm(time.time()))

    @property
    def stays(self) -> bool:
        """The others are behind walls: nobody walks there."""
        leader = self.play.member_id(self.play.leader)
        return not self.leads and leader is not None and self.away(leader)

    def rests(self, fighting: bool) -> tuple[float, float, float]:
        """Below which share of MP and HP the character sits down, and gets up again."""
        if fighting or not self.recovers:
            return 0.0, 0.0, 0.0
        return (WHOLE + 0.05, WHOLE + 0.05, RESTED) if self.fight is None else (RESTS_MP, RESTS_HP, RESTED)

    def may_raise(self, spot) -> bool:
        return not self.behind(spot)

    def shuns(self, entry: dict) -> bool:
        return self.fight is not None and self.fight.shuns(entry)

    def behind(self, spot) -> bool:
        """Whether a place lies behind the walls of the room the character is in, or of the waiting room."""
        x, y = spot[0], spot[1]
        here = self.session.position
        if self.fight is not None:
            return not self.fight.room.holds(x, y, self.fight.room.at.z)
        return self.book.waits(*here) and not self.book.waits(x, y, here[2])

    def away(self, oid: int) -> bool:
        """A member that is not where the character is."""
        at = self.play.place_of(oid)
        return at is None or self.behind(at)

    def listen(self, body: bytes, now: float) -> None:
        """Session listener: the server's shaking before a jump, the buffs in the waiting room."""
        if body[0] == EARTHQUAKE and self.fight is not None:
            self.fight.jump_at = now + SHAKES_S
        elif body[0] == G.MAGIC_SKILL_USE and self.fight is None:
            self._buffed_at = now

    def say(self, word: str, **names) -> None:
        """Once in each room."""
        key = (word, len(self.rooms))
        if self.leads and self.play.say is not None and self.play.members() and key not in self._said:
            self._said.add(key)
            self.play.say(WORDS[word].format(**names))

    # -- the steps --------------------------------------------------------------------------------------------------

    def tick(self, now: float, stop: Callable[[], bool] = lambda: False) -> bool:
        """``True``: this tick is spent; ``False``: the party play goes on, with what is set here."""
        if not self.on:
            return False
        room = self.book.room_at(self.tier.number, *self.session.position)
        self._where(room, now)
        self._count()
        if not self.play.members():
            self._over("alone", now)
            return False
        if self.fight is None:
            self.play.pull = 0
            return self._waits(now) if self.book.waits(*self.session.position) else False
        self.note = f"room {room.number} of the Rift"
        what = self.fight.tick(now)
        if not self.hunts:
            self.play.pull = 0
        return what != "stay" and self._asks(what, now)

    def _where(self, room: Room | None, now: float) -> None:
        """The server has moved us: another room, or out."""
        if room is not None and self.fight is not None and self.fight.room.number == room.number:
            return
        if self.fight is not None:
            self.fight.leaves()
            self.fight, self._back_since = None, now
            self.play.pull = 0
        if room is not None:
            self.rooms.append(room.number)
            last = self.book.trip is not None and len(self.rooms) >= self.book.trip.rooms
            self.fight = RoomFight(self, self.tier, room, last, now)
            self._to("room", now, room=room.number)

    def _count(self) -> None:
        members = self.play.members()
        fallen = {o for o, m in members.items() if m.get("max_hp") and m.get("cur_hp", 1) <= 0}
        self.deaths += len(fallen - self._fallen)
        self._fallen = fallen

    def _waits(self, now: float) -> bool:
        """In the waiting room: before the trip, after it, or back from a death while the others are still inside."""
        inside = [o for o in self.play.members() if self.away(o)]
        if self.rooms:
            self.note = "waits for the next jump"
            if inside:
                self._back_since = now
            elif now - self._back_since > BACK_S:
                self.say("done")
                self._over("done", now)
            return False
        self.note = "prepares for the Rift"
        if now - self.since > PATIENCE_S:
            self._over("late", now)
            return False
        if not self.leads or inside or not self._whole() or self.play._in_fight(now):
            self._ready_since = 0.0
            return False
        self._ready_since = self._ready_since or now
        if now - max(self._ready_since, self._buffed_at) < READY_S or now - self._asked_at < AGAIN_S \
                or not self.play.preparation.ready(now):
            return False
        return self._enters(now)

    def _whole(self) -> bool:
        char = self.session.char
        us = [{"cur_hp": char.cur_hp, "max_hp": char.max_hp, "cur_mp": char.cur_mp, "max_mp": char.max_mp},
              *self.play.members().values()]
        return all(m.get(f"cur_{what}", 1) >= WHOLE * (m.get(f"max_{what}") or 0) for m in us for what in ("hp", "mp"))

    def _enters(self, now: float) -> bool:
        gate = self.gate
        if gate is None:
            self._over("no gate", now)
            return False
        self.say("enter")
        self._asked_at = now
        if gate.enter(self.tier.number):
            return True
        log.info("Not let in: %s", gate.refusal)
        if gate.refusal in WORDS:
            self.say(gate.refusal)
        if gate.refusal in HOPELESS:
            self._over(gate.refusal, now)
        return True

    def _asks(self, what: str, now: float) -> bool:
        """The leader to the guardian: another room, or the end."""
        gate = self.gate
        if gate is None or now - self._asked_at < ASKS_S:
            return False
        self._asked_at = now
        self.say(what)
        done = gate.change_room(hurried=True) if what == "change" else gate.give_up(hurried=True)
        if not done and what == "change" and gate.refusal == "last room":
            done = gate.give_up(hurried=True)
        return done

    @property
    def gate(self) -> RiftGate | None:
        return getattr(self.play, "gate", None)

    def _to(self, phase: str, now: float, **more) -> None:
        self.phase, self.since = phase, now
        self.session.journal.write({"kind": "rift", "status": "note", "phase": phase, "tier": self.tier.number, **more})

    def _over(self, why: str, now: float) -> None:
        if self.fight is not None:
            self.fight.leaves()
            self.fight = None
        self.why, self.note = why, f"the Rift is over: {why}"
        self._to("over", now, why=why, rooms=self.rooms, deaths=self.deaths, trip_s=round(now - self._began),
                 exp=(getattr(self.session.char, "exp", 0) or 0) - self._exp, party=len(self.play.members()) + 1)


__all__ = ["RiftPlay"]

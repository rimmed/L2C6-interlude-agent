"""
Keeps the character's own servitor out: called in a quiet moment, alone or in a party, again after its death or the end
of its life; its shots loaded by the server; a word when the crystals run short. The fight with it - whom it attacks, its
heals - stays the combat model's.
"""

from __future__ import annotations

import logging
import math
import time
from typing import Callable

from l2_client import packets
from l2_client.tools.data import npc_data

from ..roles import mp_cost
from ..servitors import BEAST_SHOTS, CLASSES, CRYSTAL_A, CRYSTAL_C, CRYSTAL_D, OWN, Servitor

log = logging.getLogger(__name__)

#: a cast not seen starting after this long is asked for again (to a corpse the server walks first); the servitor stands
#: there so much after the cast at the latest
START_S, CORPSE_START_S, SHOWS_S = 3.0, 7.0, 3.0
#: after a cast that brought nothing: soon again, from the third in a row on much later
RETRY_S, RETRIES, RETRY_LONG_S = 2.0, 3, 60.0
#: after login the server brings back the one that was out, and refuses a new one meanwhile
LOGIN_S = 8.0
#: a corpse lies for 7 s (NPC.ini DefaultCorpseTime): the way there must fit into it. Running, units a second
CORPSE_S, RUN = 6.0, 120.0
#: at most so long before a way (the cast takes 15 s)
BRING_S = 40.0
#: the shots of the servitor are asked for again this often while they are not on
SHOTS_EVERY_S = 60.0
#: says that the crystals last less than this many minutes, and that there are none, at the soonest after so long again
LOW_MIN, TOLD_AGAIN_S = 60.0, 1800.0
NAMES = {CRYSTAL_D: "кристалів D", CRYSTAL_C: "кристалів C", CRYSTAL_A: "кристалів A"}


class ServitorKeeper:
    """The servitor of one character: one for a session, a play or a hunt only borrows it (:meth:`of`)."""

    def __init__(self, session):
        self.session = session
        #: says a line to the party (set by the play), ``None``: alone
        self.say: Callable[[str], None] | None = None
        #: the call under way: (skill, when it was asked for, it needs a corpse)
        self._asked: tuple[int, float, bool] = (0, 0.0, False)
        #: a quest wants a servitor now, also of a class that goes without one as a rule
        self.duty = False
        self._failed = 0
        self._began = self._retry_at = self._shots_at = 0.0
        #: the servitor the shots were asked for, and which
        self._armed: tuple[int, frozenset[int]] = (0, frozenset())
        self._out = 0
        self._said: dict[tuple[int, str], float] = {}
        #: dead monster -> when it was first seen dead
        self._fell: dict[int, float] = {}

    @classmethod
    def of(cls, session) -> ServitorKeeper:
        keeper = getattr(session, "servitor_keeper", None)
        if not isinstance(keeper, cls):
            keeper = session.servitor_keeper = cls(session)
        return keeper

    # -- what there is ----------------------------------------------------------------------------------------------

    def pet(self) -> dict | None:
        """The living servitor (or pet), ``None``: none."""
        pet = getattr(self.session.char, "pet", None)
        return pet if pet and not pet.get("dead") else None

    def own(self) -> list[tuple[Servitor, int]]:
        """What the character can call, with the level of the skill, the best first."""
        levels = {sk.get("id", sk.get("skill_id")): int(sk.get("level", 1)) for sk in self.session.char.skills}
        return [(v, levels[v.skill]) for v in OWN.values() if v.skill in levels]

    def minutes_left(self, item: int) -> float | None:
        """How long the pieces of ``item`` keep the best servitor that eats it, ``None``: it needs none."""
        once = next((v.hourly(level) for v, level in self.own() if v.item == item), 0)
        return self.session.item_count(item) / once * 60.0 if once else None

    def ready_in(self, now: float) -> float:
        """Seconds until one is out or can be called: up to level 40 the call comes back after six hours only."""
        if self.pet() is not None:
            return 0.0
        cool = self.session.encoder._cooldown_until
        return max(0.0, min((cool.get(v.skill, 0.0) - now for v, _ in self.own()), default=0.0))

    # -- the upkeep -------------------------------------------------------------------------------------------------

    def tick(self, now: float, calm: bool) -> bool:
        """
        ``True`` while the character calls its servitor: no step and no blow then. It begins in a ``calm`` moment only;
        a fight of the others does not break the cast off (it takes 15 s, the party does not stand so long), a monster
        on the character does.
        """
        if getattr(getattr(self.session, "char", None), "class_id", None) not in CLASSES and not self.duty:
            return False
        self._note_the_dead(now)
        pet = self.pet()
        if pet is not None:
            if self._out != pet["object_id"]:
                self._came(pet, now)
            self._load(pet, now)
            return False
        self._out = 0
        self._began = self._began or now
        skill, at, corpse = self._asked
        if skill:
            started = self.session.world.cast_until > at
            waits = self.session.world.cast_until + SHOWS_S if started else at + (CORPSE_START_S if corpse else START_S)
            if self._hit(now):
                self._asked = (0, 0.0, False)
                self._retry_at = now + RETRY_S
                return False
            if now < waits:
                return True
            self._failure(skill, started, now)
        if not calm or now < self._retry_at or now - self._began < LOGIN_S or now < self.session.world.cast_until \
                or self.session.world.sitting:
            return False
        return self._call(now)

    def bring(self, stand_up: Callable[[], None], timeout: float = BRING_S) -> bool:
        """
        Before a way with monsters on it: stand and call the servitor, when there is one to call. ``True``: it is out.
        One that needs a corpse waits for the first kill.
        """
        s = self.session
        if getattr(getattr(s, "char", None), "class_id", None) not in CLASSES:
            return False
        deadline = time.time() + timeout
        while self.pet() is None and time.time() < deadline and not s.world.dead:
            now = time.time()
            if s.world.sitting:
                stand_up()
                if s.world.sitting:
                    break
            calls = self.tick(now, calm=not self._hit(now))
            if not calls and now - self._began >= LOGIN_S and now >= self._retry_at:
                break  # no crystals, no MP, or only a corpse would do
            s.pump(0.1)
        return self.pet() is not None

    def _hit(self, now: float) -> bool:
        return any(e.get("attacking_me_until", 0.0) > now for e in self.session.char.radar.entries.values())

    def _call(self, now: float) -> bool:
        s = self.session
        short: list[int] = []
        for servitor, level in self.own():
            if s.encoder._cooldown_until.get(servitor.skill, 0.0) > now:
                continue
            if s.item_count(servitor.item) < servitor.count(level):
                short.append(servitor.item)
                continue
            if s.char.cur_mp < mp_cost(servitor.skill, level):
                return False  # it rests as ever, then
            if servitor.corpse:
                corpse = self.corpse(now)
                if corpse is None:
                    return False
                s.send(packets.build_action(corpse, *map(int, s.position)))
            s.send(packets.build_use_skill(servitor.skill))
            self._asked = (servitor.skill, now, servitor.corpse)
            return True
        for item in short[:1]:
            self._tell(item, "none", f"нема {NAMES[item]}, сумона не буде", now)
        return False

    def _failure(self, skill: int, started: bool, now: float) -> None:
        self._asked = (0, 0.0, False)
        self._failed += 1
        self._retry_at = now + (RETRY_S if self._failed < RETRIES else RETRY_LONG_S)
        log.info("Servitor %d did not come (%d in a row, the cast %s, %d MP)", skill, self._failed,
                 "began" if started else "did not begin", self.session.char.cur_mp)

    def _came(self, pet: dict, now: float) -> None:
        skill = self._asked[0]
        self._out, self._failed, self._asked = pet["object_id"], 0, (0, 0.0, False)
        log.info("The servitor is here: %s, level %s", npc_data.get_npc_name(pet.get("npc_id", 0)), pet.get("level"))
        self.session.journal.write({"kind": "servitor", "status": "note", "skill": skill, "npc": pet.get("npc_id")})
        servitor = OWN.get(skill)
        minutes = self.minutes_left(servitor.item) if servitor is not None else None
        if minutes is not None and minutes < LOW_MIN:
            self._tell(servitor.item, "low", f"{NAMES[servitor.item]} на сумона лишилось хв на {minutes:.0f}", now)

    def _load(self, pet: dict, now: float) -> None:
        """The server loads the servitor's shots by itself, once told to while the servitor is out."""
        has = frozenset(i for i in BEAST_SHOTS if self.session.item_count(i))
        if self._armed == (pet["object_id"], has) or now - self._shots_at < SHOTS_EVERY_S and self._armed[0] == pet["object_id"]:
            return
        self._armed, self._shots_at = (pet["object_id"], has), now
        for item in sorted(has):
            self.session.send(packets.build_auto_soulshot(item, True))

    def _tell(self, item: int, what: str, text: str, now: float) -> None:
        if now - self._said.get((item, what), -1e9) < TOLD_AGAIN_S:
            return
        self._said[item, what] = now
        log.info("Servitor: %s", text)
        if self.say is not None:
            self.say(text)

    # -- the corpse -------------------------------------------------------------------------------------------------

    def _note_the_dead(self, now: float) -> None:
        dead = {oid for oid, npc in self.session.npcs.items() if npc.dead}
        self._fell = {oid: self._fell.get(oid, now) for oid in dead}

    def corpse(self, now: float) -> int | None:
        """The nearest fallen monster that still lies there when the character arrives."""
        s = self.session
        out = []
        for oid, fell in self._fell.items():
            npc = s.npcs[oid]
            if not npc.attackable or oid in getattr(s, "servitors", {}) or npc_data.is_summon(npc.npc_id):
                continue
            far = math.hypot(npc.x - s.position[0], npc.y - s.position[1])
            if now - fell + far / RUN < CORPSE_S:
                out.append((far, oid))
        return min(out)[1] if out else None

"""
Treasure chests in passing: one in sight between two fights that is worth a key is walked to and opened, once. A box falls
open and its loot is picked up as any other; a mimic attacks, and the fight goes on as any other, so nobody tries it weak or
against a much stronger one. Nor among other monsters: they come first, or the chest stays (:meth:`ChestVisit._crowded`). Chests are kept out of the model's sight meanwhile: a box that is hit blows up.
"""

from __future__ import annotations

import logging
import math
import random
import struct
import time
from collections import Counter

from l2_client import packets
from l2_client.packets import GameServerPacket as G

from ..journal import OK, recorded
from ..knowledge import Point
from .keys import UNLOCK, KeyRing, Way

log = logging.getLogger(__name__)

#: what came of it
OPENED, MIMIC, DESTROYED, SILENT = "opened", "mimic", "destroyed", ""
#: so far out of its way a player goes for a chest, the least and the most keen one; with a party never far
DETOUR, DETOUR_MORE, DETOUR_PARTY = 400.0, 1400.0, 300.0
#: no stairs and ledges for it
HEIGHT = 300.0
#: another player this close has the better claim
TAKEN = 250.0
#: a mimic is a fight: with so much HP at least (less for the bold), and not against one so many levels higher
HP_LEAST, HP_BOLD, LEVELS_OVER = 0.75, 0.3, 3
#: monsters this close to the chest are in the fight with a mimic, and who opens a box stands among them afterwards. 2027-01-02, six
#: hunters: 22 of 40 deaths came within a minute of a chest, 20 of them with two attackers or more, none with a mimic alone
CROWD = 450.0
#: ... one that lets others be is no crowd yet; one that attacks by itself is, by the chest or by the way to it
PEACEFUL = 1
#: ... nor is one so many levels below the character
WEAK = 9
#: a chest that turned out to stand in a crowd is looked at again after
LATER_S = 30.0
#: how near it stands to use the key
AT_IT = 60.0
#: what the server takes to answer: the cast of Unlock is 2.5 s
ANSWER_S = 6.0
#: the character shrugs when it was a mimic or the key broke the chest (SocialAction 13 of its own)
SOCIAL_ACTION, UNAWARE = 0x2D, 13
#: after the first sign of an answer the rest of it comes within
LID_S = 0.7
#: a chest is out of the model's sight for so long
KEPT_OFF_S = 20.0
#: a chest tried or not reached is left alone: it is the same object until it comes again
LEFT_ALONE_S = 600.0
MONSTERS = ("Monster", "RaidBoss", "GrandBoss")


def _off_way(m, start: tuple, end) -> float:
    """How far ``m`` is from the straight line between two spots."""
    dx, dy = end.x - start[0], end.y - start[1]
    along = ((m.x - start[0]) * dx + (m.y - start[1]) * dy) / max(dx * dx + dy * dy, 1.0)
    along = min(max(along, 0.0), 1.0)
    return math.hypot(m.x - start[0] - along * dx, m.y - start[1] - along * dy)


class ChestVisit:
    """``alone``: whether nobody waits for the character."""

    def __init__(self, session, traveller, fighter, keys: KeyRing, rng: random.Random | None = None):
        self.session = session
        self.traveller = traveller
        self.fighter = fighter
        self.keys = keys
        self.rng = rng or random.Random()
        self.tally: Counter[str] = Counter()
        self._left: dict[int, float] = {}
        #: way (item id, 0 for Unlock) -> when it can be used again
        self._reuse: dict[int, float] = {}

    def __call__(self, now: float, alone: bool = True) -> bool:
        """Between two fights; whether a chest was seen to."""
        chests = [n for n in self.session.npcs.values() if n.npc_id in self.keys.table and not n.dead]
        if not chests:
            return False
        world = self.session.world
        for npc in chests:
            entry = world.char.radar.entries.get(npc.object_id)
            if entry is not None and entry.get("attacking_me_until", 0.0) <= now:
                world.ignore_target(npc.object_id, KEPT_OFF_S, now)
        found = self._choose(chests, now, alone)
        if found is None:
            return False
        npc, way = found
        self._left[npc.object_id] = now + LEFT_ALONE_S
        self.open(npc, way)
        return True

    def _choose(self, chests: list, now: float, alone: bool):
        s = self.session
        bold = self.keys.persona.risk
        if s.char.cur_hp < (HP_LEAST - HP_BOLD * bold) * max(s.char.max_hp, 1):
            return None
        detour = DETOUR + DETOUR_MORE * self.keys.keen() if alone else DETOUR_PARTY
        self._left = {i: t for i, t in self._left.items() if t > now}
        for npc in sorted(chests, key=lambda n: s.distance(n.x, n.y)):
            level = self.keys.table[npc.npc_id][0]
            if s.distance(npc.x, npc.y) > detour:
                break
            if npc.object_id in self._left or abs(npc.z - s.position[2]) > HEIGHT or level > s.char.level + LEVELS_OVER \
                    or s.players_near(npc.x, npc.y, TAKEN) or self._crowded(npc):
                continue
            way = self.keys.best(level, lambda w: self._reuse.get(w.item_id, 0.0) <= now)
            if way is not None:
                return npc, way
        return None

    def _crowded(self, chest) -> bool:
        """Whether other monsters would join: those around the chest, and the aggressive ones along the straight way to it."""
        s = self.session
        peaceful = 0
        for m in s.npcs.values():
            if m.dead or m.npc_id in self.keys.table or abs(m.z - chest.z) > HEIGHT:
                continue
            near = math.hypot(m.x - chest.x, m.y - chest.y) <= CROWD
            if not near and _off_way(m, s.position, chest) > CROWD:
                continue
            kind = s.knowledge.npc(m.npc_id)
            if kind is None or kind["type"] not in MONSTERS or kind["level"] <= s.char.level - WEAK:
                continue
            if kind["is_aggressive"]:
                return True
            peaceful += near
        return peaceful > PEACEFUL

    @recorded("chest", lambda self, npc, way: {"level": self.keys.table[npc.npc_id][0], "key": way.item_id or UNLOCK},
              lambda self, result, _: (OK, result) if result else ("failed", "no answer"))
    def open(self, npc, way: Way) -> str:
        """Walk to the chest and use the key or the skill on it; what came of it."""
        s = self.session
        there = Point(npc.x, npc.y, npc.z)

        def called() -> bool:
            return bool(self.fighter.attackers()) or npc.object_id not in s.npcs or npc.dead

        if s.distance(npc.x, npc.y) > AT_IT and not self.traveller.walk(there, arrive=AT_IT, timeout=25.0, interrupt=called) \
                or called() or s.world.dead:
            return SILENT
        s.idle(self.rng.uniform(0.4, 1.5))
        if self._crowded(npc):  # not seen from afar, or they came meanwhile
            self._left[npc.object_id] = time.time() + LATER_S
            return SILENT
        key = s.items_of(way.item_id)[0]["object_id"] if way.item_id and s.items_of(way.item_id) else 0
        if called() or way.item_id and not key:
            return SILENT
        s.send(packets.build_action(npc.object_id, npc.x, npc.y, npc.z))
        s.idle(self.rng.uniform(0.3, 0.8))
        opened, sad = [], []

        failed = bytes([SOCIAL_ACTION]) + struct.pack("<2i", s.char.object_id, UNAWARE)

        def hear(body: bytes, _now: float) -> None:
            # the server tells of an opened box as of a live one right after its death
            if body[0] == G.DIE and (die := packets.parse_die(body)) and die["object_id"] == npc.object_id:
                opened.append(True)
            elif body[:9] == failed:
                sad.append(True)

        s.listeners.append(hear)
        try:
            s.send(packets.build_use_item(key) if key else packets.build_use_skill(UNLOCK))
            self._reuse[way.item_id] = time.time() + way.reuse_s
            s.wait_until(lambda: opened or sad or npc.object_id not in s.npcs or self._attacks(npc), ANSWER_S)
            if not opened:  # a box "attacks" too, with its lid, in the moment it opens; one destroyed goes in the next packet
                s.wait_until(lambda: opened or npc.object_id not in s.npcs, LID_S)
        finally:
            s.listeners.remove(hear)
        result = OPENED if opened else DESTROYED if npc.object_id not in s.npcs else MIMIC if sad or self._attacks(npc) else SILENT
        self.tally[result] += 1
        if result == OPENED:
            s.idle(0.3)  # the drop may come in the packets after
            world = s.world
            world.ignore_target(npc.object_id, LEFT_ALONE_S, time.time())
            for item in world.pending_loot:
                if item.get("dropper_id") == npc.object_id:
                    item["mine"] = True
        log.info("Chest of level %d with %s: %s", self.keys.table[npc.npc_id][0],
                 s.knowledge.item_name(way.item_id) if way.item_id else "Unlock", result or "nothing happened")
        return result

    def _attacks(self, npc) -> bool:
        return any(m.get("object_id") == npc.object_id for m in self.fighter.attackers())

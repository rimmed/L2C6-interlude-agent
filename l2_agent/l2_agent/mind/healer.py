"""
A healer by rules, without the combat model: the party's cleric for tests (and a first healer of the living world).

It follows the leader at ``healer_keep``, waits with the others at the place of a tactic, and in this order each tick:

1. raises a dead member (Resurrection);
2. heals: Group Heal when two or more are below ``group_heal_below``, Battle Heal on one below ``battle_heal_below``,
   Heal on one below ``heal_below`` (the lowest share of HP first, itself included); between the fights Heal on those
   below ``calm_heal_below`` until they need no rest, down to ``calm_heal_mp`` of its MP;
3. buffs the members (what it knows of ``buffsets.BUFFS_FIGHTER``: Might, Shield, Haste, ...) and itself when the effect is missing, only while nobody is hurt;
4. sits for MP below ``healer_sit_mp`` when nothing happens, stands at ``rest_until`` or when it is needed.

Its blessed spiritshots are loaded by the server (automatic shots). It does not attack.
"""

from __future__ import annotations

import logging
from typing import Callable

from l2_client import packets
from l2_client.packets import GameServerPacket as G

from .. import buffsets
from ..knowledge import Point
from ..roles import heals, mp_cost
from ..rooms.keeper import RESTED_HP
from ..selection import aim
from ..tactics.facts.abilities import abilities
from .party_play import LEADER_AWAY, PartyPlay

log = logging.getLogger(__name__)

HEAL, BATTLE_HEAL, GROUP_HEAL, RESURRECTION = 1011, 1015, 1027, 1016
MIGHT, SHIELD, WIND_WALK = 1068, 1040, 1204
#: the buffs given to every member and to itself, and how long one lasts (seconds; asked again a minute before)
BUFFS = {b: buffsets.TARGET_LASTS_S for b in buffsets.BUFFS_FIGHTER}
#: a heal reaches this far; farther the healer walks closer first
CAST_RANGE = 600.0
#: the group heal reaches so far; and nobody farther off is walked to for a buff. 2026-12-28 the healer of a clan's party on
#: its way turned back for one who had asked for buffs 17,000 behind; the leader and the tank died meanwhile
GROUP_RANGE, BUFF_WALK = 1000.0, 2000.0
#: a skill is not sent again within this long of its last cast (the server's reuse comes on top)
RECAST_S = 1.5
#: "сідаю на ману" at most this often
SAY_SIT_S = 300.0
#: beside a leader that rests it sits too below this share of MP
RESTS_BELOW = 0.9
#: a buff that is for another healer to give is given all the same when it is missing for so long
OTHERS_BUFF_S = 45.0
#: ... and what another one just cast on somebody takes so long to show
SAME_BUFF_S = 10.0
#: with a mate this close it stays and heals, whatever hits it
MATE_NEAR = 1500.0


class HealerPlay(PartyPlay):
    """``party_play`` with ``role: healer``: heals, raises and buffs the party, follows the leader."""

    def __init__(self, *args, **kwargs):
        kwargs["role"] = "support"
        super().__init__(*args, **kwargs)
        self.role = "healer"
        #: (skill, target) -> when this healer cast it
        self._cast_at: dict[tuple[int, int], float] = {}
        self._busy_until = 0.0
        self._shots_on = False
        self._said_sit_at = 0.0
        #: it sat down only because the one who leads did
        self._sat_beside = False
        #: whom it heals between the fights
        self._mends: set[int] = set()
        self.casts: dict[str, int] = {}
        #: (buff, person) -> since when it is missing
        self._lacks: dict[tuple[int, int], float] = {}
        #: (buff, person) -> when another healer began to cast it, and when one of them last cast any
        self._others_cast: dict[tuple[int, int], float] = {}
        self._others_buff_at = -1e9

    def listen(self, body: bytes, now: float) -> None:
        super().listen(body, now)
        if body[0] != G.MAGIC_SKILL_USE:
            return
        cast = packets.parse_magic_skill_use(body)
        if cast and cast["skill_id"] in BUFFS and cast["caster_id"] != self.session.char.object_id \
                and heals(self.members().get(cast["caster_id"]) or {}):
            self._others_cast[cast["skill_id"], cast["target_id"]] = self._others_buff_at = now

    # ------------------------------------------------------------------
    # Who needs what
    # ------------------------------------------------------------------

    def _knows(self, skill: int) -> bool:
        return any(sk.get("id", sk.get("skill_id")) == skill for sk in self.session.char.skills)

    def people(self) -> list[dict]:
        """The party and the healer itself: id, share of HP, whether dead, where, the effects known."""
        s = self.session
        char = s.char
        out = [{"id": char.object_id, "hp": char.cur_hp / char.max_hp if char.max_hp else 1.0,
                "dead": s.world.dead, "at": s.position, "me": True,
                "effects": {b.get("skill_id") for b in getattr(char, "buffs", [])}}]
        for oid, m in self.members().items():
            spot = self.where(oid)
            hp = m.get("cur_hp", 1) / m["max_hp"] if m.get("max_hp") else 1.0
            out.append({"id": oid, "hp": hp, "dead": m.get("max_hp", 0) > 0 and m.get("cur_hp", 1) <= 0,
                        "at": spot, "me": False, "effects": {e["skill_id"] for e in m.get("effects", [])}})
        return out

    # ------------------------------------------------------------------
    # Playing
    # ------------------------------------------------------------------

    def tick(self, now: float, stop: Callable[[], bool] = lambda: False) -> None:
        s, t = self.session, self.tuning
        self._forget(now)
        if self._withdraws(now, stop) or self.raid is not None and self.raid.tick(now, stop) \
                or self.fighter.leave_raid(now, stop) or self._runs_off(now, stop):
            return
        if not self._shots_on:
            self._shots_on = True
            for shot in (3949, 3948, 3947, 2511, 2510, 2509):  # blessed / plain spiritshots (C, D, no grade)
                if s.item_count(shot):
                    s.send(packets.build_auto_soulshot(shot, True))
                    break
        self._drink(now)
        if now < self._busy_until or now < s.world.cast_until:
            return
        people = self.people()
        alive = [p for p in people if not p["dead"]]
        calm = self._calm(alive, now)
        hurt = sorted((p for p in alive if p["hp"] < t["heal_below"] or p["id"] in calm), key=lambda p: p["hp"])
        raid = self.raid if self.on_raid and self.raid.fights else None
        if raid is not None:
            hurt = raid.roles.patients(alive, t["heal_below"])
        # a fight of the tank is no reason to stand: only someone to heal or raise is (a cleric sits through the pulls)
        needed = bool(hurt) or any(p["dead"] for p in people)
        if needed and s.world.sitting:
            s.send(packets.build_request_action_use(0))
            self._busy_until = now + 1.0
            return
        for p in people:
            if p["dead"] and not p["me"] and not (self.raid is not None and p["at"] and not self.raid.may_raise(p["at"])) and self._cast(RESURRECTION, p, now):
                return
        if not self._knows(RESURRECTION) and self._raise_fallen(now, stop):
            return
        if len([p for p in alive if p["hp"] < t["group_heal_below"] and self._within(p, GROUP_RANGE)]) >= 2 and self._cast(GROUP_HEAL, None, now):
            return
        for p in hurt:
            skill = BATTLE_HEAL if p["hp"] < t["battle_heal_below"] and self._knows(BATTLE_HEAL) else HEAL
            if self._cast(skill, p, now) or self._cast(HEAL, p, now):
                return
        char = s.char
        mp = char.cur_mp / char.max_mp if char.max_mp else 1.0
        if not needed and not self.fighter.attackers(now) and raid is None:
            if not s.world.sitting and mp < t["healer_sit_mp"]:
                s.send(packets.build_request_action_use(0))
                self._busy_until = now + 1.0
                if self.say is not None and self.members() and now - self._said_sit_at > SAY_SIT_S:
                    self._said_sit_at = now
                    self.say("сідаю на ману")
                self.note = "sits for MP"
                return
            rests = self.in_rooms and self.leader_id_sits()
            if rests and not s.world.sitting and mp < RESTS_BELOW and self._by_leader():
                s.send(packets.build_request_action_use(0))  # the one who leads recovers: so does the healer
                self._busy_until = now + 1.0
                self._sat_beside = True
                return
            if self._sat_beside and s.world.sitting and not rests and mp >= t["healer_sit_mp"]:
                s.send(packets.build_request_action_use(0))  # up with it: nobody waits for the healer then
                self._busy_until = now + 1.0
                self._sat_beside = False
                return
            if s.world.sitting and mp < t["rest_until"]:
                self.note = "sits for MP"
                return
        if not needed and mp >= t["healer_sit_mp"] and not s.world.sitting and raid is None:
            for p in [p for p in alive if self._within(p, BUFF_WALK)]:
                for buff, lasts in BUFFS.items():
                    if buff in p["effects"]:
                        self._lacks.pop((buff, p["id"]), None)
                        continue
                    if now - self._cast_at.get((buff, p["id"]), 0.0) < lasts - 60.0:
                        continue
                    if self._anothers(buff, p["id"], now):
                        continue
                    if self._cast(buff, p, now):
                        return
            if self.on_raid and self.raid.recovers and mp < RESTS_BELOW and self._by_leader() and not self.fighter.attackers(now):
                s.send(packets.build_request_action_use(0))  # the buffs are given, the boss waits for its MP
                self._busy_until = now + 1.0
                return
        self._follow_leader(now, stop)

    def _runs_off(self, now: float, stop: Callable[[], bool]) -> bool:
        """
        Hit by what it does not beat with nobody of its own near. 2027-01-01, live: a cleric of 32 told to wait healed itself for
        two minutes under the blows of one orc, until its MP was gone, with 31 potions in the bag.
        """
        if not self.fighter.attackers(now) or self.raid is not None or self.in_rooms \
                or any(not p["me"] and not p["dead"] and (p["at"] is None or self._within(p, MATE_NEAR)) for p in self.people()) \
                or not self.fighter.runs_on():
            return False
        self.note = "runs off"
        self.fighter.shake_off(stop)
        return True

    def _anothers(self, buff: int, person: int, now: float) -> bool:
        """
        Whether another healer near gives this buff: those who know it share the people between them (trial of 2026-12-31:
        two gave the same ones). One that does not come for a while (never learned) is given all the same.
        """
        s, members = self.session, self.members()
        if now - self._others_cast.get((buff, person), -1e9) < SAME_BUFF_S:
            return True  # it is on its way
        since = self._lacks.setdefault((buff, person), now)
        if now - max(since, self._others_buff_at) > OTHERS_BUFF_S:
            return False
        able = sorted([s.char.object_id, *(
            o for o, m in members.items() if heals(m) and m.get("cur_hp", 1) > 0 
            and any(a.skill == buff for a in abilities(m.get("class_id") or 0, m.get("level") or 1))
            and (at := self.where(o)) is not None and s.distance(at[0], at[1]) <= BUFF_WALK)])
        return able[(buff + person) % len(able)] != s.char.object_id

    def _within(self, person: dict, reach: float) -> bool:
        at = person["at"]
        return person["me"] or at is not None and self.session.distance(at[0], at[1]) <= reach

    def _calm(self, alive: list[dict], now: float) -> set[int]:
        """Between the fights: whom it heals so that they need not sit, with the MP the next fight does not need."""
        s, t, seen = self.session, self.tuning, self.fight.seen
        seen.forget(now)
        char = s.char
        level = next((sk.get("level", 1) for sk in char.skills if sk.get("id", sk.get("skill_id")) == HEAL), 1)
        spare = char.cur_mp - mp_cost(HEAL, level) >= t["calm_heal_mp"] * char.max_mp
        own_rest = s.world.sitting and not self._sat_beside  # it sits for its own MP: not up for a scratch
        if seen.engaged(now) or self.fighter.attackers(now) or own_rest or not spare:
            self._mends = set()
        else:
            # to the end once begun: a tank that sits gets up at RESTED_HP
            self._mends = {p["id"] for p in alive if p["hp"] < (RESTED_HP if p["id"] in self._mends else t["calm_heal_below"])
                           and p["at"] is not None and s.distance(p["at"][0], p["at"][1]) <= LEADER_AWAY}
        return self._mends

    def _follow_leader(self, now: float, stop: Callable[[], bool]) -> None:
        s = self.session
        # it waits at the place as the others do (trial of 2026-12-27: it ran after the tank into the room at every lure)
        if self.in_rooms and self.way == "follow" and self.tactics.follow(self, now, lambda: stop() or self._someone_hurt()):
            self.note = self.tactics.note
            return
        if self.on_raid and self.raid.stays:
            self.note = self.raid.note
            return
        spot = self.where(self.member_id(self.leader))
        if spot is None:
            self.note = "leader not in sight"
            return
        far = s.distance(spot[0], spot[1])
        if far > LEADER_AWAY:  # gone to a town: wait here, it comes back
            self.note = f"{self.leader} is away ({far:.0f}): waits"
            return
        if far > self.tuning["healer_keep"]:
            if s.world.sitting:
                s.send(packets.build_request_action_use(0))
                self._busy_until = now + 1.0
                return
            self.note = f"follows {self.leader} ({far:.0f})"
            self.nav.move_to(Point(int(spot[0]), int(spot[1]), int(spot[2])), arrive=self.tuning["healer_stop"],
                             timeout=4.0, interrupt=lambda: stop() or self._someone_hurt())
        else:
            self.note = f"by {self.leader}" + (" (sits)" if s.world.sitting else "")
            if self.in_rooms and not s.world.sitting and self.leader_id_sits():
                self.note = f"waits for {self.leader}"

    def _by_leader(self) -> bool:
        spot = self.where(self.member_id(self.leader))
        return spot is not None and self.session.distance(spot[0], spot[1]) <= self.tuning["healer_keep"]

    def _someone_hurt(self) -> bool:
        return any(p["hp"] < self.tuning["heal_below"] or p["dead"] for p in self.people())

    def _cast(self, skill: int, person: dict | None, now: float) -> bool:
        """Cast ``skill`` on ``person`` (``None``: no target needed); whether it was sent."""
        s = self.session
        if not self._knows(skill) or s.encoder._cooldown_until.get(skill, 0.0) > now:
            return False
        key = (skill, person["id"] if person else 0)
        if now - self._cast_at.get(key, 0.0) < RECAST_S:
            return False
        if person is not None and not person["me"]:
            at = person["at"]
            if at is None:
                return False
            if s.distance(at[0], at[1]) > CAST_RANGE:
                self.nav.move_to(Point(int(at[0]), int(at[1]), int(at[2])), arrive=CAST_RANGE * 0.6, timeout=3.0)
                return True  # on its way: the next tick casts
        if person is not None and s.world.target_id != person["id"]:
            aim(s, person["id"])
        s.send(packets.build_use_skill(skill))
        self._cast_at[key] = now
        self._busy_until = now + 0.8
        name = {HEAL: "heal", BATTLE_HEAL: "battle_heal", GROUP_HEAL: "group_heal", RESURRECTION: "resurrection",
                MIGHT: "might", SHIELD: "shield", WIND_WALK: "wind_walk"}.get(skill, str(skill))
        self.casts[name] = self.casts.get(name, 0) + 1
        self.note = f"casts {name}"
        s.journal.write({"kind": "healer_cast", "status": "note", "skill": skill, "target": key[1],
                         "hp": round(person["hp"], 2) if person else None})
        return True


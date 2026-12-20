"""
Playing in a party: the character keeps near its leader, fights what the party fights and rests with it.

Three ways to do it, one class:

* ``follow`` (directive ``party_play``): stay behind the leader (a tank close to it, a damage dealer farther back),
  fight the leader's target, the monsters the party hits and those that attack anyone of the party; sit when the
  leader sits, pick up the loot of its own kills;
* ``lead`` (directive ``lead``): the character leads: it pulls the next monster near it, but only when the healer is
  close and has the MP for it; it fights back whatever attacks the party;
* ``hold`` (the default without a directive): stay at a spot, fight back what attacks the character or the party,
  rest, do not go anywhere.

The combat model still chooses how to fight; here only which monsters it may see is chosen (the others are kept off
its radar for a moment, as ``Fighter.ready`` does with ``monsters``).

Above everything stands the guard: a monster that hits another party member is taken at once, in every way of play,
sitting or not. A knight casts Aggression on it (each such monster in turn), else the character attacks it, and while
the guard lasts the model sees only those monsters. The model itself does not know about the others of the party.
"""

from __future__ import annotations

import logging
import math
import time
from typing import Callable

from l2_client import packets
from l2_client.packets import GameServerPacket as G
from l2_client.tools.data import npc_data

from ..combat import Fighter
from ..knowledge import Point
from ..navigation import Navigator
from ..session import Session
from .tuning import DEFAULTS

log = logging.getLogger(__name__)

#: a monster that hit a party member, or that a member hit, counts this long (seconds)
PARTY_FIGHT_S = 8.0
#: the leader's target counts this long after it chose it
LEADER_TARGET_S = 60.0
#: monsters kept off the radar are let back after this long
HIDE_S = 1.5
#: Aggression (knights)
AGGRESSION = 28
AGGRESSION_MP = 15  # about its cost at the levels a knight has it
#: hold: back to the spot when farther than this
HOLD_RADIUS = 300.0
#: hold: a spot farther than this is not walked back to
#: a leader farther than this went to a town (a scroll, a death): the follower waits at its spot instead of walking after
LEADER_AWAY = 4000.0
HOLD_FAR = 3000.0
EMERGENCY_SKILLS = frozenset({92, 110})  # Shield Stun, Ultimate Defense
#: back to "free" only this far above the limit, so the tier does not flicker
MP_HYSTERESIS = 0.05
#: lead: "беру <monster>" in the party chat at most this often
PULL_SAY_S = 25.0
#: the spoiler: Spoil, the system messages that it took, Sweeper; casts of Spoil at one monster at most, the seconds
#: the fight waits after a cast, a spoiled corpse is swept this many times at most this often
SPOIL, SPOILED, SWEEPER = 254, (612, 357), 42
SPOIL_TRIES, SPOIL_WAIT_S, SWEEP_TRIES, SWEEP_EVERY_S = 3, 1.5, 3, 1.5
#: classes that heal (for "the healer" when the lead directive names none)
HEALERS = {15, 16, 17, 29, 30, 42, 43, 97, 105, 112}


class PartyPlay:
    """One of the three ways to play with the party."""

    #: the leader went far away (a town) and the character waits at the spot where it was then
    _away = False
    #: the spoiler's monsters: id -> {"tries", "at", "ok", "sweeps", "swept_at"} (a class default for hot reload)
    _spoils: dict[int, dict] = {}  # noqa: RUF012 (replaced per object in __init__)

    def __init__(self, session: Session, fighter: Fighter, nav: Navigator, way: str = "hold", leader: str = "",
                 role: str = "tank", healer: str = "", anchor: Point | None = None, radius: float | None = None,
                 tuning: dict | None = None):
        if way not in ("follow", "lead", "hold"):
            raise ValueError(way)
        self.session = session
        self.fighter = fighter
        self.nav = nav
        self.way = way
        self.leader = leader
        self.role = role if role in ("tank", "dps", "support", "spoiler") else "tank"
        self._spoils = {}
        self.healer = healer
        self.anchor = anchor or Point(*session.position)
        #: the numbers (:mod:`tuning`): the mind's dict, which it reloads when tuning.json changes
        self.tuning = tuning if tuning is not None else dict(DEFAULTS)
        self._radius = radius
        #: monster -> (party member it hit, when)
        self.on_party: dict[int, tuple[int, float]] = {}
        #: monster -> when a party member (or the character) hit it
        self.party_hits: dict[int, float] = {}
        self.pull: int = 0
        self._pull_at = 0.0
        self._pulled_back = False
        self._said_pull_at = 0.0
        self._aggression_at = 0.0
        #: monster -> when the guard last cast Aggression on it
        self._aggro_at: dict[int, float] = {}
        self._guard_engaged_at = 0.0
        #: monster -> (reachable, until when): the way to it, as the geodata says
        self._reach: dict[int, tuple[bool, float]] = {}
        self._engaged_at = 0.0
        #: monsters the pull gave up on (the executor could not hit them): id -> until when
        self._skip: dict[int, float] = {}
        #: a monster the mind named to fight: (id, until when)
        self._focus: tuple[int, float] = (0, 0.0)
        self._budget = ""
        self._resting_said = False
        #: says a line in the party chat (set by the mind), e.g. when it sits down for MP
        self.say: Callable[[str], None] | None = None
        self._sat_for_leader = False
        self.note = ""

    @property
    def radius(self) -> float:
        return self._radius or self.tuning["pull_radius"]

    # ------------------------------------------------------------------
    # Who is who
    # ------------------------------------------------------------------

    def members(self) -> dict[int, dict]:
        party = self.session.party
        return dict(party.members) if party is not None else {}

    def member_id(self, name: str) -> int | None:
        if not name:
            return None
        for oid, m in self.members().items():
            if (m.get("name") or "").lower() == name.lower():
                return oid
        for oid, info in self.session.player_info.items():
            if (info.get("name") or "").lower() == name.lower() and oid in self.session.players:
                return oid
        return None

    def where(self, object_id: int | None) -> tuple[int, int, int] | None:
        """Where another player is: in sight, else the party's position update."""
        if object_id is None:
            return None
        s = self.session
        if object_id in s.players:
            x, y = s.players[object_id]
            return x, y, s.position[2]
        pos = self.members().get(object_id, {}).get("pos")
        return tuple(pos) if pos else None

    def healer_id(self) -> int | None:
        oid = self.member_id(self.healer)
        if oid is not None:
            return oid
        members = self.members()
        healers = [o for o, m in members.items() if m.get("class_id") in HEALERS]
        return healers[0] if healers else (next(iter(members)) if len(members) == 1 else None)

    # ------------------------------------------------------------------
    # What the party fights
    # ------------------------------------------------------------------

    def listen(self, body: bytes, now: float) -> None:
        """Session listener: who of the party hits which monster, which monster hits whom of the party."""
        pid = body[0]
        if pid == G.ATTACK:
            attack = packets.parse_attack(body)
            if attack:
                self._note(attack["attacker_id"], [hit[0] for hit in attack["hits"]], now)
        elif pid == G.MAGIC_SKILL_USE:
            cast = packets.parse_magic_skill_use(body)
            if cast and cast["caster_id"] != cast["target_id"]:
                self._note(cast["caster_id"], [cast["target_id"]], now)

    def _note(self, attacker: int, targets: list[int], now: float) -> None:
        s = self.session
        me = s.char.object_id
        party = set(self.members()) | {me}
        if attacker in party:
            for t in targets:
                if t in s.npcs or t in s.char.radar.entries or t in s.world._ignored_entries:
                    self.party_hits[t] = now
        elif attacker in s.npcs or attacker in s.char.radar.entries or attacker in s.world._ignored_entries:
            for t in targets:
                if t in party:
                    self.on_party[attacker] = (t, now)
                    if t != me:
                        self._unhide(attacker)  # a monster on a party member is never kept off the radar

    def leader_target(self, now: float) -> int | None:
        oid = self.member_id(self.leader)
        chosen = self.session.player_targets.get(oid) if oid is not None else None
        world = self.session.world
        if chosen and now - chosen[1] <= LEADER_TARGET_S and (chosen[0] in world.char.radar.entries
                                                               or chosen[0] in world._ignored_entries):
            return chosen[0]
        return None

    def _unhide(self, mob: int) -> dict | None:
        """Put a monster kept off the radar back on it; its radar entry (``None`` when it is not known)."""
        world = self.session.world
        radar = world.char.radar.entries
        if mob not in radar and mob in world._ignored_entries:
            world.ignored.pop(mob, None)
            radar[mob] = world._ignored_entries.pop(mob)
        return radar.get(mob)

    def focus(self, mob: int, seconds: float = 30.0) -> bool:
        """The mind names a monster to fight now: take it at once and keep it wanted for ``seconds``."""
        if self._unhide(mob) is None:
            return False
        self._focus = (mob, time.time() + seconds)
        self._engage(mob)
        return True

    def threats(self, now: float) -> list[int]:
        """
        Living monsters that hit another party member a moment ago (``guard_s``) and are near enough to take
        (``guard_range``): first the one the guard has not taken for the longest, then the latest hit.
        """
        s = self.session
        me = s.char.object_id
        x, y, _z = s.position
        out = []
        for mob, (who, at) in self.on_party.items():
            if who == me or now - at > self.tuning["guard_s"]:
                continue
            npc = s.npcs.get(mob)
            entry = self._unhide(mob)
            if entry is None or (npc is not None and npc.dead):
                continue
            if math.hypot(entry["x"] - x, entry["y"] - y) > self.tuning["guard_range"]:
                continue
            out.append((self._aggro_at.get(mob, 0.0), -at, mob))
        return [mob for *_, mob in sorted(out)]

    def wanted(self, now: float) -> set[int]:
        """The monsters the character may fight now (the ones kept off the radar come back on it)."""
        threats = self.threats(now)
        if threats:
            return set(threats)  # the guard first: the model sees only the monsters on the party
        radar = self.session.char.radar.entries
        out = {m for m, (_who, at) in self.on_party.items() if now - at <= PARTY_FIGHT_S}
        out |= {m for m, at in self.party_hits.items() if now - at <= PARTY_FIGHT_S}
        out |= {oid for oid, e in radar.items() if e.get("attacking_me_until", 0.0) > now}
        if self.way == "follow":
            target = self.leader_target(now)
            if target is not None:
                out.add(target)
        if self.way == "lead" and self.pull:
            out.add(self.pull)
        if self._focus[1] > now:
            out.add(self._focus[0])
        dead = {oid for oid, npc in self.session.npcs.items() if npc.dead}
        return {m for m in out if m not in dead and self._unhide(m) is not None}

    def restrict(self, wanted: set[int], now: float) -> None:
        """Keep the other monsters off the model's radar for a moment, let the hidden ones back when it is over."""
        world = self.session.world
        for oid, entry in list(world._ignored_entries.items()):
            if world.ignored.get(oid, 0.0) <= now:
                del world._ignored_entries[oid]
                npc = self.session.npcs.get(oid)
                if npc is not None and not npc.dead:
                    world.char.radar.entries.setdefault(oid, entry)
        for oid, entry in list(world.char.radar.entries.items()):
            if oid not in wanted and entry.get("attacking_me_until", 0.0) <= now:
                world.ignore_target(oid, HIDE_S, now)

    # ------------------------------------------------------------------
    # Playing
    # ------------------------------------------------------------------

    def run(self, stop: Callable[[], bool], timeout: float) -> str:
        """Play until ``stop()`` holds, the character dies or ``timeout``; why it ended."""
        s, fighter = self.session, self.fighter
        others = fighter.cfg.others_mob_s
        fighter.cfg.others_mob_s = 0.0  # the party's monsters are the character's too
        excluded = s.encoder.excluded_skills
        cfg = s.executor.cfg
        rest = cfg.rest_mp, cfg.rest_hp, cfg.rest_until
        s.listeners.append(self.listen)
        deadline = time.time() + timeout
        try:
            while True:
                if stop():
                    return "stopped"
                if time.time() >= deadline:
                    return "timeout"
                if s.world.dead:
                    return "dead"
                s.pump(0.05)
                self.tick(time.time(), stop)
        finally:
            s.listeners.remove(self.listen)
            fighter.cfg.others_mob_s = others
            s.encoder.excluded_skills = excluded
            cfg.rest_mp, cfg.rest_hp, cfg.rest_until = rest
            self._budget = ""
            self.restrict(set(self.session.char.radar.entries), time.time() + HIDE_S)  # let everything back

    def tick(self, now: float, stop: Callable[[], bool] = lambda: False) -> None:
        s, fighter = self.session, self.fighter
        self._forget(now)
        guarding = self._guard(now)
        if self.way == "lead" and not guarding:
            self._keep_pull(now)
            self._choose_pull(now)
            if self.pull and self._pull_back(now, stop):
                return
        wanted = self.wanted(now)
        self.restrict(wanted, now)
        fighting = bool(wanted) or s.world.target_alive()
        self._mp_budget()
        self._rest_rules(now, fighting)
        if self.role == "spoiler" and self._spoiler(now):
            self.note = "spoil"
            return
        if fighting or fighter.loot_near() or (fighter.needs_rest() and not self._sat_for_leader):
            self._sat_for_leader = False
            home = self._home()
            s.world.home = (home.x, home.y, home.z)
            if guarding:
                # a monster on a party member comes before the loot: the tank picked up adena while the healer died
                loot, s.world.pending_loot = s.world.pending_loot, []
                try:
                    fighter.tick(now)
                finally:
                    s.world.pending_loot = loot + [i for i in s.world.pending_loot if i not in loot]
            else:
                fighter.tick(now)
            self.note = "fight" if fighting else "rest" if fighter.needs_rest() else "loot"
            return
        if self.way == "follow":
            self._follow(now, stop)
        elif self.way == "hold":
            self._hold(stop)
        elif not (not self._healer_ready() and self._to_healer(stop)):
            self.note = "waits for the healer" if not self._healer_ready() else "looks for a monster"

    def _to_healer(self, stop: Callable[[], bool]) -> bool:
        """
        Lead: the healer walked on (a player leads the way too) - go to it instead of standing where it was; ``True``
        while it does. Not when it went to a town (farther than ``LEADER_AWAY``).
        """
        s = self.session
        spot = self.where(self.healer_id())
        if spot is None:
            return False
        far = s.distance(spot[0], spot[1])
        if far <= self.tuning["tank_keep"] or far > LEADER_AWAY:
            return False
        if s.world.sitting:
            s.send(packets.build_request_action_use(0))
            s.wait_until(lambda: not s.world.sitting, 2.0)
        self.note = f"goes to the healer ({far:.0f})"
        self.nav.move_to(Point(int(spot[0]), int(spot[1]), int(spot[2])), arrive=self.tuning["tank_stop"], timeout=6.0,
                         interrupt=lambda: stop() or bool(self.wanted(time.time())))
        return True

    def _spoiler(self, now: float) -> bool:
        """
        The spoiler's part: Spoil the monster it fights (a few casts until the server says it took), Sweeper on a
        spoiled one that died. ``True`` while this tick is its (the fight waits a moment after a cast).
        """
        s, world = self.session, self.session.world
        if not any(k["id"] == SPOIL for k in s.char.skills):
            return False
        for oid, st in list(self._spoils.items()):
            npc = s.npcs.get(oid)
            if npc is None or now - st["at"] > 60.0:
                del self._spoils[oid]  # the corpse is gone
                continue
            if st["ok"] and npc.dead and st["sweeps"] < SWEEP_TRIES:
                if now - st["swept_at"] >= SWEEP_EVERY_S:
                    if world.target_id != oid:
                        s.send(packets.build_action(oid, npc.x, npc.y, npc.z))
                    s.send(packets.build_use_skill(SWEEPER))
                    st["sweeps"] += 1
                    st["swept_at"] = now
                    self.fighter.did.append((round(now % 1000, 1), "sweep", st["sweeps"]))
                return True
        target = world.target_id
        if not target or not world.target_alive():
            return False
        st = self._spoils.setdefault(target, {"tries": 0, "at": now, "ok": False, "sweeps": 0, "swept_at": 0.0})
        if not st["ok"] and st["tries"] and any(t >= st["at"] and m in SPOILED for t, m in s.system_messages):
            st["ok"] = True
            log.info("Spoiled %s after %d cast(s)", target, st["tries"])
        if st["ok"] or st["tries"] >= SPOIL_TRIES:
            return False
        if not st["tries"] or now - st["at"] > SPOIL_WAIT_S + 1.5:
            s.send(packets.build_use_skill(SPOIL))
            st["tries"] += 1
            st["at"] = now
            self.fighter.did.append((round(now % 1000, 1), "spoil", st["tries"]))
        return now - st["at"] < SPOIL_WAIT_S

    def room_monsters(self, now: float) -> list[tuple[float, int, str]]:
        """Living monsters of the room around the character (same floor, not another player's): (distance, id, name)."""
        s = self.session
        x, y, z = s.position
        out = []
        for oid, e in list(s.char.radar.entries.items()) + list(s.world._ignored_entries.items()):
            npc = s.npcs.get(oid)
            if npc is None or npc.dead or not npc.attackable or e.get("by_other_until", 0.0) > now:
                continue
            if abs(e.get("z", z) - z) > 250:
                continue  # another floor: above ground, or a level down
            if self._skip.get(oid, 0.0) > now:
                continue  # no way to it (behind a wall, another room): it does not keep the room "not clear"
            far = math.hypot(e["x"] - x, e["y"] - y)
            if far <= self.tuning["room_radius"]:
                out.append((far, oid, e.get("name")))
        return sorted(out)

    def _rest_rules(self, now: float, fighting: bool) -> None:
        """
        As players do: clear the room first, rest when it is clear (until HP and MP are back or monsters come);
        in the middle of it sit only in an emergency (little HP and nothing attacking).
        """
        s, t = self.session, self.tuning
        cfg = s.executor.cfg
        busy = fighting or bool(self.room_monsters(now))
        char = s.char
        if busy:
            cfg.rest_mp, cfg.rest_hp = 0.0, t["emergency_rest_hp"]
            cfg.rest_until = t["emergency_rest_hp"] + 0.2 if s.world.sitting and char.max_hp \
                and char.cur_hp / char.max_hp < t["emergency_rest_hp"] + 0.2 and not self.fighter.attackers(now) else 0.0
        else:
            cfg.rest_mp = cfg.rest_hp = t["sit_below"]
            cfg.rest_until = t["rest_until"]
        resting = s.world.sitting and not busy
        if resting and not self._resting_said and self.say is not None and self.way == "lead":
            self.say("кімната чиста, сідаю відновитись")
            self._resting_said = True
        elif s.world.sitting and busy and not fighting and not self._resting_said and self.say is not None \
                and self.way == "lead":
            self.say("треба відпочити, хп мало")  # the emergency sit: the room is not clear
            self._resting_said = True
        elif busy and not s.world.sitting:
            self._resting_said = False

    def _mp_budget(self) -> None:
        """Mask the model's skills by the MP left: a tank in a long fight needs its MP for Aggression."""
        s = self.session
        encoder, char = s.encoder, s.char
        share = char.cur_mp / char.max_mp if char.max_mp else 1.0
        if not hasattr(self, "_base_excluded"):
            self._base_excluded = encoder.excluded_skills
        limit = self.tuning["mp_free"] + (MP_HYSTERESIS if self._budget and self._budget != "free" else 0.0)
        if share > limit:
            tier = "free"
        else:
            hp = [char.cur_hp / char.max_hp if char.max_hp else 1.0]
            hp += [m["cur_hp"] / m["max_hp"] for m in self.members().values() if m.get("max_hp")]
            tier = "emergency" if min(hp) < self.tuning["emergency_hp"] else "saving"
        if tier == self._budget:
            return
        known = set(getattr(encoder, "_known_skills", ()))
        allowed = known if tier == "free" else EMERGENCY_SKILLS if tier == "emergency" else set()
        masked = frozenset(known - set(allowed))
        encoder.excluded_skills = frozenset(self._base_excluded) | masked
        self._budget = tier
        s.journal.write({"kind": "mp_budget", "status": "note", "tier": tier, "mp": round(share, 2),
                         "masked": sorted(masked)})

    def _forget(self, now: float) -> None:
        # a killed monster is over at once: kept for PARTY_FIGHT_S it held the next pull back for seconds
        npcs = self.session.npcs
        dead = {m for m in set(self.on_party) | set(self.party_hits) if m not in npcs or npcs[m].dead}
        self.on_party = {m: v for m, v in self.on_party.items() if now - v[1] <= PARTY_FIGHT_S and m not in dead}
        self.party_hits = {m: t for m, t in self.party_hits.items() if now - t <= PARTY_FIGHT_S and m not in dead}
        if self.pull and (self.pull not in self.session.char.radar.entries
                          and self.pull not in self.session.world._ignored_entries):
            self.pull = 0

    def _home(self) -> Point:
        if self.way == "follow":
            spot = self.where(self.member_id(self.leader))
            if spot is not None:
                return Point(*map(int, spot))
        return self.anchor if self.way == "hold" else Point(*self.session.position)

    def _guard(self, now: float) -> bool:
        """
        The reflex above all: monsters hit another party member. Stand up, cast Aggression on the one taken the longest
        ago (a knight), else attack one of them. Whether there is anything to guard.
        """
        threats = self.threats(now)
        if not threats:
            return False
        s = self.session
        world = s.world
        x, y, z = s.position
        if world.sitting:
            s.send(packets.build_request_action_use(0))  # up: the party is attacked
            self._sat_for_leader = False
        mob = threats[0]
        entry = world.char.radar.entries.get(mob, {})
        if self.role == "tank" and self._can_aggression(now) \
                and now - self._aggro_at.get(mob, 0.0) >= self.tuning["aggression_every_s"]:
            s.send(packets.build_action(mob, x, y, z))
            world.target_id = mob
            s.send(packets.build_use_skill(AGGRESSION))
            self._aggro_at[mob] = self._aggression_at = now
            self.note = f"aggression on {entry.get('name')}"
            log.info("Aggression on %s (it hit a party member)", entry.get("name"))
            s.journal.write({"kind": "reflex", "status": "note", "skill": AGGRESSION, "target": mob})
            return True
        # without Aggression (no MP) hit it again and again: a target taken but not attacked left it on the healer
        again = 2.5 if world.target_id in threats else 1.5
        if now >= world.cast_until and now - self._guard_engaged_at > again:
            self._engage(mob)  # at least hit it: it turns to the one who hurts it
            self._guard_engaged_at = now
            self.note = f"guards: attacks {entry.get('name')}"
            s.journal.write({"kind": "reflex", "status": "note", "skill": 0, "target": mob})
        return True

    def _can_aggression(self, now: float) -> bool:
        s = self.session
        if now < s.world.cast_until or now - self._aggression_at < 1.0:
            return False
        if not any(sk.get("id", sk.get("skill_id")) == AGGRESSION for sk in s.char.skills):
            return False
        return s.encoder._cooldown_until.get(AGGRESSION, 0.0) <= now and s.char.cur_mp >= AGGRESSION_MP

    def _follow(self, now: float, stop: Callable[[], bool]) -> None:
        s = self.session
        leader = self.member_id(self.leader)
        spot = self.where(leader)
        if spot is None:
            self.note = "leader not in sight"
            return
        way = "dps" if self.role == "spoiler" else self.role
        keep, stop_at = self.tuning[f"{way}_keep"], self.tuning[f"{way}_stop"]
        far = s.distance(spot[0], spot[1])
        if far > LEADER_AWAY:  # gone to a town (shots, a death): wait here, it comes back
            if not self._away:
                self._away, self.anchor = True, Point(*map(int, s.position))
            self._hold(stop)
            self.note = f"{self.leader} is away ({far:.0f}): waits"
            return
        self._away = False
        leader_sits = leader in s.players_sitting
        if far > keep:
            if s.world.sitting:
                s.send(packets.build_request_action_use(0))
                s.wait_until(lambda: not s.world.sitting, 2.0)
            self.note = f"follows {self.leader} ({far:.0f})"
            self._sat_for_leader = False
            self.nav.move_to(Point(int(spot[0]), int(spot[1]), int(spot[2])), arrive=stop_at, timeout=6.0,
                             interrupt=lambda: stop() or bool(self.wanted(time.time())))
            return
        if leader_sits and not s.world.sitting:
            s.send(packets.build_request_action_use(0))
            self._sat_for_leader = True
            s.wait_until(lambda: s.world.sitting, 2.0)
        elif not leader_sits and s.world.sitting and self._sat_for_leader:
            s.send(packets.build_request_action_use(0))
            self._sat_for_leader = False
            s.wait_until(lambda: not s.world.sitting, 2.0)
        self.note = f"by {self.leader}" + (" (sits)" if s.world.sitting else "")

    def _hold(self, stop: Callable[[], bool]) -> None:
        s = self.session
        if s.distance(self.anchor.x, self.anchor.y) > HOLD_FAR:
            self.anchor = Point(*map(int, s.position))  # taken far away (a teleport, a scroll): this is the spot now
        if s.distance(self.anchor.x, self.anchor.y) > HOLD_RADIUS:
            self.note = "back to its spot"
            self.nav.move_to(self.anchor, arrive=HOLD_RADIUS / 2, timeout=20.0,
                             interrupt=lambda: stop() or bool(self.wanted(time.time())))
        else:
            self.note = "holds its spot"

    def _healer_ready(self) -> bool:
        healer = self.healer_id()
        if healer is None:
            return not self.members()  # alone: nobody to wait for
        spot, m = self.where(healer), self.members().get(healer, {})
        if spot is None or self.session.distance(spot[0], spot[1]) > self.tuning["healer_near"]:
            return False
        return not m.get("max_mp") or m.get("cur_mp", 0) / m["max_mp"] >= self.tuning["healer_mp"]

    def _healer_spot(self) -> Point:
        """Where the healer is (the character's own spot without one in sight): the pulls are measured from it."""
        spot = self.where(self.healer_id())
        return Point(*map(int, spot)) if spot is not None else Point(*self.session.position)

    def _reachable(self, mob: int, entry: dict, now: float) -> bool:
        """Whether the geodata has a way to the monster no longer than ``detour_max`` times the straight line."""
        known = self._reach.get(mob)
        if known is not None and known[1] > now:
            return known[0]
        s = self.session
        geomap = getattr(self.nav, "geomap", None)
        ok = True
        if geomap is not None:
            start = Point(*map(int, s.position))
            goal = Point(int(entry["x"]), int(entry["y"]), int(entry.get("z", start.z)))
            way = geomap.find_path(start, goal)
            if way is None:
                ok = False
            else:
                points = [start, *way]
                length = sum(math.hypot(b.x - a.x, b.y - a.y) for a, b in zip(points, points[1:]))
                straight = math.hypot(goal.x - start.x, goal.y - start.y)
                end = points[-1]
                ok = math.hypot(goal.x - end.x, goal.y - end.y) <= 200 and length <= straight * self.tuning["detour_max"] + 300
        self._reach[mob] = (ok, now + 30.0)
        return ok

    def _give_up(self, mob: int, now: float, why: str) -> None:
        log.info("Gives up the pull %d: %s", mob, why)
        self._skip[mob] = now + self.tuning["unreachable_s"]
        self.session.journal.write({"kind": "pull_given_up", "status": "note", "target": mob, "why": why})
        if self.pull == mob:
            self.pull = 0

    def _keep_pull(self, now: float) -> None:
        """The pull stays the target until it dies; it is given up only when it cannot be reached or hurt."""
        if not self.pull:
            return
        s = self.session
        if s.world.ignored.get(self.pull, 0.0) > now + HIDE_S + 1.0:
            self._give_up(self.pull, now, "the executor cannot hit it")
            return
        entry = s.world.char.radar.entries.get(self.pull, {})
        on_me = entry.get("attacking_me_until", 0.0) > now or self.pull in self.party_hits
        if not on_me and now - self._pull_at > self.tuning["pull_timeout_s"]:
            self._give_up(self.pull, now, "not reached in time")
            return
        if not on_me and s.world.target_id != self.pull and now - self._engaged_at > 5.0:
            self._engage(self.pull)  # the model let it go before it came

    def _choose_pull(self, now: float) -> None:
        """
        The next monster: the one nearest the healer (the room is cleared outwards from where the party stands), on
        the same floor, within ``pull_radius`` of the healer, with a way to it. Not while resting with the room
        clear: then the party rests until it is up or monsters come back.
        """
        s = self.session
        if self.pull or s.world.target_alive() or self.fighter.attackers(now) or self.on_party:
            return
        char = s.char
        if char.max_hp and char.cur_hp / char.max_hp < self.tuning["pull_hp"] or not self._healer_ready():
            return
        room = self.room_monsters(now)
        if not room and self._recovering():
            self.note = "rests (the room is clear)"
            return
        home = self._healer_spot()
        z = s.position[2]
        # the nearest first; with none within pull_radius the rest of the room (room_radius) too, as a tank goes to the
        # far end for the next one instead of sitting down - but never past the radius of the directive
        reach = self.radius if self._radius else max(self.radius, self.tuning["room_radius"])
        candidates = []
        for oid, e in list(s.char.radar.entries.items()) + list(s.world._ignored_entries.items()):
            npc = s.npcs.get(oid)
            if npc is None or npc.dead or not npc.attackable or e.get("by_other_until", 0.0) > now:
                continue
            if self._skip.get(oid, 0.0) > now:
                continue  # given up a moment ago
            if abs(e.get("z", z) - z) > 250:
                continue  # another floor: above ground, or a level down
            far = math.hypot(e["x"] - home.x, e["y"] - home.y)
            if far <= reach:
                candidates.append((far, oid, e))
        for far, oid, e in sorted(candidates, key=lambda c: c[0]):
            if not self._reachable(oid, e, now):
                self._give_up(oid, now, "no way to it")
                continue
            if s.world.sitting:
                s.send(packets.build_request_action_use(0))  # monsters came back: up
            self.pull, self._pull_at, self._pulled_back = oid, now, False
            self.anchor = home
            log.info("Pulls %s (%.0f from the healer)", e.get("name"), far)
            self.note = f"pulls {e.get('name')}"
            if self.say is not None and self.members() and now - self._said_pull_at > PULL_SAY_S:
                name = self._mob_name(oid, e)
                self.say(f"в тому кінці ще {name}, тягну" if far > self.radius else f"беру {name}")
                self._said_pull_at = now
            self._engage(self.pull)
            return

    def _recovering(self) -> bool:
        """Sitting (or about to) because HP or MP is not back yet."""
        s, t = self.session, self.tuning
        char = s.char
        hp = char.cur_hp / char.max_hp if char.max_hp else 1.0
        mp = char.cur_mp / char.max_mp if char.max_mp else 1.0
        if s.world.sitting:
            return min(hp, mp) < t["rest_until"]
        return min(hp, mp) < t["sit_below"]

    def _pull_back(self, now: float, stop: Callable[[], bool]) -> bool:
        """The pulled monster is on the character: back to the healer once, so the fight is where the heals are."""
        if self._pulled_back or not self.members():
            return False
        s = self.session
        entry = s.world.char.radar.entries.get(self.pull, {})
        if entry.get("attacking_me_until", 0.0) <= now:
            return False
        self._pulled_back = True
        home = self._healer_spot()
        if s.distance(home.x, home.y) <= self.tuning["pull_back"]:
            return False
        self.note = "pulls it to the healer"
        self.nav.move_to(home, arrive=self.tuning["tank_stop"], timeout=8.0,
                         interrupt=lambda: stop() or bool(self.threats(time.time())))
        return True

    def _mob_name(self, oid: int, entry: dict) -> str:
        """The monster's name for the chat: the datapack's when the radar has only the title's markers (Lv 30 [G])."""
        name = str(entry.get("name") or "")
        npc = self.session.npcs.get(oid)
        if (not name or name.startswith("Lv ") or "[" in name) and npc is not None:
            return npc_data.get_npc_name(npc.npc_id) or name
        return name

    def _engage(self, mob: int) -> None:
        """Take the monster as the target and attack it: the model alone does not walk to a passive one far off."""
        s = self.session
        world = s.world
        self._unhide(mob)
        x, y, z = s.position
        s.send(packets.build_action(mob, x, y, z))
        world.target_id = mob
        s.send(packets.build_attack_request(mob, x, y, z))
        self._engaged_at = time.time()

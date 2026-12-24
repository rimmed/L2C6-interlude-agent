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
import struct
import random
import time
from typing import Callable

from l2_client import packets
from l2_client.packets import GameServerPacket as G
from l2_client.tools.data import npc_data

from .. import buffsets
from ..combat import CombatConfig, Fighter
from ..knowledge import Point
from ..navigation import Navigator
from ..roles import heals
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
TAUNTS = frozenset({18, AGGRESSION})  # Aura of Hate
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
#: the spoiler: Spoil, the system messages that it took, Sweeper; casts of Spoil at one monster at most, the seconds
#: the fight waits after a cast, a spoiled corpse is swept this many times at most this often
SPOIL, SPOILED, SWEEPER = 254, (612, 357), 42
SPOIL_TRIES, SPOIL_WAIT_S, SWEEP_TRIES, SWEEP_EVERY_S = 3, 1.5, 3, 1.5
#: the dancer: a dance is danced again this long before it ends, with a fighter of the party this close (they reach
#: 1000, in a clear line only); a cast not seen starting this long after it was asked for is asked for again
DANCE_AGAIN_S, DANCE_REACH, DANCE_START_S = 10.0, 600.0, 1.5
#: a dance costs this much and half of it more for each one already on the dancer (CreatureStat.getMpConsume)
DANCE_MP, DANCE_MP_MORE = 60.0, 30.0
MANA_POTION, MANA_POTION_EVERY_S = 728, 15.0
#: the scrolls that raise a player (Scroll of Resurrection, the event's and the ordinary Blessed one), the first there is
#: is read; from this close, at most this often on one member (the cast takes 15 s)
RAISE_SCROLLS = (737, 9157, 3936)
RAISE_RANGE, RAISE_EVERY_S, RAISE_CAST_S = 300.0, 40.0, 17.0
#: several members may have a scroll: each next one (by object id) begins this much later, and not at all for this long
#: while another stands with the dead one as its target
RAISE_TURN_S, RAISE_LEFT_S = 3.0, 25.0
#: no hit on the target and not a step (this many units) for so long: walk to the leader who fights it, this close; not
#: when it is that close already
STOOD_S, STOOD_NEAR, WALK_ROUND_TO, WALK_ROUND_MIN = 3.0, 30.0, 50.0, 80.0
#: standing this long before a target out of reach is being stuck: walk up to it, this close
HALTED_S, WALK_UP_TO = 1.8, 60.0
#: those who fight from afar with spells (the orc mystics fight hand to hand too)
SPELL_CLASSES = frozenset({*range(10, 18), *range(25, 31), *range(38, 44), *range(94, 99), 103, 104, 105, 110, 111, 112})
#: a target this close and not hit for so long is struck; the lead says at most this often that it waits for the MP
STRIKE_REACH, STRIKE_AGAIN_S = 90.0, 1.7
SAY_MP_S, SAY_MP = 90.0, ("чекаю на твою ману", "відновлюй ману, поки не тягну", "мани мало, почекаємо")
ASK_HEAL_S, ASK_HEAL = 45.0, ("хіл!", "хп мало, хіл плз", "хілни мене")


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
        #: the dancer: dance -> when it was last seen to start, the one asked for and when, the last mana potion
        self._danced_at: dict[int, float] = {}
        self._dance_asked: tuple[int, float] = (0, 0.0)
        self._mana_at = 0.0
        #: dead member -> when this character last read a scroll for it
        self._raised_at: dict[int, float] = {}
        self._fallen_at: dict[int, float] = {}  # a dead member -> when it was first seen with no fight on
        self._reading_until = 0.0
        self._struck_at = self._said_mp_at = 0.0
        self._halted: tuple = (0.0, None, 0)  # since when it stands, where, with which target
        self._stood_for = 0  # the target of that time
        self._stood: tuple[float, tuple[float, float] | None] = (0.0, None)  # since when the character stands, where
        self._asked_heal_at = 0.0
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
        healers = [o for o, m in members.items() if heals(m)]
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
                self._place(body, attack)
        elif pid == G.MAGIC_SKILL_USE:
            cast = packets.parse_magic_skill_use(body)
            if cast and cast["caster_id"] != cast["target_id"]:
                self._note(cast["caster_id"], [cast["target_id"]], now)

    def _place(self, body: bytes, attack: dict) -> None:
        """
        The radar keeps a monster where it was first seen. Once it has come to the tank the way "to it" leads off,
        around a corner, and the character runs there and back between the blows. A blow tells where both stand:
        attacker x/y/z after the first hit, target x/y/z at the end.
        """
        world, party = self.session.world, set(self.members()) | {self.session.char.object_id}
        attacker, target = attack["attacker_id"], attack["hits"][0][0]
        if len(body) < 40 or not party & {attacker, target}:
            return
        for oid, spot in ((attacker, struct.unpack_from("<iii", body, 14)),
                          (target, struct.unpack_from("<iii", body, len(body) - 12))):
            entry = world.char.radar.entries.get(oid) or world._ignored_entries.get(oid)
            if entry is not None and any(spot):
                entry["x"], entry["y"], entry["z"] = spot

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
        front = self._front_id()
        for mob, (who, at) in self.on_party.items():
            if who == me or who == front or now - at > self.tuning["guard_s"]:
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
                fought = target in self.party_hits or target in self.on_party
                if self.role != "dps" or fought:  # a damage dealer lets the tank hit it first
                    out.add(target)
                if self._front_id() is not None and fought and self._unhide(target) is not None \
                        and not (target in self.session.npcs and self.session.npcs[target].dead):
                    out = {target}  # one after the other with the tank, not a bit of each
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
            fighter.cfg.potion_hp = CombatConfig.potion_hp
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
        self._ask_for_heal(now)
        fighter.cfg.potion_hp = self.tuning["potion_hp_healer"] if self._healer_near() else CombatConfig.potion_hp
        if not guarding and self._dance(now, fighting):
            self.note = "dances"
            return
        if not fighting and self._raise_fallen(now, stop):
            return
        if fighting and (self._walk_up(now, wanted, stop) or self._walk_round(now, stop)):
            return
        if fighting:
            self._keep_hitting(now, wanted)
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
            if self.note == "waits for the healer":
                self._say_waits_for_mp(now)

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

    def _front_id(self) -> int | None:
        """
        For a damage dealer behind a tank: that tank's id. The monsters on it are where they should be: no reason for
        the guard, which would hop from one to the other.
        """
        if self.way != "follow" or self.role != "dps":
            return None
        leader = self.member_id(self.leader)
        mystic = self.members().get(leader, {}).get("class_id") in buffsets.MYSTIC_CLASSES
        return None if mystic else leader

    def _knows(self, skill: int) -> bool:
        return any(sk.get("id", sk.get("skill_id")) == skill for sk in self.session.char.skills)

    def _use(self, item_id: int) -> bool:
        items = self.session.items_of(item_id)
        if items:
            self.session.send(packets.build_use_item(items[0]["object_id"]))
        return bool(items)

    def _dance(self, now: float, fighting: bool) -> bool:
        """
        The part of who knows dances or songs in a fight: keep on the party near it those of :data:`buffsets.BATTLE`
        that serve its members, each again before it ends. ``True`` while this tick is the dance's. Between the fights
        they run out: the MP comes back.
        """
        s = self.session
        world, char = s.world, s.char
        if not self.tuning["dances"] or not fighting or world.sitting:
            return False
        known = [b for b in buffsets.BATTLE if self._knows(b[0])]
        if not known or known[0][0] in buffsets.DANCES and not self._duals():
            return False
        asked, at = self._dance_asked
        if asked:
            if world.cast_until > at:  # it started
                self._danced_at[asked] = at
                self._dance_asked = (0, 0.0)
                log.info("Dances %d (%d MP left)", asked, char.cur_mp)
                s.journal.write({"kind": "dance", "status": "note", "skill": asked, "mp": char.cur_mp})
            elif now - at < DANCE_START_S:
                return True
            else:
                self._dance_asked = (0, 0.0)
        if now < world.cast_until:
            return any(t > now - 5.0 for t in self._danced_at.values())
        # with none of those who fight near (the tank went for the next one) a dance would be for itself alone
        mates = [(o, m) for o, m in self.members().items() if m.get("cur_hp", 1) > 0 and not heals(m)]
        audience = {"mystic" if m.get("class_id") in buffsets.MYSTIC_CLASSES else "fighter" for o, m in mates
                    if (p := self.where(o)) is not None and s.distance(p[0], p[1]) <= DANCE_REACH}
        if mates and not audience:
            return False
        audience.add("")
        if not mates:  # alone, or with a healer: for itself
            audience.add("fighter")
        on = {b.get("skill_id") for b in getattr(char, "buffs", None) or []}
        mp = char.cur_mp / char.max_mp if char.max_mp else 1.0
        cost = DANCE_MP + DANCE_MP_MORE * len(on & (buffsets.DANCES | buffsets.SONGS))
        for dance, share, whom in known:
            if whom not in audience:
                continue
            if dance == buffsets.DANCE_OF_LIGHT and not self._undead_target():
                continue
            left = self._danced_at.get(dance, 0.0) + buffsets.PARTY_LASTS_S - now
            if dance in on and left > DANCE_AGAIN_S or s.encoder._cooldown_until.get(dance, 0.0) > now:
                continue
            if mp < share or char.cur_mp < cost:
                break  # the first ones matter most: the MP is saved for them
            s.send(packets.build_use_skill(dance))
            self._dance_asked = (dance, now)
            return True
        if mp < self.tuning["dancer_mp_potion"] and now - self._mana_at > MANA_POTION_EVERY_S:
            self._mana_at = now
            self._use(MANA_POTION)
        return False

    def _walk_up(self, now: float, wanted: set[int], stop: Callable[[], bool]) -> bool:
        """
        Whoever fights hand to hand stands before a target out of reach: walk to it. An attack order walks straight
        and ends at the first corner without a word, while the character believes it went on: the server's own
        place comes back with the first step of an ordinary walk, which goes around.
        """
        s, world = self.session, self.session.world
        x, y, _ = s.position
        target = world.target_id
        entry = world.char.radar.entries.get(target) if target in wanted else None
        moving = s.motion is not None and not s.motion.arrived(now)
        if self._halted[1] is None or s.distance(*self._halted[1]) > STOOD_NEAR or target != self._halted[2] \
                or moving or now < world.cast_until:
            self._halted = (now, (x, y), target)
        if entry is None or not world.target_alive() or world.sitting or not self._melee() \
                or now - max(self._halted[0], getattr(world, "last_hit_at", 0.0)) < HALTED_S \
                or not STRIKE_REACH < s.distance(entry["x"], entry["y"]) <= LEADER_AWAY:
            return False
        self._halted = (now, (x, y), target)
        spot = Point(int(entry["x"]), int(entry["y"]), int(entry.get("z", s.position[2])))
        log.info("Halted at %s, %.0f from %s: walks up to it", s.position, s.distance(spot.x, spot.y), target)
        s.journal.write({"kind": "walk_up", "status": "note", "at": list(s.position), "to": [spot.x, spot.y],
                         "target": target})
        self.note = "walks up to the target"
        s.send(packets.build_move_to_location(spot.x, spot.y, spot.z, *s.position))
        s.wait_until(lambda: s.motion is not None and not s.motion.arrived(time.time()), 0.5)

        def there() -> bool:
            mob = world.char.radar.entries.get(target)
            return stop() or mob is None or s.distance(mob["x"], mob["y"]) <= WALK_UP_TO

        self.nav.move_to(spot, arrive=WALK_UP_TO, timeout=8.0, interrupt=there)
        if world.target_alive():
            s.send(packets.build_attack_request(target, *s.position))
        return True

    def _melee(self) -> bool:
        weapon = (getattr(self.session.encoder, "_equipment", None) or ("",))[0]
        return weapon != "BOW" and getattr(self.session.char, "class_id", 0) not in SPELL_CLASSES

    def _walk_round(self, now: float, stop: Callable[[], bool]) -> bool:
        """
        Behind the leader: the target is not hit and the character stands. The server walks an attacker straight at
        its target, with no way around a pillar, and the monster may stand elsewhere than it was last seen to go; the
        leader who fights it is beside it, so walk to the leader (an ordinary walk does go around).
        """
        s = self.session
        x, y, _ = s.position
        target = s.world.target_id
        if self._stood[1] is None or s.distance(*self._stood[1]) > STOOD_NEAR or target != self._stood_for \
                or now < s.world.cast_until:  # standing before the fight or in a dance is not being stuck
            self._stood, self._stood_for = (now, (x, y)), target
        leader = self.member_id(self.leader) if self.way == "follow" else None
        spot = self.where(leader)
        if spot is None or not s.world.target_alive() or s.player_targets.get(leader, (0,))[0] != target \
                or now < s.world.cast_until or s.world.sitting \
                or now - max(self._stood[0], getattr(s.world, "last_hit_at", 0.0)) < STOOD_S \
                or not WALK_ROUND_MIN < s.distance(spot[0], spot[1]) <= LEADER_AWAY:
            return False
        self._stood = (now, (x, y))  # the next try only after another STOOD_S
        log.info("Stands at %s without a hit on %s: walks to %s", s.position, target, self.leader)
        s.journal.write({"kind": "walk_round", "status": "note", "at": list(s.position), "to": [spot[0], spot[1]],
                         "target": target})
        self.note = "walks around to the target"
        self.nav.move_to(Point(int(spot[0]), int(spot[1]), int(spot[2])), arrive=WALK_ROUND_TO, timeout=5.0,
                         interrupt=lambda: stop() or not s.world.target_alive())
        return True

    def _keep_hitting(self, now: float, wanted: set[int]) -> None:
        """
        A target of the fight within reach and no hit on it for a while: strike. Choosing a target stops the blows
        and the model at times looks from one monster to another for seconds.
        """
        s, world = self.session, self.session.world
        target = world.char.radar.entries.get(world.target_id) if world.target_id in wanted else None
        if target is None or not world.target_alive() or world.sitting or now < world.cast_until \
                or now - max(getattr(world, "last_hit_at", 0.0), self._struck_at) < STRIKE_AGAIN_S \
                or s.distance(target["x"], target["y"]) > STRIKE_REACH:
            return
        self._struck_at = now
        s.send(packets.build_attack_request(world.target_id, *s.position))

    def _say_waits_for_mp(self, now: float) -> None:
        """The healer is here and alive, its MP is low: say why nothing is pulled (a party asks itself otherwise)."""
        m = self.members().get(self.healer_id()) or {}
        if self.say is None or not m.get("max_mp") or m.get("cur_hp", 1) <= 0 or now - self._said_mp_at < SAY_MP_S \
                or m.get("cur_mp", 0) / m["max_mp"] >= self.tuning["healer_mp"]:
            return
        self._said_mp_at = now
        self.say(SAY_MP[int(now) % len(SAY_MP)])

    def _duals(self) -> bool:
        """Dual swords in hand (no dance without them; a song needs no weapon)."""
        s = self.session
        for item in getattr(s.char, "items", None) or []:
            row = s.knowledge.item(item["item_id"]) if item.get("equipped") else None
            if row is not None and row["type"] == "Weapon":
                return row["weapon_type"] == "DUAL"
        return False

    def _undead_target(self) -> bool:
        npc = self.session.npcs.get(self.session.world.target_id)
        return npc is not None and npc_data.get_npc_race(npc.npc_id) == "UNDEAD"

    def _raise_fallen(self, now: float, stop: Callable[[], bool]) -> bool:
        """
        After the fight: a dead member with nobody left to raise it (the healer itself fell) is raised with a Scroll
        of Resurrection. ``True`` while the character is at it.
        """
        s = self.session
        if now < self._reading_until:
            self.note = "reads a scroll of resurrection"
            return True
        members = self.members()
        dead = {o: m for o, m in members.items() if m.get("max_hp", 0) > 0 and m.get("cur_hp", 1) <= 0}
        self._fallen_at = {o: self._fallen_at.get(o, now) for o in dead}
        scroll = next((i for i in RAISE_SCROLLS if s.items_of(i)), None) if dead else None
        if scroll is None or self.fighter.attackers(now):
            return False
        if any(heals(m) and o not in dead for o, m in members.items()):
            return False  # the healer does it
        for oid in sorted(dead, key=lambda o: not heals(dead[o])):  # the healer first
            spot = self.where(oid)
            if spot is None or now - self._raised_at.get(oid, 0.0) < RAISE_EVERY_S:
                continue
            far = s.distance(spot[0], spot[1])
            if far > LEADER_AWAY:
                continue
            lain = now - self._fallen_at[oid]
            living = [o for o in members if o not in dead]
            if lain < RAISE_TURN_S * sum(o < s.char.object_id for o in living) \
                    or lain < RAISE_LEFT_S and any(s.player_targets.get(o, (0,))[0] == oid for o in living):
                continue
            if s.world.sitting:
                s.send(packets.build_request_action_use(0))
                s.wait_until(lambda: not s.world.sitting, 2.0)
            if far > RAISE_RANGE:
                self.note = "goes to raise"
                self.nav.move_to(Point(*map(int, spot)), arrive=RAISE_RANGE / 2, timeout=6.0,
                                 interrupt=lambda: stop() or bool(self.wanted(time.time())))
                return True
            x, y, z = s.position
            s.send(packets.build_action(oid, x, y, z))
            s.world.target_id = oid
            self._use(scroll)
            self._raised_at[oid], self._reading_until = now, now + RAISE_CAST_S
            log.info("Reads a Scroll of Resurrection for %s", dead[oid].get("name"))
            s.journal.write({"kind": "raise_scroll", "status": "note", "target": oid})
            if self.say is not None:
                self.say("піднімаю свитком, секунду")
            return True
        return False

    def _healer_near(self) -> bool:
        s = self.session
        for oid, m in self.members().items():
            spot = self.where(oid) if heals(m) and m.get("cur_hp", 1) > 0 else None
            if spot is not None and s.distance(spot[0], spot[1]) <= self.tuning["healer_near"]:
                return True
        return False

    def _ask_for_heal(self, now: float) -> None:
        """Little HP and a healer near: say so, as a player does when the bar is not looked at."""
        char = self.session.char
        if self.say is None or not char.max_hp or char.cur_hp <= 0 \
                or char.cur_hp / char.max_hp >= self.tuning["ask_heal_hp"] or now - self._asked_heal_at < ASK_HEAL_S:
            return
        if any(heals(m) and m.get("cur_hp", 1) > 0 for m in self.members().values()):
            self._asked_heal_at = now
            self.say(random.choice(ASK_HEAL))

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
        # the dances and songs are kept by _dance: the model would cast them whenever it has the MP
        masked = frozenset(known - set(allowed)) | ((buffsets.DANCES | buffsets.SONGS) & known)
        if self.role == "dps":
            masked |= TAUNTS & known  # the monsters stay on the tank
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
        if self.healer and healer not in self.members():
            return False  # the healer it is to play with has not come yet
        if healer is None:
            return not self.members()  # alone: nobody to wait for
        spot, m = self.where(healer), self.members().get(healer, {})
        if m.get("max_hp") and m.get("cur_hp", 1) <= 0:
            return False  # dead: raised first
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

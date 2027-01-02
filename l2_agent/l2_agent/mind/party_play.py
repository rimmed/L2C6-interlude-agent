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

In the catacombs and necropolises the rules of the rooms hold (:mod:`..rooms.keeper`): who leads the party there clears
one room after the other by itself and takes a fight that goes badly out into the corridor. With no word at all
(``auto``) the tank leads, without one the party's leader; the others follow. One told to follow begins by itself when
its leader stands among monsters for a while. Only «стій» and a ``hold`` of the mind keep the character where it is.
"""

from __future__ import annotations

import importlib
import logging
import math
import random
import time
from typing import Callable

from l2_actor.executor import drains_mana
from l2_client import packets
from l2_client.constants import NUKERS
from l2_client.packets import GameServerPacket as G
from l2_client.tools.data import npc_data

from .. import buffsets
from .. import cubics as cubic_skills
from .. import servitors as _servitors
from ..approach import LONGEST, SPELL_CLASSES
from ..combat import TOO_STRONG, CombatConfig, Fighter, by_raid, raid_spots
from ..density import PACK, most_tough
from ..knowledge import Point
from ..navigation import Navigator
from ..pets.keeper import companion
from ..raid import play as _raid
from ..raid import roles as _raid_roles
from ..raid.permit import forbidden
from ..rift import play as _rift
from ..rift import room as _rift_room
from ..roles import heals, role_of, roots_caster, tanks, taunts
from ..rooms.keeper import HURT, MATE_HP, MIND_MP, RESTED_HP, WORDS, Order
from ..session import Session
from ..sight.verdict import Verdicts
from ..spells import spell_ready
from ..tactics import choice as _choice
from ..tactics import fight as _fight
from ..tactics import plan as _plan
from ..tactics import preparation as _preparation
from ..tactics import runner as _runner
from ..tactics import view as _view
from . import cubics as _cubics
from . import servitor as _servitor
from . import strangers as _strangers
from . import supplies as _supplies
from . import waiting as _waiting
from .directives import ASKED_REST
from .tuning import DEFAULTS

if "PartyPlay" in globals():  # a hot reload of this file takes its parts along
    for _part in (_waiting, _supplies, _cubics, _servitors, _servitor, _view, _plan, _choice, _fight, _preparation, _runner,
                  _strangers, _raid_roles, _raid, _rift_room, _rift):
        importlib.reload(_part)
Cubics, Supplies, Waiting = _cubics.Cubics, _supplies.Supplies, _waiting.Waiting
ServitorKeeper, Strangers = _servitor.ServitorKeeper, _strangers.Strangers
PartyFight, Preparation = _fight.PartyFight, _preparation.Preparation
AGGRESSION, AURA_OF_HATE, MANA_POTION = _fight.AGGRESSION, _fight.AURA_OF_HATE, _preparation.MANA_POTION

log = logging.getLogger(__name__)

#: the leader's target counts this long after it chose it
LEADER_TARGET_S = 60.0
#: monsters kept off the radar are let back after this long
HIDE_S = 1.5
#: hold: back to the spot when farther than this
HOLD_RADIUS = 300.0
#: ... and gives a spot up after so many walks that led no nearer
HOLD_TRIES = 2
#: hold: a spot farther than this is not walked back to
#: a leader farther than this went to a town (a scroll, a death): the follower waits at its spot instead of walking after
LEADER_AWAY = 4000.0
HOLD_FAR = 3000.0
#: the one in front pulls nothing new while one of the party is on its way to it (from so far to so far off, out of any town),
#: for so long, and not again for that one so soon. 2026-12-31: 22 of 82 deaths on walks were on the way after it
STRAGGLES, STRAGGLE_S, STRAGGLE_AGAIN_S = (1500.0, 8000.0), 60.0, 240.0
#: a pulled monster that hits nobody is followed so far past the edge of the directive's ground
FIELD_EDGE = 400.0
#: ... and the ground goes along with the party to monsters so little past its edge, one such step at a time, until its middle
#: is this share of its radius from where the directive put it (2026-12-27: without an end the party hunted its way out)
FIELD_STEP, FIELD_DRIFT = 1500.0, 1.0
#: the way to a monster was too long (:data:`..approach.LONGEST`): measured again after this long
TOO_FAR_S = 5.0
#: a monster so much higher or lower is on another floor, but a hillside of this slope is one with its foot (the way tells)
FLOOR, SLOPE = 250.0, 0.45
#: why nothing is pulled goes to the journal when it changes, at most so often
REFUSED_S = 20.0
EMERGENCY_SKILLS = frozenset({92, 110})  # Shield Stun, Ultimate Defense
#: back to "free" only this far above the limit, so the tier does not flicker
MP_HYSTERESIS = 0.05
#: an archer before a raid boss uses skills only above this share of its MP
ARCHER_FREE = 0.6
#: the spoiler: Spoil, the system messages that it took, Sweeper; casts of Spoil at one monster at most, the seconds
#: the fight waits after a cast, a spoiled corpse is swept this many times at most this often
SPOIL, SPOILED, SWEEPER = 254, (612, 357), 42
SPOIL_TRIES, SPOIL_WAIT_S, SWEEP_TRIES, SWEEP_EVERY_S = 3, 1.5, 3, 1.5
#: the scrolls that raise a player (Scroll of Resurrection, the event's and the ordinary Blessed one), the first there is
#: is read; from this close, at most this often on one member (the cast takes 15 s)
RAISE_SCROLLS = (737, 9157, 3936)
RAISE_RANGE, RAISE_EVERY_S, RAISE_CAST_S = 300.0, 40.0, 17.0
#: several members may have a scroll: each next one (by object id) begins this much later, and not at all for this long
#: while another stands with the dead one as its target
RAISE_TURN_S, RAISE_LEFT_S = 3.0, 25.0
#: a living healer is given this long to raise a member before others read a scroll
HEALER_RAISES_S = 25.0
#: a target this close and not hit for so long is struck
STRIKE_REACH, STRIKE_AGAIN_S = 90.0, 1.7
#: in a dungeon: this close to the leader (the ways turn), and to one that sits; the same word about the rooms again after this long
FOLLOWS_BY, SITS_BY, SAY_ROOM_S = 400.0, 200.0, 300.0
#: the scroll out of a dungeon with no room for the character alone: read once, again only after this long
SCROLL_OF_ESCAPE, ESCAPE_S = 736, 60.0
ASK_HEAL_S, ASK_HEAL = 45.0, ("хіл!", "хп мало, хіл плз", "хілни мене")


class PartyPlay:
    """One of the three ways to play with the party."""

    #: the tank's skills whose effect is on it now
    _defence_on: frozenset = frozenset()
    #: the leader went far away (a town) and the character waits at the spot where it was then
    _away = False
    #: the spoiler's monsters: id -> {"tries", "at", "ok", "sweeps", "swept_at"} (a class default for hot reload)
    _spoils: dict[int, dict] = {}  # noqa: RUF012 (replaced per object in __init__)

    def __init__(self, session: Session, fighter: Fighter, nav: Navigator, way: str = "hold", leader: str = "",
                 role: str = "tank", healer: str = "", anchor: Point | None = None, radius: float | None = None,
                 tuning: dict | None = None, auto: bool = False, persona=None, raid: int | None = None,
                 rift: int | None = None):
        if way not in ("follow", "lead", "hold"):
            raise ValueError(way)
        self.session = session
        self.fighter = fighter
        self.nav = nav
        self.way = way
        self.leader = leader
        #: what the mind asked for (in a dungeon the way and the leader follow from who leads); ``auto``: nothing at all
        self.asked, self.asked_leader, self.auto = way, leader, auto
        self.rooms = getattr(fighter, "rooms", None)
        self.in_rooms = False
        #: how the party fights in a dungeon: one for the character, whatever new play a word brings
        self.tactics = _runner.TacticRunner.of(self.rooms, session)
        self._said_room: dict[str, float] = {}
        #: who leads us lies dead or is on its way back: nobody goes on without it
        self.bereft = False
        self._escaped_at = 0.0
        #: the room we were in when somebody said to go on
        self._further_from = 0
        self.role = role if role in ("tank", "dps", "support", "spoiler") else "tank"
        self._spoils = {}
        self.healer = healer
        self.anchor = anchor or Point(*session.position)
        #: walks back to the anchor in a row that brought the character no nearer
        self._no_nearer = 0
        #: the numbers (:mod:`tuning`): the mind's dict, which it reloads when tuning.json changes
        self.tuning = tuning if tuning is not None else dict(DEFAULTS)
        self._radius = radius
        #: the ground the directive names, a place and a radius: the party does not hunt its way out of it
        self.field = anchor if way == "lead" and radius else None
        self.pull: int = 0
        self._pull_at = 0.0
        self._pulled_back = False
        self._engaged_at = 0.0
        #: monsters the pull gave up on (the executor could not hit them): id -> until when
        self._skip: dict[int, float] = {}
        #: monsters with too long a way to them -> when it is measured again
        self._too_far: dict[int, float] = {}
        #: a monster the mind named to fight: (id, until when)
        self._focus: tuple[int, float] = (0, 0.0)
        #: where the directive put it, and since when no word to go on has moved it
        self._field_from, self._field_word = self.field, time.time()
        #: the monsters in sight that are not pulled: (how far, why), the nearest first; when that went to the journal
        self.refused: list[tuple[float, str]] = []
        self._refused_at, self._refused_as = 0.0, frozenset()
        self._budget = ""
        self._resting_said = False
        #: says a line in the party chat (set by the mind), e.g. when it sits down for MP
        self.say: Callable[..., None] | None = None  # (text, holds=None): not said when it does not hold once typed
        self._sat_for_leader = False
        #: whether a spot lies in a town (set by the mind); who is waited for on its way to us, since when
        self.in_a_town: Callable[[float, float], bool] = lambda _x, _y: False
        self._late: dict[int, float] = {}
        #: dead member -> when this character last read a scroll for it
        self._raised_at: dict[int, float] = {}
        self._fallen_at: dict[int, float] = {}  # a dead member -> when it was first seen with no fight on
        self._reading_until = 0.0
        self._struck_at = 0.0
        #: why a leader does not pull now; the shots of the character
        self.waiting = Waiting(self)
        self.supplies = Supplies(self)
        self.preparation = Preparation(self, Cubics(self), companion(session, ServitorKeeper))
        #: the other parties around, and which monsters are theirs
        self.strangers = Strangers.of(session)
        #: whom to fight: the picture of the fight, the plan and the choice
        self.fight = PartyFight(self, persona)
        self._asked_heal_at = 0.0
        self.note = ""
        #: the trip to a raid boss the directive names, or the one to a tier of the Dimensional Rift
        self.raid = _raid.RaidPlay.of(self, raid) if raid else _rift.RiftPlay.of(self, rift) if rift else None
        if (pets := getattr(session, "pet_keeper", None)) is not None:
            pets.outing = self.raid
        #: the way into the Rift and out (set by the mind)
        self.gate = None

    @property
    def radius(self) -> float:
        return self._radius or self.tuning["pull_radius"]

    @property
    def reach(self) -> float:
        """How far from the party a monster may stand to be pulled."""
        return self.radius if self._radius else max(self.radius, self.tuning["room_radius"])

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
        """Where another player is, ``None`` also when it is in another room of the Rift: no way leads there."""
        at = self.place_of(object_id)
        return None if at is not None and self.raid is not None and self.raid.behind(at) else at

    def place_of(self, object_id: int | None) -> tuple[int, int, int] | None:
        """Where another player is: in sight, else the party's position update."""
        if object_id is None:
            return None
        s = self.session
        if object_id in s.players:
            x, y = s.players[object_id]
            return x, y, s.position[2]
        pos = self.members().get(object_id, {}).get("pos")
        return tuple(pos) if pos else None

    def _straggler(self, now: float) -> str:
        """Who of the party is on its way to us and is waited for; "": nobody."""
        for oid, m in self.members().items():
            at = self.where(oid)
            far = self.session.distance(at[0], at[1]) if at is not None else 0.0
            since = self._late.get(oid)
            if m.get("cur_hp") == 0 or not STRAGGLES[0] < far < STRAGGLES[1] or self.in_a_town(at[0], at[1]):
                if since is not None and now - since > STRAGGLE_S + STRAGGLE_AGAIN_S or since is not None and far <= STRAGGLES[0]:
                    del self._late[oid]
                continue
            if since is None or now - since > STRAGGLE_S + STRAGGLE_AGAIN_S:
                since = self._late[oid] = now
            if now - since <= STRAGGLE_S:
                return m.get("name") or "a member"
        return ""

    def healer_id(self) -> int | None:
        oid = self.member_id(self.healer)
        if oid is not None:
            return oid
        members = self.members()
        healers = [o for o, m in members.items() if heals(m)]
        if healers:
            return healers[0]
        # the only other one, when its class is not known: two rogues waited for each other's MP
        return next((o for o, m in members.items() if len(members) == 1 and not m.get("class_id")), None)

    # ------------------------------------------------------------------
    # What the party fights
    # ------------------------------------------------------------------

    def listen(self, body: bytes, now: float) -> None:
        """Session listener: who of the party hits which monster, which monster hits whom of the party."""
        self.fight.listen(body, now)
        self.strangers.listen(body, now)
        if self.raid is not None:
            self.raid.listen(body, now)

    @property
    def on_party(self) -> dict[int, tuple[int, float]]:
        """Monster -> (which of us it hit, when)."""
        return self.fight.seen.on_us

    @property
    def party_hits(self) -> dict[int, float]:
        """Monster -> when one of us last hit it."""
        return {m: max(by.values()) for m, by in self.fight.seen.hit.items()}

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
        entry = self._unhide(mob)
        if entry is None or forbidden(self.session, entry.get("npc_id")) \
                or self._no_match(entry) and entry.get("attacking_me_until", 0.0) <= time.time() and mob not in self.on_party:
            return False
        self._focus = (mob, time.time() + seconds)
        self._engage(mob)
        return True

    def threats(self, now: float) -> list[int]:
        """The monsters that hit others of us and are ours to take."""
        return self.fight.threats(now)

    def wanted(self, now: float) -> set[int]:
        """The monster the character fights now (:mod:`..tactics`), empty: none."""
        return self.fight.wanted(now)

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
                    if self.rooms is not None and self.in_rooms:
                        self.rooms.fell(time.time())
                    return "dead"
                s.pump(0.05)
                self.tick(time.time(), stop)
        finally:
            s.listeners.remove(self.listen)
            fighter.approach.interrupt = None  # it asks this play: left behind, it ended every walk of the lone hunter
            fighter.cfg.others_mob_s = others
            fighter.keeps = 0
            fighter.plants = False
            fighter.cfg.potion_hp = CombatConfig.potion_hp
            s.encoder.excluded_skills = excluded
            if self.rooms is not None:
                self.rooms.own_rest(False)
            cfg.rest_mp, cfg.rest_hp, cfg.rest_until = rest
            self._budget = ""
            self.restrict(set(self.session.char.radar.entries), time.time() + HIDE_S)  # let everything back

    def tick(self, now: float, stop: Callable[[], bool] = lambda: False) -> None:
        s, fighter = self.session, self.fighter
        s.tracker.enabled = bool(self.tuning["tracking"])
        self._forget(now)
        if self._withdraws(now, stop):
            return
        if self.raid is not None and self.raid.tick(now, stop):
            return
        if fighter.leave_raid(now, stop):
            self.pull, self.note = 0, "runs from a raid boss"
            return
        guarding = self.fight.guard(now)
        fighter.approach.interrupt = lambda: stop() or not guarding and bool(self.threats(time.time()))
        fighter.cfg.potion_hp = _raid.POTION_HP if self._holds_boss() else self.tuning["potion_hp_healer"] if self._healer_near() \
            else CombatConfig.potion_hp
        doing = self.preparation.tick(now, self._in_fight(now), calm=not guarding and self._calm(now)) if not guarding else ""
        if doing:
            self.note = doing
            return
        if self.way == "lead" and not self.in_rooms:
            self._field_to_the_fight()
        if self.way == "lead" and not guarding and (self.raid is None or self.raid.hunts):
            self._keep_pull(now)
            if not self.in_rooms:
                self._choose_pull(now)
            if self.pull and self._pull_back(now, stop):
                return
        fighter.plants = self._holds_boss()
        self._drink(now)
        wanted = self.wanted(now)
        self.restrict(wanted, now)
        fighting = bool(wanted) or s.world.target_alive()
        self.supplies.share(now, quiet=not fighting and not self.fighter.attackers(now))
        self._mp_budget()
        self._rest_rules(now, fighting)
        self._ask_for_heal(now)
        if not fighting and self._raise_fallen(now, stop):
            return
        if fighting:
            if self.fight.sleep(now):
                self.note = "puts to sleep"
                return
            self.fight.hold(now)
            self._keep_hitting(now, wanted)
        if self.role == "spoiler" and self._spoiler(now):
            self.note = "spoil"
            return
        if fighting:
            self.waiting.tick(now, idle=False)
        # down for the others with its own HP and MP full: the rest of the fighter would get up, the asked one sit down
        # again (2026-12-26: so every few seconds for over a minute, until the leader was told to lead)
        own_rest = not self.in_rooms and not self._sat_for_leader and fighter.needs_rest() and not self._asked_to_rest(now)
        if fighting or fighter.loot_near() or own_rest:
            self._sat_for_leader = False
            if self.in_rooms and s.world.sitting:
                self.rooms.sit(False, now)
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
        if self._rests_as_asked(now):
            return
        if self.bereft:
            self._by_the_fallen(now, stop)
        elif self.on_raid and self.raid.stays:
            self.note = self.raid.note
        elif self.way == "follow":
            if self.tactics.follow(self, now, stop):
                self.note = self.tactics.note
            else:
                self._follow(now, stop)
            self.waiting.tick(now, idle=False)
        elif self.way == "hold":
            self._hold(stop)
        elif self.in_rooms:
            self._by_rooms(now, stop)
        elif self.raid is not None and not self.raid.hunts:
            self.note = self.raid.note  # over: what comes next is for the mind to say
        elif self.waiting.why(now) != "healer_far" or not self._to_healer(stop):
            self.waiting.tick(now, idle=True)

    # ------------------------------------------------------------------
    # In a dungeon
    # ------------------------------------------------------------------

    @property
    def on_raid(self) -> bool:
        """On the way to a raid boss, before it or in the fight: no other monster is begun with."""
        return self.raid is not None and self.raid.on

    def _holds_boss(self) -> bool:
        return self.on_raid and self.raid.holds

    def _withdraws(self, now: float, stop: Callable[[], bool]) -> bool:
        """Who leads in a dungeon, and the way out of a fight that goes badly: ``True`` while it lasts."""
        rooms = self.rooms
        self.in_rooms = rooms is not None and rooms.tick(now)
        if rooms is not None:
            rooms.own_rest(self.in_rooms)
        if not self.in_rooms:
            if (self.way, self.leader) != (self.asked, self.asked_leader):
                self.way, self.leader, self.pull = self.asked, self.asked_leader, 0
            return False
        self._take_part(now)
        self.tactics.tick(self, now)
        order = rooms.retreat(now, self.way == "lead" or self.bereft and rooms.next_in(rooms.mates()))
        self._say_rooms(now)
        if order is None:
            return False
        self.pull, self.note = 0, f"withdraws ({order.why})"
        self.restrict(set(), now)
        rooms.act(order, self.nav, stop, now)
        return True

    def _take_part(self, now: float) -> None:
        """Lead or follow: as asked, without a word by who we are."""
        self.bereft = False
        if self.waiting.told_to_stop() or self.asked == "hold" and not self.auto:
            self.way, self.pull = "hold", 0
            return
        me, rooms = self.session.char.object_id, self.rooms
        lead = me if self.asked == "lead" else self.member_id(self.asked_leader)
        if rooms.kept and self.asked != "lead":
            lead = None  # told which room to keep: there the tank leads, not the one who brought us
        if lead is None:
            lead = rooms.who_leads(rooms.mates(), now)
        if lead != me and rooms.down(lead, now):
            self.bereft, self.pull = True, 0
            self.way, self.leader = "follow", self.members().get(lead, {}).get("name") or self.asked_leader
            return
        if self.role != "healer" and rooms.leads(now, lead):
            if self.way != "lead":
                log.info("Leads the party through the rooms")
            self.way = "lead"
        elif lead != me:
            if self.way == "lead":
                self.pull = 0
            self.way, self.leader = "follow", self.members().get(lead, {}).get("name") or self.asked_leader
        else:
            self.way = "hold"  # a healer alone

    def _by_the_fallen(self, now: float, stop: Callable[[], bool]) -> None:
        """
        Who leads us lies dead and cannot be raised now, or went to a town: out of the way of the monsters near it, and
        wait. The one who is asked to raise it goes from there (:meth:`_raise_fallen`).
        """
        rooms = self.rooms
        self.note = f"waits for {self.leader} (fallen)"
        rooms.act(Order("rest", "fallen", spot=rooms.safe_spot(now)), self.nav, stop, now)

    def _rests_as_asked(self, now: float) -> bool:
        """"Реген та баф" of a member: down until all are whole again or somebody says to go on."""
        if not self._asked_to_rest(now):
            return False
        self.rooms.sit(True, now)
        self.note = ASKED_REST
        return True

    def _asked_to_rest(self, now: float) -> bool:
        """Whether a rest a member asked for still lasts; over, it is forgotten."""
        rooms = self.rooms
        if rooms is None or not getattr(rooms, "asked_rest", 0.0):
            return False
        if self.waiting.told_to_go_after(rooms.asked_rest) or not rooms.rests_as_asked(now):
            rooms.asked_rest = 0.0
            return False
        return True

    def party_here(self) -> bool:
        """Whether anybody of the party is where the character is, not in a town while it is out or the other way round."""
        return any((p := self.where(o)) is not None and self.session.distance(p[0], p[1]) <= LEADER_AWAY for o in self.members())

    def _say_rooms(self, now: float) -> None:
        said, self.rooms.said = self.rooms.said, []
        for text in said:
            if self.say is not None and self.members():
                self.say(text)

    def _by_rooms(self, now: float, stop: Callable[[], bool]) -> None:
        """Out of a fight the one who leads does as the keeper of the rooms says."""
        s, rooms = self.session, self.rooms
        if now < self.waiting.trade_until:
            self.note = "hands over shots"
            return
        self._skip = {m: t for m, t in self._skip.items() if t > now}
        room, further = rooms.room.id if rooms.room is not None else 0, self.waiting.further(now)
        if further and self._further_from and room and room != self._further_from:
            self.waiting.went()
            further = False
        self._further_from = (self._further_from or room) if further else 0
        rooms.told_on = self.waiting.lifts(now)
        order = rooms.decide(now, further=further, skip=self._skip)
        self._say_rooms(now)
        if order.kind == "hit" and order.mob and not self.preparation.ready(now):
            rooms.sit(False, now)
            self.note = "prepares"
            return
        if order.kind == "hit":
            if order.mob and self.tactics.lead(self, now, stop):
                self.note = self.tactics.note
                return
            if order.mob:
                rooms.sit(False, now)
                mob = self.tactics.first or order.mob
                self.pull, self._pull_at, self._pulled_back = mob, now, False
                name = (self._entry(mob) or {}).get("name")
                log.info("Pulls %s in room %d", name, order.room)
                self.note = f"pulls {name}"
                self._engage(mob)
            return
        self.note = f"{order.kind}: {order.why}"
        if order.why == "sits":
            self.note = f"waits for {self._sitter()}"
        # the HP of another one: the party reads whose
        hurt = rooms.hurt if order.kind == "rest" and order.why == "hp" and rooms.hurt != "мене" else ""
        if order.kind in ("rest", "leave") and self.say is not None and self.members() and order.why not in ("sits", "fallen") \
                and now - self._said_room.get(order.kind + hurt, -1e9) > SAY_ROOM_S:
            self._said_room[order.kind + hurt] = now
            # often the next monster is there before the line is typed: then nobody rests
            self.say(HURT.format(hurt) if hurt else WORDS[order.kind],
                     holds=lambda kind=order.kind: rooms.order.kind == kind and not rooms.engaged(time.time()))
        if order.kind == "leave" and self.auto and len(rooms.near(rooms.mates())) < 2 and now - self._escaped_at > ESCAPE_S \
                and s.distance(order.spot.x, order.spot.y) < 500 and not self.fighter.attackers(now):
            if s.world.sitting:
                rooms.sit(False, now)
                return
            self._escaped_at = now
            if self._use(SCROLL_OF_ESCAPE):  # nothing to do here for it alone: out, as a player leaves
                log.info("No room here is for it alone: reads a scroll of escape")
                return
        rooms.act(order, self.nav, stop, now)

    def hit_now(self) -> bool:
        """Whether a monster struck one of us a moment ago."""
        return any(time.time() - at <= 3.0 for _, at in self.on_party.values())

    def _in_fight(self, now: float) -> bool:
        """Whether a monster hits one of us or is hit."""
        return bool(self.fight.seen.engaged(now))

    def _drink(self, now: float) -> None:
        """The buff potions of the bag, before a fight and in it: a pull is chosen, or is about to come."""
        executor = self.session.executor
        if not self.fighter.cfg.buff_potions or self.session.world.sitting or executor.buff_potion(now) is None:
            return
        if self.pull or self._in_fight(now) or self.preparation.soon(now):
            log.info("Drinks %s", executor.drink_buff_potions(now))

    def _calm(self, now: float) -> bool:
        """
        Standing, with nobody of the party in a fight and no pull under way: a moment for a long cast. Alone only when it
        leads and there is something to pull: who waits for the others saves the crystals.
        """
        world = self.session.world
        return bool(self.members() or self.way == "lead" and self.room_monsters(now)) and not (
            world.sitting or self.pull or self.on_party or self.party_hits or world.target_alive()
            or self.fighter.attackers(now) or now < self.waiting.trade_until or now < self._reading_until)

    def _sitter(self) -> str:
        """Who of the party sits and is waited for."""
        return next((m.get("name") or "a member" for o, m in self.members().items() if o in self.session.players_sitting), "a member")

    def leader_id_sits(self) -> bool:
        return self.member_id(self.leader) in self.session.players_sitting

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

    def _knows(self, skill: int) -> bool:
        return any(sk.get("id", sk.get("skill_id")) == skill for sk in self.session.char.skills)

    def _use(self, item_id: int) -> bool:
        items = self.session.items_of(item_id)
        if items:
            self.session.send(packets.build_use_item(items[0]["object_id"]))
        return bool(items)

    def _keep_hitting(self, now: float, wanted: set[int]) -> None:
        """
        A target of the fight within reach and no hit on it for a while: strike. Choosing a target stops the blows
        and the model at times looks from one monster to another for seconds. Not a caster with a spell ready: between two
        casts it was sent to strike every time, and the server strikes on by itself from then on (2026-12-29: mages of
        level 15-21 struck about twice a monster in a party, 0.2-0.5 times alone).
        """
        s, world = self.session, self.session.world
        target = world.char.radar.entries.get(world.target_id) if world.target_id in wanted else None
        if target is None or not world.target_alive() or world.sitting or now < world.cast_until \
                or now - max(getattr(world, "last_hit_at", 0.0), self._struck_at) < STRIKE_AGAIN_S \
                or s.distance(target["x"], target["y"]) > STRIKE_REACH or spell_ready(s, now):
            return
        self._struck_at = now
        s.send(packets.build_attack_request(world.target_id, *s.position))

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
        healers = [o for o, m in members.items() if heals(m) and o not in dead and (at := self.where(o)) is not None
                   and s.distance(at[0], at[1]) <= LEADER_AWAY]
        for oid in sorted(dead, key=lambda o: not heals(dead[o])):  # the healer first
            spot = self.where(oid)
            if spot is None or now - self._raised_at.get(oid, 0.0) < RAISE_EVERY_S:
                continue
            far = s.distance(spot[0], spot[1])
            if far > LEADER_AWAY:
                continue
            lain = now - self._fallen_at[oid]
            if healers and lain < HEALER_RAISES_S:
                continue  # the healer does it
            if self.in_rooms and self.rooms.wakes(spot[:2]) or self.raid is not None and not self.raid.may_raise(spot):
                continue  # beside it stand the monsters that killed it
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
        if self.in_rooms:
            return  # the keeper of the rooms says when to sit
        s, t = self.session, self.tuning
        cfg = s.executor.cfg
        if self.on_raid:
            cfg.rest_mp, cfg.rest_hp, cfg.rest_until = self.raid.rests(fighting)
            return
        busy = fighting or bool(self.room_monsters(now))
        char = s.char
        if busy:
            cfg.rest_mp, cfg.rest_hp = 0.0, t["emergency_rest_hp"]
            cfg.rest_until = t["emergency_rest_hp"] + 0.2 if s.world.sitting and char.max_hp \
                and char.cur_hp / char.max_hp < t["emergency_rest_hp"] + 0.2 and not self.fighter.attackers(now) else 0.0
        else:
            cfg.rest_mp = cfg.rest_hp = t["sit_below"]
            cfg.rest_until = t["rest_until"]
        if self._role_only:  # it does not wait for its MP: up as soon as the HP is back
            cfg.rest_mp = 0.0
            if char.max_hp and char.cur_hp / char.max_hp >= t["rest_until"]:
                cfg.rest_until = 0.0
        resting = s.world.sitting and not busy
        if resting and not self._resting_said and self.say is not None and self.way == "lead":
            if self.party_here():  # not from the town it was raised in
                self.say("кімната чиста, сідаю відновитись")
            self._resting_said = True
        elif s.world.sitting and busy and not fighting and not self._resting_said and self.say is not None \
                and self.way == "lead":
            if self.party_here():
                self.say("треба відпочити, хп мало")  # the emergency sit: the room is not clear
            self._resting_said = True
        elif busy and not s.world.sitting:
            self._resting_said = False

    @property
    def _role_only(self) -> bool:
        """Whether the character is the tank of a party that only holds the monsters (tuning ``tank_role_only``)."""
        return self.role == "tank" and bool(self.tuning["tank_role_only"]) and bool(self.members()) \
            and role_of(getattr(self.session.char, "class_id", 0)) == "tank"

    def _mp_budget(self) -> None:
        """Mask the model's skills by the MP left: a tank in a long fight needs its MP for Aggression."""
        s = self.session
        encoder, char = s.encoder, s.char
        share = char.cur_mp / char.max_mp if char.max_mp else 1.0
        if not hasattr(self, "_base_excluded"):
            self._base_excluded = encoder.excluded_skills
        limit = self.tuning["mp_free"] + (MP_HYSTERESIS if self._budget and self._budget != "free" else 0.0)
        if share > limit or getattr(char, "class_id", 0) in NUKERS:  # its MP is its weapon: nothing to save it for
            tier = "free"
        else:
            hp = [char.cur_hp / char.max_hp if char.max_hp else 1.0]
            hp += [m["cur_hp"] / m["max_hp"] for m in self.members().values() if m.get("max_hp")]
            tier = "emergency" if min(hp) < self.tuning["emergency_hp"] else "saving"
        shoots = self.on_raid and self.raid.fights and not self.fighter.approach.melee and not self.fighter.approach.spells
        if shoots:
            # a shot costs MP too: 2026-12-31 the archers' stances and skills ate it in ninety seconds of a long fight
            tier = "archer" if share > ARCHER_FREE + (0.0 if self._budget == "archer" else MP_HYSTERESIS) else "archer saving"
        if self._role_only:
            # hate is the guard's to cast at any time; a stance that roots its caster only when it is about to die
            tier = "tank" if share > self.tuning["tank_mp_reserve"] + (0.0 if self._budget == "tank" else MP_HYSTERESIS) \
                else "tank saving"
            if char.max_hp and char.cur_hp / char.max_hp < self.tuning["emergency_hp"]:
                tier = "tank emergency"
        # the defence that is on already is not cast again (the model cast Majesty of 300 s every half a minute)
        on: frozenset = frozenset()
        known_on: frozenset = frozenset()
        if self._role_only:
            on = frozenset(b.get("skill_id") for b in getattr(char, "buffs", None) or [])
            known_on = on & set(getattr(encoder, "_known_skills", ()))
        if known_on != self._defence_on:
            self._defence_on, self._budget = known_on, ""
        if tier == self._budget:
            return
        known = set(getattr(encoder, "_known_skills", ()))
        allowed = known if tier in ("free", "archer") else EMERGENCY_SKILLS if tier == "emergency" else set()
        if tier in ("tank", "tank emergency"):
            # the hate is the guard's alone: the model cast Aura of Hate with the monsters 500 away
            allowed = {k for k in known if tanks(k) and not taunts(k) and k not in on
                       and (tier == "tank emergency" or not roots_caster(k))}
        # the dances and songs are kept by self.preparation: the model would cast them whenever it has the MP
        masked = frozenset(known - set(allowed)) | ((buffsets.DANCES | buffsets.SONGS) & known)
        masked |= {k for k in known if cubic_skills.summons(k) or k in _servitors.OWN}  # kept out by self.preparation
        if shoots:
            masked |= {k for k in known if drains_mana(k)}
        if self.role == "dps":
            # the monsters stay on the tank, and nobody rooted for half a minute follows them
            masked |= {k for k in known if taunts(k) or roots_caster(k)}
        encoder.excluded_skills = frozenset(self._base_excluded) | masked
        self._budget = tier
        s.journal.write({"kind": "mp_budget", "status": "note", "tier": tier, "mp": round(share, 2),
                         "masked": sorted(masked)})

    def _forget(self, now: float) -> None:
        self.fight.forget(now)
        if self.pull and (self.pull not in self.session.char.radar.entries
                          and self.pull not in self.session.world._ignored_entries):
            self.pull = 0

    def _home(self) -> Point:
        if self.way == "follow":
            spot = self.where(self.member_id(self.leader))
            if spot is not None:
                return Point(*map(int, spot))
        return self.anchor if self.way == "hold" else Point(*self.session.position)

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
        if self.in_rooms:
            leader_sits = self._tired() or leader_sits
            keep, stop_at = min(keep, FOLLOWS_BY), min(stop_at, FOLLOWS_BY * 0.6)
            if leader in s.players_sitting:
                keep, stop_at = SITS_BY, SITS_BY * 0.7
        if far > keep:
            if s.world.sitting:
                s.send(packets.build_request_action_use(0))
                s.wait_until(lambda: not s.world.sitting, 2.0)
            self.note = f"follows {self.leader} ({far:.0f})"
            self._sat_for_leader = False

            def turned() -> bool:
                """The leader is beside us again: on to where it was going would lead into the next room alone."""
                at = self.where(leader)
                return at is not None and s.distance(at[0], at[1]) < stop_at

            self.nav.move_to(Point(int(spot[0]), int(spot[1]), int(spot[2])), arrive=stop_at, timeout=6.0,
                             interrupt=lambda: stop() or turned() or bool(self.wanted(time.time())))
            return
        if leader_sits and not s.world.sitting:
            s.send(packets.build_request_action_use(0))
            self._sat_for_leader = True
            s.wait_until(lambda: s.world.sitting, 2.0)
        elif not leader_sits and s.world.sitting and (self._sat_for_leader or self.in_rooms):
            s.send(packets.build_request_action_use(0))
            self._sat_for_leader = False
            s.wait_until(lambda: not s.world.sitting, 2.0)
        self.note = f"by {self.leader}" + (" (sits)" if s.world.sitting else "")

    def _tired(self) -> bool:
        """In a dungeon, out of a fight: the character needs a rest of its own (then the leader waits for it)."""
        c = self.session.char
        hp = c.cur_hp / c.max_hp if c.max_hp else 1.0
        mp = c.cur_mp / c.max_mp if c.max_mp and c.class_id in SPELL_CLASSES else 1.0
        return min(hp, mp) < RESTED_HP if self.session.world.sitting else hp < MATE_HP or mp < MIND_MP

    def _hold(self, stop: Callable[[], bool]) -> None:
        s = self.session
        if s.distance(self.anchor.x, self.anchor.y) > HOLD_FAR:
            self.anchor = Point(*map(int, s.position))  # taken far away (a teleport, a scroll): this is the spot now
        if s.distance(self.anchor.x, self.anchor.y) > HOLD_RADIUS:
            self.note = "back to its spot"
            before = s.distance(self.anchor.x, self.anchor.y)
            there = self.nav.move_to(self.anchor, arrive=HOLD_RADIUS / 2, timeout=20.0,
                                     interrupt=lambda: stop() or bool(self.wanted(time.time())))
            if there or self.nav.interrupted or s.world.dead or before - s.distance(self.anchor.x, self.anchor.y) > 100:
                self._no_nearer = 0
            else:
                self._no_nearer += 1
                if self._no_nearer >= HOLD_TRIES:  # behind a wall: it stays where it got to
                    self._no_nearer, self.anchor = 0, Point(*map(int, s.position))
        else:
            self.note = "holds its spot"

    def _party_spot(self) -> Point:
        """The middle of the members near (the character's own spot without one): the pulls are measured from it."""
        s = self.session
        spots = [p for o in self.members() if (p := self.where(o)) is not None and s.distance(p[0], p[1]) <= LEADER_AWAY]
        if not spots:
            return Point(*map(int, s.position))
        return Point(int(sum(p[0] for p in spots) / len(spots)), int(sum(p[1] for p in spots) / len(spots)), int(s.position[2]))

    def _way(self, mob: int, now: float) -> float | None:
        """How far the monster is on foot; ``None``: no way, or one longer than ``detour_max`` times the straight line."""
        length, entry = self.fighter.approach.way_length(mob, now, math.inf), self._entry(mob)
        if length is None or entry is None:
            return None
        straight = self.session.distance(entry["x"], entry["y"])
        return length if length <= straight * self.tuning["detour_max"] + 300 else None

    def _entry(self, mob: int) -> dict | None:
        world = self.session.world
        return world.char.radar.entries.get(mob) or world._ignored_entries.get(mob)

    def _give_up(self, mob: int, now: float, why: str) -> None:
        log.info("Gives up the pull %d: %s", mob, why)
        self._skip[mob] = now + self.tuning["unreachable_s"]
        self.session.journal.write({"kind": "pull_given_up", "status": "note", "target": mob, "why": why})
        if self.pull == mob:
            self.pull = 0

    def theirs(self, mob: int, now: float) -> bool:
        """
        Whether another party hit the monster first: it is left to them. Not in a dungeon, there the keeper says whose
        the room is; nor one that hits us, or that the mind named.
        """
        return not self.in_rooms and mob not in self.on_party and (mob != self._focus[0] or self._focus[1] <= now) \
            and (self._entry(mob) or {}).get("attacking_me_until", 0.0) <= now and self.strangers.began(mob, now)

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
        if self.theirs(self.pull, now):
            mob = self.pull
            self._give_up(mob, now, "another party began with it")
            s.world.ignore_target(mob, HIDE_S, now)
            return
        if not on_me and self.pull not in self.on_party and self._off_field(self._entry(self.pull), FIELD_EDGE):
            self._give_up(self.pull, now, "it left the field")
            return
        if not on_me and now - self._pull_at > self.tuning["pull_timeout_s"]:
            self._give_up(self.pull, now, "not reached in time")
            return
        if not on_me and s.world.target_id != self.pull and self.fight.choice.last.object_id in (0, self.pull) and now - self._engaged_at > 5.0:
            self._engage(self.pull)  # the model let it go before it came

    def _off_field(self, spot: dict | None, spare: float = 0.0) -> bool:
        """Whether a monster is outside the ground of the directive by more than ``spare`` (without one: never)."""
        return self.field is not None and spot is not None \
            and self.field.distance(spot["x"], spot["y"]) > self.radius + spare

    def _back_to_field(self) -> None:
        """Nothing to fight and off the field (a chase, a walk with the others): a leg of the way back."""
        x, y, _ = self.session.position
        if self._off_field({"x": x, "y": y}):
            self.note = "goes back to the field"
            self.nav.move_to(self.field, arrive=self.radius / 2, timeout=8.0,
                             interrupt=lambda: bool(self.threats(time.time())))

    def _no_match(self, entry: dict) -> bool:
        """
        Whether a monster is far above everybody in the party: not begun with, whoever it hits fights it all the same
        (2026-12-26: a quest monster of level 60 among those of level 30 killed four of two parties).
        """
        best = max([getattr(self.session.char, "level", 0) or 0, *(m.get("level") or 0 for m in self.members().values())])
        return bool(best) and (entry.get("level") or 0) > best + TOO_STRONG

    def _choose_pull(self, now: float) -> None:
        """
        The next monster: the nearest on foot, on the same floor, first those within ``pull_radius`` of the party (the
        ground is cleared outwards from where it stands). Not while resting with the ground clear: then the party rests
        until it is up or monsters come back. In a dungeon the keeper of the rooms chooses (:meth:`_by_rooms`).
        """
        s = self.session
        if self.pull or s.world.target_alive() or self.fighter.attackers(now) or self.on_party:
            self.refused = []
            return
        verdicts = Verdicts.of(s)
        if self.waiting.why(now) is not None:
            self.refused = []
            return
        home = self._party_spot()
        z = s.position[2]
        self._field_to_the_word(now, home)
        # the nearest first; with none within pull_radius the rest of the room (room_radius) too, as a tank goes to the
        # far end for the next one instead of sitting down - but never past the radius of the directive
        reach = self.reach
        candidates, beyond, refused, raid = [], [], [], raid_spots(s)
        self._too_far = {m: t for m, t in self._too_far.items() if t > now}
        self.strangers.forget(now)
        others = self.strangers.hunting(now)
        us = [s.position[:2], *(p[:2] for o in self.members() if (p := self.where(o)) is not None)]

        def refuse(why: str, **numbers) -> None:
            refused.append((far, why))
            verdicts.refuse(oid, why, "pull", now, **numbers)

        for oid, e in list(s.char.radar.entries.items()) + list(s.world._ignored_entries.items()):
            npc = s.npcs.get(oid)
            if npc is None or npc.dead or not npc.attackable or self.raid is not None and self.raid.shuns(e):
                continue
            taken = e.get("by_other_until", 0.0) > now or self.theirs(oid, now)
            if taken or by_raid(s, e, raid):
                verdicts.refuse(oid, "others" if taken else "raid", "pull", now)
                continue
            off, far = self._off_field(e), math.hypot(e["x"] - home.x, e["y"] - home.y)
            if self._no_match(e):
                refuse("strong", level=e.get("level") or 0)
                continue
            if off and self._off_field(e, FIELD_STEP):
                refuse("field", n=round(self.field.distance(e["x"], e["y"])), most=round(self.radius))
                continue
            if self._skip.get(oid, 0.0) > now:
                refuse("no_way", again_s=round(self._skip[oid] - now))  # given up a moment ago
                continue
            if not s.noticed(oid, now):
                verdicts.refuse(oid, "unnoticed", "pull", now)
                continue  # just come into sight
            if abs(e.get("z", z) - z) > (most := max(FLOOR, SLOPE * s.distance(e["x"], e["y"]))):
                refuse("floor", dz=round(e.get("z", z) - z), most=round(most))  # another floor: above ground, or a level down
                continue
            if far > reach:
                refuse("far", n=round(far), most=round(reach))
                continue
            if now < self._too_far.get(oid, 0.0) or s.distance(e["x"], e["y"]) > LONGEST:
                refused.append((far, "far"))
                verdicts.refuse(oid, "long_way", "pull", now, most=round(LONGEST))
                continue
            way = self._way(oid, now)
            if way is None:
                refuse("no_way")
                self._give_up(oid, now, "no way to it")
                continue
            if way > LONGEST:  # there is a way: looked at again soon, for the party comes nearer
                refused.append((far, "far"))
                verdicts.refuse(oid, "long_way", "pull", now, most=round(LONGEST))
                self._too_far[oid] = now + TOO_FAR_S
                continue
            # on the other parties' side only when nothing is left on ours: else we would run after the same ones
            (beyond if off else candidates).append(
                (bool(others) and Strangers.nearer(e["x"], e["y"], others, us), far > self.radius, way, oid, e))
        good = []
        for found in (candidates, beyond):
            kept = self._out_of_camps(found, home)
            refused += [(math.hypot(c[4]["x"] - home.x, c[4]["y"] - home.y), "camp") for c in found if c not in kept]
            good.append(kept)
        candidates, beyond = good
        if not candidates and beyond:
            candidates = self._field_to(beyond)
            for _, _, _, oid, e in beyond:  # those the field reaches now are candidates below
                verdicts.refuse(oid, "field", "pull", now, n=round(self.field.distance(e["x"], e["y"])), most=round(self.radius))
            refused += [(math.hypot(c[4]["x"] - home.x, c[4]["y"] - home.y), "field") for c in beyond if c not in candidates]
        self._refuse(refused, now)
        ranked = [(oid, way) for _, _, way, oid, _ in sorted(candidates, key=lambda c: c[:4])]
        verdicts.choose("pull", 0, "preparing" if candidates else "nobody", now, ranked, "way")
        if candidates and not self.preparation.ready(now):
            self.refused = [(0.0, "preparing")]
            return
        if candidates and self._straggler(now):
            self.refused = [(0.0, "straggler")]
            return
        for _, _, way, oid, e in sorted(candidates, key=lambda c: c[:4]):
            if not self.fighter.approach.comes_back(Point(int(e["x"]), int(e["y"]), int(e.get("z", z)))):
                self._give_up(oid, now, "no way back from it")
                verdicts.refuse(oid, "no_way_back", "pull", now)
                continue
            if s.world.sitting:
                s.send(packets.build_request_action_use(0))  # monsters came back: up
            self.pull, self._pull_at, self._pulled_back = oid, now, False
            self.anchor = home
            self.refused = []
            log.info("Pulls %s (%.0f on foot)", e.get("name"), way)
            verdicts.choose("pull", oid, "nearest", now, ranked, "way")
            self.note = f"pulls {e.get('name')}"
            self._engage(self.pull)
            return
        self._back_to_field()

    # -- the ground of the directive goes along with the party ----------------------------------------------------------

    def _move_field(self, x: float, y: float) -> None:
        """The field over so far that (x, y) lies on it, within :data:`FIELD_DRIFT` of where the directive put it."""
        gap = self.field.distance(x, y) - self.radius
        if gap <= 0.0:
            return
        share = (gap + 1.0) / (gap + self.radius)
        spot = Point(int(self.field.x + (x - self.field.x) * share), int(self.field.y + (y - self.field.y) * share), self.field.z)
        first, most = self._field_from, self.radius * FIELD_DRIFT
        off = first.distance(spot.x, spot.y)
        if off > most:
            spot = Point(int(first.x + (spot.x - first.x) * most / off), int(first.y + (spot.y - first.y) * most / off), spot.z)
        if spot.distance(self.field.x, self.field.y) > 1.0:
            log.info("The field goes along: its middle is %.0f from where it was named", first.distance(spot.x, spot.y))
            self.session.journal.write({"kind": "field_moved", "status": "note", "to": [spot.x, spot.y]})
            self.field = spot

    def _field_to(self, beyond: list[tuple]) -> list[tuple]:
        """Nothing is left on the field: it goes to the nearest of the monsters a little past its edge. Those it reaches."""
        nearest = min(beyond, key=lambda c: c[:4])[4]
        self._move_field(nearest["x"], nearest["y"])
        return [c for c in beyond if not self._off_field(c[4], 5.0)]

    def _field_to_the_fight(self) -> None:
        """One of the party fights a little past the edge: a player goes on to the next monsters there, so does the field."""
        if self.field is None:
            return
        for mob in self.on_party:
            entry = self._entry(mob)
            if self._off_field(entry) and not self._off_field(entry, FIELD_STEP):
                self._move_field(entry["x"], entry["y"])
                return

    def _field_to_the_word(self, now: float, home: Point) -> None:
        """«веди» to one who has nothing left where it leads: the field comes to where the party is."""
        if self.field is not None and self.waiting.told_to_go_after(self._field_word):
            self._field_word = now
            self._move_field(home.x, home.y)

    def _refuse(self, refused: list[tuple[float, str]], now: float) -> None:
        """Keeps why the monsters in sight are left alone, and writes it down."""
        self.refused = sorted(refused)
        why = frozenset(w for _, w in refused)
        if why and why != self._refused_as and now - self._refused_at >= REFUSED_S:
            self._refused_at, self._refused_as = now, why
            count = {w: sum(x == w for _, x in refused) for w in sorted(why)}
            self.session.journal.write({"kind": "nothing_pulled", "status": "note", "why": count,
                                        "nearest": [round(self.refused[0][0]), self.refused[0][1]]})

    def _out_of_camps(self, candidates: list[tuple], home: Point) -> list[tuple]:
        """
        Without the monsters that stand among more aggressive ones than the party can take (:mod:`..density`): the
        nearest one after the other led a party of three from the edge of the Ol Mahum camp into its middle. Nor those
        that bring too big a pack. Where the party stands among as many already it goes on, only never to more. On the ground
        an order names (2026-12-28: a player's Bishop beside a tank that saw "no monsters" among eight) the number of
        aggressive ones was the choice of who gave it; packs and tough ones are left alone there too.
        """
        density = getattr(self.fighter, "density", None)
        if density is None or not candidates or self.raid is not None:  # a room of the Rift was weighed as a whole
            return candidates
        spots = [(home.x, home.y, home.z), *((c[4]["x"], c[4]["y"], c[4].get("z", home.z)) for c in candidates)]
        around, packs = density.fierce(spots), density.packs(spots)
        most = max(density.most, around[0])
        pack = max(PACK, packs[0])
        tough = density.tough(spots)
        hardest = max(most_tough(density.members), tough[0])
        if (verdicts := Verdicts.of(self.session)).on:
            now = time.time()
            for c, fierce, brings, hp in zip(candidates, around[1:], packs[1:], tough[1:]):
                if fierce > most:
                    verdicts.refuse(c[3], "fierce", "pull", now, n=fierce, most=most)
                elif brings > pack:
                    verdicts.refuse(c[3], "pack", "pull", now, n=brings, most=pack)
                elif hp > hardest:
                    verdicts.refuse(c[3], "tough", "pull", now, n=round(hp, 1), most=round(hardest, 1))
        return [c for c, fierce, brings, hp in zip(candidates, around[1:], packs[1:], tough[1:])
                if (fierce <= most or self.field is not None) and brings <= pack and hp <= hardest]

    def recovering(self) -> bool:
        """Sitting (or about to) because HP or MP is not back yet."""
        s, t = self.session, self.tuning
        char = s.char
        hp = char.cur_hp / char.max_hp if char.max_hp else 1.0
        mp = char.cur_mp / char.max_mp if char.max_mp and not self._role_only else 1.0
        if s.world.sitting:
            return min(hp, mp) < t["rest_until"]
        return min(hp, mp) < t["sit_below"]

    def _pull_back(self, now: float, stop: Callable[[], bool]) -> bool:
        """The pulled monster is on the character: back to the party once, so the fight is where the others are."""
        if self._pulled_back or not self.members():
            return False
        s = self.session
        entry = s.world.char.radar.entries.get(self.pull, {})
        if entry.get("attacking_me_until", 0.0) <= now:
            return False
        self._pulled_back = True
        home = self._party_spot()
        if s.distance(home.x, home.y) <= self.tuning["pull_back"]:
            return False
        self.note = "pulls it to the party"
        self.nav.move_to(home, arrive=self.tuning["tank_stop"], timeout=8.0,
                         interrupt=lambda: stop() or bool(self.threats(time.time())))
        return True

    def _engage(self, mob: int, strike: bool | None = None) -> None:
        """
        Take the monster as the target and attack it: the model alone does not walk to a passive one far off. Without
        a clear line only the target: the fight walks round first (``Approach``); one who fights with spells does not
        ``strike``, it would run up to the monster. Not said: a caster with a spell ready does not.
        """
        s = self.session
        world = s.world
        if strike is None:
            strike = not spell_ready(s, time.time())
        self._unhide(mob)
        x, y, z = s.position
        s.send(packets.build_action(mob, x, y, z))
        world.target_id = mob
        if strike and self.fighter.approach.clear(mob):
            s.send(packets.build_attack_request(mob, x, y, z))
        self._engaged_at = time.time()
        self.fight.note_taken(mob, self._engaged_at)

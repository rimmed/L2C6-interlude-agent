"""
Fighting with the trained combat model: the same decision loop as the RL actor (``l2_actor.actor``), without the
training records. The model picks the target among the monsters in sight, the skill or the attack, loot and
potions; the executor sits down to regenerate between fights. On death the agent asks for the town respawn. Where to
fight and against whom is :class:`hunting.Hunter`'s.
"""

from __future__ import annotations

import logging
import math
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Callable

import numpy as np

from l2_actor.executor import find_healing_potion
from l2_client import packets
from l2_client.packets import GameServerPacket as G
from l2_client.policy import MAX_TARGET_DZ
from l2_client.tools.data import npc_data, skill_data

from .approach import Approach, Step
from .deadly import DeadlyPlaces
from .density import HIGH, Density
from .journal import FAILED, INTERRUPTED, OK, recorded
from .knowledge import Point
from .navigation import Navigator
from .raid.permit import forbidden
from .roles import RESURRECTION, heals, hunts_alone, mp_cost
from .rooms.keeper import RoomKeeper
from .selection import aim
from .session import FIT_HP, Session
from .sight.verdict import Verdicts
from .spells import Resists, count_as_caster, reach
from .support import SupportAlone
from .talk.phrases import says_no_raise

log = logging.getLogger(__name__)

#: a servitor that hit its target strikes again within this long after its last blow is forgotten; one sent at a monster
#: gets there within this long
PET_BETWEEN_S, PET_COMES_S = 2.0, 6.0
#: skills that do nothing but give HP, or MP, back; cures
HP_EFFECTS = frozenset({"Heal", "HealOverTime", "HealPercent"})
MP_EFFECTS = frozenset({"ManaHeal", "ManaHealByLevel", "ManaHealOverTime", "ManaHealPercent"})
CURES = frozenset({"DispelBySlot"})
#: a toggle just switched on shows up among the effects within this long
TOGGLE_ANSWER_S = 3.0
#: which abnormal types each cure a character learns takes away (``tests/test_cures.py`` checks them against the datapack)
_ROOTS = frozenset({"ROOT_PHYSICALLY", "ROOT_MAGICALLY"})
CURED = {21: frozenset({"POISON"}), 34: frozenset({"BLEEDING"}), 44: frozenset({"BLEEDING"}), 61: frozenset({"BLEEDING"}),
         453: frozenset({"ROOT_PHYSICALLY"}), 461: _ROOTS | {"SPEED_DOWN"}, 1012: frozenset({"POISON"}),
         1018: frozenset({"POISON", "BLEEDING", "PARALYZE", "TURN_STONE"}), 1020: frozenset({"POISON", "BLEEDING"}),
         1300: frozenset({"POISON", "BLEEDING"}), 1301: _ROOTS | {"PARALYZE", "ATTACK_TIME_UP", "SPEED_DOWN"}}


#: from level HIGH on the dead wait so many times as long for the raise
HIGH_WAITS = 2.0
#: a living healer of the party this far off has only run from the monsters; one farther away is in a town
RUN_OFF = 9000.0


@dataclass
class CombatConfig:
    """How the combat loop runs the model."""

    decision_interval: float = 0.5
    #: argmax of the policy; sampling plays more varied but worse
    greedy: bool = True
    #: seconds dead before the agent asks for the town respawn
    respawn_after: float = 3.0
    #: ... or this long when a living party member can raise (a cleric of the party comes to resurrect)
    wait_for_raise: float = 150.0
    #: ... or this long when a living party member is near: it may have a scroll of resurrection
    wait_for_scroll: float = 120.0
    #: ... or this long when nobody is near, but a living healer of the party only ran off: it comes back when it is safe
    wait_for_return: float = 90.0
    buff_potions: bool = True
    #: no healing potion above this share of HP: the model drank three of four in full health
    potion_hp: float = 0.7
    #: no heal above this share of HP (of MP for a recharge) of whom it would heal: a summoner spent all its MP on a
    #: servitor in full health, 26 heals of 28 (2026-12-26)
    heal_hp: float = 0.75
    #: items on the ground within this distance are picked up between fights (the model loots only now and then)
    pickup_range: float = 900.0
    #: a monster another player fights is left to it for this long (not the character's target, not one attacking
    #: it): with many agents in a hunting ground 4-8 of them went for the same monster
    others_mob_s: float = 15.0



#: the actions that make the monster the model points at the target
AIMED = ("selected_target", "attacked", "used_skill", "pet_attack")
#: seconds without a hit on the target after which the character just strikes it
HANDS_ON_S = 5.0

#: in a fight the model may step aside this often at most
MOVE_EVERY_S = 4.0
#: the actions every model knows: one of them is always left to it
ACTIONS = ("moved", "selected_target", "attacked", "used_skill", "picked_up", "used_item")
#: a mystic casts first at an aggressive monster this close
STRIKE_RANGE = 800.0
#: a monster more than this many levels above the character is no match: on the way it runs past, it does not fight
TOO_STRONG = 6
#: ... nor one this far over what its spells are for (:func:`.spells.reach`): half of the casts fail there
SPELL_SPARE = 5
#: a support that does not hunt alone any more stands up on the way to what is at least so many levels below it. In the night of
#: 2027-01-01 one in fifteen of those fights was its death, of those against its own level nearly every second, mates near or not
SUPPORT_BEATS = 5
#: who runs from a monster drinks a potion no oftener than this
SIP_S = 10.0
#: ... and so many legs of RAID_FLEE at most, when it was not on its way
SHAKE_LEGS = 4
#: Dryad Root holds a monster for 30 s for a cast of 2.5 s: on no more than so many of them, from so near, with this share of
#: the HP left for the blows meanwhile; the server begins it within so long, and it takes so long at most
ROOT, ROOT_FOES, ROOT_RANGE, ROOT_HP, ROOT_BEGINS_S, ROOT_CAST_S = 1201, 2, 600.0, 0.3, 1.5, 4.0
#: who runs off looks so far around its way for other monsters, and turns to a mate no farther than this
OTHERS_NEAR, TO_MATE = 500.0, 4000.0
#: a mate hit by a monster is helped this close, if the character has this share of its own HP; for so long at a time, and a
#: blow is remembered so long
HELP_RANGE, HELP_HP, HELP_S, HELP_FOR_S = 1000.0, 0.5, 45.0, 5.0
#: nothing is begun this close to a raid boss or its guards; who is hit by them runs off so far at a time
RAID_CLEAR, RAID_FLEE, RAID_FLEE_S = 800.0, 1500.0, 10.0
#: the dwarves' Spoil, the system messages that a monster is spoiled, the casts at one monster at most
SPOIL, SPOILED, SPOILS = 254, (612, 357), 2
#: before that it rests this long at most; it walks on when there is no target for this long, and looks for the next
#: monster to cast at only after a pause when the last one came to nothing
STRIKE_REST_S, STRIKE_IDLE_S, STRIKE_AGAIN_S = 240.0, 6.0, 10.0
#: share of HP below which the character rests before it goes on through a dangerous place
CAREFUL_HP = FIT_HP
#: a monster that stands among too many is left alone for so long before it is looked at again
CAMP_S = 15.0

#: farther items the agent walks to before it asks the server to pick them up
PICKUP_WALK = 150.0


@dataclass
class HuntResult:
    """Kills and deaths of a hunt and why it ended."""

    kills: int = 0
    deaths: int = 0
    reason: str = ""
    #: items picked up, items on the ground left (someone else's or out of reach)
    picked: int = 0
    left: int = 0
    #: drops of its kills the server kept for the player who did more damage
    refused: int = 0


def judge_hunt(_hunter, result: HuntResult, details: dict) -> tuple[str, str]:
    details.update(kills=result.kills, deaths=result.deaths, picked=result.picked, left=result.left, end=result.reason)
    if result.reason == "deaths":
        return INTERRUPTED, "died too often"
    if result.reason == "timeout" and not result.kills:
        return FAILED, "no kill"
    return OK, result.reason


class Tally:
    """The kills, deaths and loot from here on."""

    def __init__(self, fighter: "Fighter"):
        self.fighter = fighter
        self.kills, self.picked, self.deaths, self.left, self.refused = self._now()

    def _now(self) -> tuple[int, int, int, int, int]:
        f, events = self.fighter, self.fighter.session.world.events
        return events.kills, events.items_picked, f.deaths, f.loot_left, f.loot_refused

    def result(self, reason: str) -> HuntResult:
        kills, picked, deaths, left, refused = self._now()
        return HuntResult(kills - self.kills, deaths - self.deaths, reason, picked - self.picked, left - self.left,
                          refused - self.refused)


def raid_spots(session: Session) -> list[tuple[float, float]]:
    """Where the living raid monsters in sight are that we have no leave to fight, also those kept off the radar."""
    world, npcs = session.world, session.npcs
    return [(e["x"], e["y"]) for oid, e in [*world.char.radar.entries.items(), *world._ignored_entries.items()]
            if forbidden(session, e.get("npc_id")) and not getattr(npcs.get(oid), "dead", False)]


def by_raid(session: Session, entry: dict, spots: list[tuple[float, float]]) -> bool:
    """Whether a monster is of a raid or stands too near one of ``spots`` to be begun with."""
    return forbidden(session, entry.get("npc_id")) \
        or any(math.dist((entry["x"], entry["y"]), spot) < RAID_CLEAR for spot in spots)


def _strikes(skill_id: int) -> bool:
    info = skill_data.get_skill_info(skill_id, 1)
    return info is not None and info.category == "attack"


class Fighter:
    """The combat model's decision loop: a fight, the loot and the rest after it, defence and the respawn."""

    #: it does not step about in the fight: the boss it holds would come along, away from those who strike it
    plants = False

    #: of these monsters in sight those a fight is not begun with where they stand (:meth:`.hunting.Hunter._in_camps`)
    off_limits: Callable[[list[dict]], list[dict]] | None = None

    def __init__(self, session: Session, nav: Navigator, cfg: CombatConfig | None = None, seed: int | None = None):
        self.session = session
        self.cfg = cfg or CombatConfig()
        self.rng = np.random.default_rng(seed)
        self.nav = nav
        self._last_decision = 0.0
        self._restart_sent = 0.0
        self._death_at = 0.0
        self._pickup: tuple[int, float] = (0, 0.0)
        self._pickup_distance = 0.0
        self._pickup_tries = 0
        self.approach = Approach(session, nav)
        #: a healer, a buffer or an orc shaman on its own: spells before the staff, a second attacker to sleep
        self.support = SupportAlone(session, self.approach)
        #: the rules of the rooms in the catacombs and necropolises, for the hunt alone and the party
        self.rooms = RoomKeeper(session, self.approach)
        #: the target and the least distance to it so far
        self._nearest: tuple[int, float] = (0, 0.0)
        self._hands_at = 0.0
        #: which spells which monsters resist time after time
        self.resists = Resists.of(session)
        #: the last monster the model spoiled: (object id, casts, when the last was)
        self._spoiled: tuple[int, int, float] = (0, 0, 0.0)
        self._moved_at = 0.0
        #: toggle -> when the model switched it on
        self._toggled: dict[int, float] = {}
        #: when the model was last asked for a potion in the middle of a cast
        self._cast_asked = 0.0
        #: the monster the servitor was last sent at, and when
        self._pet_sent: tuple[int, float] = (0, 0.0)
        self._looked_at = 0.0
        #: when it last drank on the run
        self._sipped_at = 0.0
        #: the monsters that hit a member of the party: object id -> when
        self._on_mates: dict[int, float] = {}
        session.listeners.append(self._note_mates)
        #: what :meth:`threat_ahead` found: (npc id, name)
        self._threat: tuple[int, str] | None = None
        #: the last things done in the fight (for the report on a target that could not be hit)
        self.did: deque[tuple] = deque(maxlen=40)
        self.loot_left = 0
        self.loot_refused = 0
        self.deaths = 0
        #: why it leaves monsters alone, for who watches it (:mod:`.sight`)
        self.verdicts = Verdicts.of(session)
        #: where it died lately: the hunts, the quests and the party's places keep away from there
        self.deadly = DeadlyPlaces()
        #: how many aggressive monsters live where it could go
        self.density = Density(session)
        #: the target the party play chose, 0: the model's choice. It decides how to hit it, not whom
        self.keeps = 0
        #: called each round of every fight, those on the way as well (a quest's weapon for the last blow)
        self.each_round: Callable[[], object] | None = None
        #: asked each round of every fight: whether it is at something that no blow may break off (a soul crystal on the monster)
        self.catcher: Callable[[float], bool] | None = None

    @recorded("hunt", lambda self, *a, monsters=None, **k: {"home": list(self.session.position),
                                                          "monsters": sorted(monsters or [])}, judge_hunt)
    def fight(self, until: Callable[[], bool], timeout: float, monsters: set[int] | None = None) -> HuntResult:
        """Fight where the character stands until ``until()`` holds, it dies or ``timeout``; ``monsters`` as in :meth:`ready`."""
        s, world = self.session, self.session.world
        world.home = s.position
        tally = Tally(self)
        deadline = time.time() + timeout
        while True:
            if until():
                return tally.result("done")
            if time.time() > deadline:
                return tally.result("timeout")
            if self.deaths > tally.deaths:
                return tally.result("deaths")
            s.pump(0.05)
            self.tick(time.time(), monsters)

    def tick(self, now: float, monsters: set[int] | None = None) -> None:
        """One round of the fight."""
        if self.ready(now, monsters):
            self.decide(now)

    def ready(self, now: float, monsters: set[int] | None = None) -> bool:
        """
        Everything around a decision: death, loot, rest, the way to the target; ``True`` when the model may decide
        now. ``monsters``: template ids the character may fight; others in sight are ignored for a while (the model
        then picks among the allowed ones).
        """
        s, world, executor = self.session, self.session.world, self.session.executor
        _ = s.position  # brings the model's idea of where the character is up to date
        world.char.radar.prune(*world.xy)
        if world.dead:
            self._on_dead(now)
            return False
        self._restart_sent = 0.0
        if self.each_round is not None:
            self.each_round()
        if self.leave_raid(now):
            return False
        if self.catcher is not None and self.catcher(now):
            return False
        self.support.update()
        count_as_caster(s)
        self._leave_others_mobs(now)
        if spots := raid_spots(s):
            for entry in list(world.char.radar.entries.values()):
                if entry["object_id"] != world.target_id and entry.get("attacking_me_until", 0.0) <= now and by_raid(s, entry, spots):
                    self.verdicts.refuse(entry["object_id"], "raid", "rules", now)
                    world.ignore_target(entry["object_id"], 5.0, now)
        if monsters is not None:
            for entry in list(world.char.radar.entries.values()):
                # a monster that attacks the agent is fought back whatever it is
                if entry.get("npc_id") not in monsters and entry["object_id"] != world.target_id \
                        and entry.get("attacking_me_until", 0.0) <= now:
                    self.verdicts.refuse(entry["object_id"], "unwanted", "rules", now)
                    world.ignore_target(entry["object_id"], 30.0, now)
        if self.off_limits is not None:
            for entry in self.off_limits([e for e in world.char.radar.entries.values() if e["object_id"] != world.target_id
                                          and e.get("attacking_me_until", 0.0) <= now]):
                self.verdicts.refuse(entry["object_id"], "camp", "rules", now)
                world.ignore_target(entry["object_id"], CAMP_S, now)
        executor.sync_cooldowns(now)
        if self.cfg.buff_potions:
            executor.drink_buff_potions(now)
        executor.self_heal(now)
        self._note_approach(now)
        held = self.approach.held_off(world.target_id)
        if held:
            executor._engaged_at = now  # not out of reach for good
        engaged = world.target_id
        if executor.drop_stuck_target(now):
            self.verdicts.refuse(engaged, "stuck", "rules", now)
            s.journal.write({"kind": "stuck_target", "status": "note", "target": engaged, "did": list(self.did),
                             "mp": getattr(world.char, "cur_mp", None),
                             "packets": [[round(t - now, 1), w, hex(op), head[:60]] for t, w, op, _, head in list(s.journal.ring)[-25:]]})
            self.did.clear()
        if self._pick_up(now) or executor.rest(now):
            return False
        if self.needs_rest() and not self.attackers(now) and not world.target_alive():
            return False  # the sit on its way is not answered yet: no new fight on the last of the HP
        if now - self._last_decision < self.cfg.decision_interval:
            return False
        if executor.busy(now):
            self.act_in_cast(now)
            return False
        if held:  # nothing but a potion is of use
            return s.char.cur_hp <= self.cfg.potion_hp * max(s.char.max_hp, 1)
        return not self._come_closer(now)

    def decide(self, now: float) -> None:
        """Ask the model what to do and do it."""
        s, world, executor = self.session, self.session.world, self.session.executor
        if self.support.sleeps(self.attackers(now), now):
            self._last_decision = now
            self.did.append((round(now % 1000, 1), "sleep"))
            return
        if self.support.heals(now):
            self._last_decision = now
            self.did.append((round(now % 1000, 1), "heal"))
            return
        obs = self._observe(now)
        fighting = world.target_alive() or bool(self.attackers(now))
        decision = s.encoder.act(obs, sample=not self.cfg.greedy, rng=self.rng)
        if fighting and decision.action == "moved":
            self._moved_at = now
        if self.keeps in world.char.radar.entries and decision.mob_object_id is not None:
            decision = replace(decision, mob_object_id=self.keeps)
        elif self.verdicts.on:
            self._tell_choice(obs, decision, now)
        if decision.action == "used_skill" and decision.skill_id == SPOIL and not self._may_spoil(now):
            decision = replace(decision, action="attacked", skill_id=None)
        here = s.position
        did = executor.execute(decision, now)
        if decision.action == "used_skill":
            self._toggled[decision.skill_id] = now
        if decision.action == "pet_attack":
            self._pet_sent = (world.target_id, now)
        world.pos = here  # the executor takes a move for done; where it really goes the server tells
        if not self.did or self.did[-1][1] != did:
            mob = world.char.radar.entries.get(world.target_id) or {}
            self.did.append((round(now % 1000, 1), did, int(world.char.cur_hp), int(world.char.cur_mp),
                              mob.get("name"), round(world.distance_to(mob["x"], mob["y"])) if mob else None,
                              len(self.attackers(now)), len(world.char.radar.entries)))
        self._last_decision = now
        self._hands_on(now)

    def _tell_choice(self, obs, decision, now: float) -> None:
        """For who watches: how the model weighed the monsters, which of those in sight it was not shown or not let choose."""
        s = self.session
        ids, logp = decision.pointers or ((), ())
        ranked = sorted(zip(ids, np.exp(logp)), key=lambda r: -r[1])
        taken = decision.mob_object_id if decision.action in AIMED else s.world.target_id
        self.verdicts.choose("model", taken or 0, "model", now, ranked, "share")
        for oid, e in s.char.radar.entries.items():
            if oid in obs.mob_ids and oid not in ids:
                self.verdicts.refuse(oid, "attackers_first", "model", now)
            elif oid not in ids:
                dz = abs(e.get("z", s.position[2]) - s.position[2])
                if dz > MAX_TARGET_DZ:
                    self.verdicts.refuse(oid, "floor", "model", now, dz=round(dz), most=MAX_TARGET_DZ)
                else:
                    self.verdicts.refuse(oid, "unseen", "model", now)

    def _observe(self, now: float):
        """What the model sees now and may do."""
        s, world = self.session, self.session.world
        obs = s.encoder.observe(world.char, world.target_id, world.xy, has_loot=any(i.get("mine") for i in world.pending_loot),
                                has_potion=find_healing_potion(world.char) is not None, now=now)
        attackers, valid = self.attackers(now), dict(obs.valid)
        npc_id = self.resists.kind(world.target_id)
        useful = tuple(i for i in obs.usable_slots if not self._vain_heal(obs.panel[i])
                       and not self.resists.vain(obs.panel[i], npc_id) and not self._is_on(obs.panel[i], now))
        if len(useful) < len(obs.usable_slots):
            valid["used_skill"] = valid["used_skill"] and bool(useful)
            if not any(_strikes(obs.panel[i]) for i in useful):
                # who had a spell for it was to cast, not to hit or to look for another one: now it may
                alive = world.target_alive()
                valid["attacked"] = valid["attacked"] or alive and (
                    not attackers or any(a is world.char.radar.entries.get(world.target_id) for a in attackers))
                valid["selected_target"] = valid["selected_target"] or alive and bool(obs.mob_ids)
        # what the rest is weighed against is settled by now: the last spell was taken away after the step had been, and
        # three mystics of 2026-12-27 ended with no action left to choose from
        if any(valid[a] for a in ("attacked", "used_skill", "selected_target")):
            if (world.target_alive() or attackers) and now - self._moved_at < MOVE_EVERY_S:
                # the model at times steps around its target forever instead of hitting it (a mystic of level 20 did)
                valid["moved"] = False
            if attackers and self.plants:
                valid["moved"] = False
            if attackers:
                valid["picked_up"] = False  # a mystic lost half its HP bending down for herbs between two zombies
        if s.char.cur_hp > self.cfg.potion_hp * max(s.char.max_hp, 1):
            valid["used_item"] = False
        if not any(valid.get(a) for a in ACTIONS):
            valid["moved"] = True
        obs.valid.update(valid)
        return replace(obs, usable_slots=useful) if len(useful) < len(obs.usable_slots) else obs

    def _is_on(self, skill_id: int, now: float) -> bool:
        """
        A toggle that is on, or was switched on a moment ago: used again it would go off. 2026-12-29 the orc mystics
        spent every second decision of their fights on Soul Cry, on and off.
        """
        attrs = skill_data.skill_attrs(skill_id)
        return attrs is not None and attrs.operate_type == "T" and (
            now - self._toggled.get(skill_id, -1e9) < TOGGLE_ANSWER_S
            or any(b["skill_id"] == skill_id for b in getattr(self.session.char, "buffs", ())))

    def _vain_heal(self, skill_id: int) -> bool:
        """
        A heal, a recharge or a cure nobody it reaches needs (2026-12-27: a summoner cured its servitor of nothing 84 times
        in 35 minutes). One for a single target goes to the selected one: with a monster selected
        the server refuses it, and a cure too.
        """
        attrs = skill_data.skill_attrs(skill_id)
        if attrs is None or not attrs.effects or not attrs.effects <= HP_EFFECTS | MP_EFFECTS | CURES:
            return False
        s, world = self.session, self.session.world
        party = getattr(getattr(s, "party", None), "members", None) or {}
        pet = getattr(s.char, "pet", None) or {}
        if pet:
            pet = {**pet, "effects": getattr(s, "servitor_effects", {}).get(pet.get("object_id"), ())}
        me = {k: getattr(s.char, k, 0) for k in ("cur_hp", "max_hp", "cur_mp", "max_mp")}
        me["effects"] = getattr(s.char, "buffs", None) or ()
        if skill_data.needs_summon(skill_id):
            whom = [pet]
        elif attrs.target_type == "SELF":
            whom = [me]
        elif skill_data.targets_self(skill_id):  # the party, the clan
            whom = [me, *party.values()]
        elif world.target_id in party:
            whom = [party[world.target_id]]
        elif world.target_id == getattr(s.char, "object_id", None):
            whom = [me]
        elif pet and world.target_id == pet.get("object_id"):
            whom = [pet]
        else:
            return True
        if attrs.effects & CURES:
            # a cure this table does not know stands for a need; the server tells of every effect that comes or goes
            cured = CURED.get(skill_id)
            if cured is None or any(skill_data.get_abnormal_type(e["skill_id"]) in cured
                                    for m in whom for e in m.get("effects") or ()):
                return False
        kinds = [k for k, effects in (("hp", HP_EFFECTS), ("mp", MP_EFFECTS)) if attrs.effects & effects]
        # numbers that did not come yet stand for a need
        return all(m.get(f"max_{k}") and m.get(f"cur_{k}", 0) > self.cfg.heal_hp * m[f"max_{k}"] for m in whom for k in kinds)

    def _pet_idle(self, now: float) -> bool:
        """The character has a servitor or pet that neither fights its target nor is on the way there."""
        world = self.session.world
        pet, mob = getattr(world.char, "pet", None), world.target_id
        if not pet or pet.get("dead") or not world.target_alive():
            return False
        if pet.get("target_id") == mob and now < pet.get("attacking_until", 0.0) + PET_BETWEEN_S:
            return False
        sent, at = self._pet_sent
        return sent != mob or now - at > PET_COMES_S

    def act_in_cast(self, now: float) -> bool:
        """
        A cast runs: the model is asked as ever, and of all it may answer only a healing potion and the servitor's attack
        on the character's own target are done. The server takes both in the middle of a cast and the cast goes on; any
        other command would break it. (2026-12-26: a warlock of level 48 was asked twice in its last 14 seconds, between
        casts of 2-6 s, and died with 95 potions in the bag; the model wanted one at 25 % of its HP. 2026-12-27: a phantom
        summoner's servitor stood by at 98 of 140 kills: at each decision a spell came before its order.) ``True`` when
        it did one of them.
        """
        s, world, executor = self.session, self.session.world, self.session.executor
        if now >= world.cast_until or now - self._cast_asked < self.cfg.decision_interval:
            return False
        idle = self._pet_idle(now)
        if not idle and (s.char.cur_hp > self.cfg.potion_hp * max(s.char.max_hp, 1) or find_healing_potion(world.char) is None):
            return False
        self._cast_asked = now
        history = s.encoder.history()
        obs = self._observe(now)
        may = {a for a, on in (("used_item", True), ("pet_attack", idle)) if on and obs.valid.get(a)}
        decision = s.encoder.act(obs, sample=not self.cfg.greedy, rng=self.rng) if may else None
        if decision is not None and decision.action == "pet_attack" and self.keeps == world.target_id:
            decision = replace(decision, mob_object_id=self.keeps)  # as in decide: whom to fight is settled
        if decision is None or decision.action not in may \
                or decision.action == "pet_attack" and decision.mob_object_id not in (None, world.target_id):
            s.encoder.restore(history)  # nothing was done: the next decision sees no step here
            return False
        did = executor.execute(decision, now)
        if decision.action == "pet_attack":
            self._pet_sent = (world.target_id, now)
        self.did.append((round(now % 1000, 1), did, int(world.char.cur_hp), int(world.char.cur_mp), "in a cast", None,
                         len(self.attackers(now)), len(world.char.radar.entries)))
        return True

    def engage(self, mob: int) -> None:
        """Take a monster as the target and go for it: the model alone does not walk to a passive one far off."""
        s = self.session
        x, y, z = s.position
        s.send(packets.build_action(mob, x, y, z))
        s.world.target_id = mob
        if self.approach.clear(mob):
            s.send(packets.build_attack_request(mob, x, y, z))

    def _may_spoil(self, now: float) -> bool:
        """Whether a Spoil at the target makes sense: the model casts it on and on, and every cast costs a blow."""
        s = self.session
        target_id, casts, at = self._spoiled
        if target_id != s.world.target_id:
            target_id, casts, at = s.world.target_id, 0, now
        if casts >= SPOILS or casts and any(t >= at and m in SPOILED for t, m in s.system_messages):
            return False
        self._spoiled = (target_id, casts + 1, now if casts == 0 else at)
        return True

    def _come_closer(self, now: float) -> bool:
        """
        The way to the target (:class:`approach.Approach`): ``True`` when the character walked some of it, or when there
        is none and the target is left alone.
        """
        s, world = self.session, self.session.world
        target = world.target_id
        entry = world.char.radar.entries.get(target) if target else None
        if entry is None:
            return False
        fought = bool(self.attackers(now))
        step = self.approach.step(target, now, interrupt=lambda: not fought and bool(self.attackers()))
        if step is Step.NO_WAY:
            self.verdicts.refuse(target, "no_way", "rules", now)
            world.ignore_target(target, s.executor.cfg.ignore_target_s, now)
            s.encoder.reset_session()
        return step is not Step.HIT

    def _note_approach(self, now: float) -> None:
        """A far target is not stuck while the character gets closer to it."""
        world, executor = self.session.world, self.session.executor
        target = world.char.radar.entries.get(world.target_id) if world.target_id else None
        if target is None or getattr(executor, "_engaged", 0) != world.target_id:
            self._nearest = (0, 0.0)
            return
        x, y, _ = self.session.position
        far = math.hypot(x - target["x"], y - target["y"])
        target_id, least = self._nearest
        if target_id != world.target_id or far < least - 60:
            self._nearest = (world.target_id, far)
            if target_id == world.target_id:
                executor._engaged_at = now

    def _hands_on(self, now: float) -> None:
        """A target that took no hit for a while is attacked with the weapon in hand: no MP or no spell for it."""
        s, world = self.session, self.session.world
        executor = s.executor
        if not world.target_alive() or getattr(executor, "_engaged", 0) != world.target_id:
            return
        idle = now - max(executor._engaged_at, world.last_hit_at)
        if idle < HANDS_ON_S or now - self._hands_at < HANDS_ON_S or executor.busy(now):
            return
        self._hands_at = now
        s.send(packets.build_attack_request(world.target_id, *s.position))
        self.did.append((round(now % 1000, 1), "hands on"))

    def needs_rest(self) -> bool:
        """The character sits, or would like to after a fight: too little HP or MP for the next one."""
        s = self.session
        char, cfg = s.char, s.executor.cfg
        if s.world.sitting:
            return True
        mp_min = cfg.rest_mp_caster if char.class_id in cfg.caster_classes else 0.0 if getattr(s.executor, "hurry", False) else cfg.rest_mp
        hp_min = cfg.rest_hp_dagger if char.class_id in cfg.dagger_classes else cfg.rest_hp
        return (char.max_hp and char.cur_hp / char.max_hp < hp_min) or (char.max_mp and char.cur_mp / char.max_mp < mp_min)

    def _leave_others_mobs(self, now: float) -> None:
        """
        Off the radar with the monsters other players fight and those the player has not noticed yet; back on it with
        those left alone long enough.
        """
        world = self.session.world
        if self.cfg.others_mob_s <= 0:
            return
        for oid, entry in list(world.char.radar.entries.items()):
            if oid != world.target_id and entry.get("attacking_me_until", 0.0) <= now and not self.session.noticed(oid, now):
                self.verdicts.refuse(oid, "unnoticed", "rules", now)
                world.ignore_target(oid, 0.3, now)
        for entry in list(world.char.radar.entries.values()):
            if entry.get("by_other_until", 0.0) > now and entry["object_id"] != world.target_id \
                    and entry.get("attacking_me_until", 0.0) <= now:
                self.verdicts.refuse(entry["object_id"], "others", "rules", now)
                world.ignore_target(entry["object_id"], self.cfg.others_mob_s, now)
                entry["by_other_until"] = 0.0
        for oid, entry in list(world._ignored_entries.items()):
            if world.ignored.get(oid, 0.0) <= now:
                del world._ignored_entries[oid]
                world.char.radar.entries.setdefault(oid, entry)

    def _pick_up(self, now: float) -> bool:
        """
        Pick up the drops of the agent's own kills when no monster is fighting it; ``True`` while it does. One item
        at a time until it is taken, refused (another player's) or failed twice; the agent walks to far ones itself.
        """
        s, world = self.session, self.session.world
        object_id, asked = self._pickup
        current = next((i for i in world.pending_loot if i["object_id"] == object_id), None) if object_id else None
        if object_id and current is None:
            log.debug("Item %d gone after %.1fs (picked %d)", object_id, now - asked, world.events.items_picked)
            self._pickup, self._pickup_tries = (0, 0.0), 0
        if current is not None and world.pickup_failed_at >= asked:
            # the server refused it: the main damage dealer of that monster was someone else
            self.loot_refused += 1
            log.debug("Pick up of %d refused", object_id)
            # the rest of that monster's drop is the other player's too
            dropper = current.get("dropper_id")
            others = [i["object_id"] for i in world.pending_loot
                      if dropper and i.get("dropper_id") == dropper and i["object_id"] != object_id]
            self.loot_refused += len(others)
            world.pending_loot = [i for i in world.pending_loot if i["object_id"] not in others]
            self._drop_loot(object_id)
            return False
        if not world.pending_loot or s.executor.busy(now):
            return False
        if any(m.get("attacking_me_until", 0.0) > now for m in world.char.radar.entries.values()):
            return False
        if world.target_alive():
            # The model takes the next monster right after a kill: the drop comes first while that one is untouched
            # (no hit on it since it became the target, it does not attack); the fight follows.
            ex = s.executor
            if getattr(ex, "_engaged", 0) != world.target_id or world.last_hit_at >= getattr(ex, "_engaged_at", now):
                return False
        speed = max(float(getattr(world.char, "run_spd", 0) or 0), 80.0)
        if current is not None:
            if now - asked < 2.0 + self._pickup_distance / speed:
                return True  # the server is at it
            if self._pickup_tries >= 2:
                self.loot_left += 1
                log.info("Left %s x%s at %.0f (target %s, me %s, it %s)", s.knowledge.item_name(current.get("item_id", 0)),
                         current.get("count"), world.distance_to(current["x"], current["y"]), world.target_id or "-",
                         world.pos, (current["x"], current["y"], current["z"]))
                self._drop_loot(object_id)
                return False
            item = current
        else:
            near = self.loot_near()
            if not near:
                return False
            item = min(near, key=lambda i: world.distance_to(i["x"], i["y"]))
            if not self.approach.comes_back(Point(int(item["x"]), int(item["y"]), int(item["z"]))):
                self.loot_left += 1
                log.info("Left %s: no way back from %s", s.knowledge.item_name(item.get("item_id", 0)),
                         (item["x"], item["y"], item["z"]))
                self._drop_loot(item["object_id"])
                return False
            self._pickup_tries = 0
        far = world.distance_to(item["x"], item["y"])
        if far > PICKUP_WALK:
            # the server does not walk the character to a far item: the agent walks there itself
            self.nav.move_to(Point(item["x"], item["y"], item["z"]), arrive=40, timeout=4.0 + far / speed,
                             interrupt=lambda: bool(self.attackers()))
            if not any(i["object_id"] == item["object_id"] for i in world.pending_loot):
                return True  # someone took it meanwhile
            now = time.time()
        log.debug("Pick up %s %d at %.0f (me %s, try %d)", s.knowledge.item_name(item.get("item_id", 0)),
                  item["object_id"], world.distance_to(item["x"], item["y"]), world.pos, self._pickup_tries + 1)
        s.send(packets.build_action(item["object_id"], item["x"], item["y"], item["z"]))
        self._pickup = (item["object_id"], now)
        self._pickup_tries += 1
        self._pickup_distance = world.distance_to(item["x"], item["y"])
        return True

    def loot_near(self) -> list[dict]:
        """The drops to pick up: of the agent's own kills (the others belong to whoever killed the monster), not too far."""
        world = self.session.world
        return [i for i in world.pending_loot
                if i.get("mine") and world.distance_to(i["x"], i["y"]) <= self.cfg.pickup_range]

    def _drop_loot(self, object_id: int) -> None:
        world = self.session.world
        world.pending_loot = [i for i in world.pending_loot if i["object_id"] != object_id]
        self._pickup, self._pickup_tries = (0, 0.0), 0

    def attackers(self, now: float | None = None) -> list[dict]:
        """The monsters in sight that are attacking the character."""
        now = time.time() if now is None else now
        return [m for m in self.session.world.char.radar.entries.values() if m.get("attacking_me_until", 0.0) > now]

    def fights_well(self, level: int) -> bool:
        """Whether a monster of ``level`` is one for the character: its spells land, or a servitor fights for it."""
        char = self.session.char
        pet, most = getattr(char, "pet", None), reach(char)
        return most is None or level <= most + SPELL_SPARE or bool(pet and not pet.get("dead"))

    def stands_up_to(self, level: int) -> bool:
        """Whether it stops on the way for a monster of ``level``: a healer alone in the field runs on, as its player would."""
        char = self.session.char
        return hunts_alone(getattr(char, "class_id", None) or 0, char.level) or level <= char.level - SUPPORT_BEATS

    def runs_on(self) -> bool:
        """Something attacks on the way and to run on is the better chance."""
        return self.outclassed() or not all(self.stands_up_to(m.get("level") or 0) for m in self.attackers())

    def sip(self, now: float) -> bool:
        """A healing potion on the run, where the model is not asked."""
        s = self.session
        if now - self._sipped_at < SIP_S or s.char.cur_hp > self.cfg.potion_hp * max(s.char.max_hp, 1) \
                or (potion := find_healing_potion(s.char)) is None:
            return False
        self._sipped_at = now
        s.send(packets.build_use_item(potion["object_id"]))
        return True

    def _note_mates(self, body: bytes, now: float) -> None:
        """Session listener: which monsters hit the others of the party."""
        party = getattr(self.session, "party", None)
        if body[0] != G.ATTACK or party is None or not party.members:
            return
        attack = packets.parse_attack(body)
        if attack and any(h[0] in party.members for h in attack["hits"]):
            self._on_mates[attack["attacker_id"]] = now

    def mates_hit(self) -> bool:
        """Something hits a mate beside the character, whether it could help or not."""
        now = time.time()
        return any(now - at <= HELP_FOR_S for at in self._on_mates.values())

    def mate_attacked(self, now: float | None = None) -> dict | None:
        """The nearest monster that hits a mate beside the character and that it can take on, healthy as it is."""
        now, s = time.time() if now is None else now, self.session
        self._on_mates = {m: at for m, at in self._on_mates.items() if now - at <= HELP_FOR_S}
        if not self._on_mates or s.char.cur_hp < HELP_HP * max(s.char.max_hp, 1):
            return None
        entries = s.world.char.radar.entries
        foes = [m for oid in self._on_mates if (m := entries.get(oid)) is not None and s.distance(m["x"], m["y"]) <= HELP_RANGE
                and (m.get("level") or 0) - s.char.level <= TOO_STRONG and self.fights_well(m.get("level") or 0)
                and self.stands_up_to(m.get("level") or 0) and not forbidden(s, m.get("npc_id"))]
        return min(foes, key=lambda m: s.distance(m["x"], m["y"]), default=None)

    def help_mate(self) -> bool:
        """Turn to the monster that hits a mate, as who walks in company does. ``True`` when it fought."""
        s, foe = self.session, self.mate_attacked()
        if foe is None:
            return False
        mob, kills = foe["object_id"], s.world.events.kills
        log.info("Helps a mate against %s", foe.get("name"))
        self.nav.stand_up()
        self.keeps = mob
        try:
            self.engage(mob)
            self.fight(until=lambda: not self.attackers() and (s.world.target_id != mob or not s.world.target_alive()), timeout=HELP_S)
        finally:
            self.keeps = 0
        if s.world.events.kills == kills:
            self._on_mates.pop(mob, None)
        return True

    def outclassed(self) -> bool:
        """Something attacks that the character cannot beat: to run on is the better chance."""
        return any((m.get("level") or 0) - self.session.char.level > TOO_STRONG or forbidden(self.session, m.get("npc_id"))
                   or not self.fights_well(m.get("level") or 0) for m in self.attackers())

    def leave_raid(self, now: float, stop: Callable[[], bool] = lambda: False) -> bool:
        """
        A raid boss or its guards hit the character: it runs off from them, a leg at a time, and does not hit back
        (2026-12-26: a mage of level 49 pulled a raid boss as the next monster and died to its archers, raised twice, in
        eighty seconds). ``True`` when it ran.
        """
        s = self.session
        hit_by = [m for m in self.attackers(now) if forbidden(s, m.get("npc_id"))]
        if not hit_by or s.world.dead:
            return False
        log.info("Hit by %s of a raid: runs off", ", ".join(sorted({str(m.get("name")) for m in hit_by})))
        self._leg_away(hit_by, stop)
        return True

    def shake_off(self, stop: Callable[[], bool] = lambda: False) -> bool:
        """
        Standing, and hit by what it does not stand up to: it roots it if it can, runs off from it, a few legs, and drinks.
        ``True`` when nothing is after it any more. 2027-01-01, 39 of them on the server's log: one monster at the start and
        HP nearly full, 22 dead; the monster kept pace, and those who died had met two more on the way, the others none. On the
        same places of a private server a cleric died 24 times of 40 straight on, 12 of 37 with the spell and the wary way.
        """
        s, legs = self.session, 0
        while (foes := self.attackers()) and not s.world.dead and not stop() and legs < SHAKE_LEGS:
            if not legs:
                log.info("Runs off from %s", ", ".join(sorted({str(m.get("name")) for m in foes})))
            legs += 1
            self.sip(time.time())
            self.nav.stand_up()
            self.root(foes)
            self._leg_away(foes, lambda: s.world.dead or stop(), wary=True)
        return not s.world.dead and not self.attackers()

    def root(self, foes: list[dict]) -> bool:
        """Hold the nearest of a few attackers where it stands; whether the spell was cast (it may still be resisted)."""
        s, now = self.session, time.time()
        char = s.char
        level = next((sk.get("level", 1) for sk in char.skills if sk.get("id", sk.get("skill_id")) == ROOT), 0)
        near = [m for m in foes if s.distance(m["x"], m["y"]) <= ROOT_RANGE]
        if not level or not near or len(foes) > ROOT_FOES or char.cur_mp < mp_cost(ROOT, level) \
                or char.cur_hp < ROOT_HP * max(char.max_hp, 1) or s.encoder._cooldown_until.get(ROOT, 0.0) > now:
            return False
        foe = min(near, key=lambda m: s.distance(m["x"], m["y"]))
        aim(s, foe["object_id"])
        s.send(packets.build_use_skill(ROOT))
        if not s.wait_until(lambda: s.world.dead or s.world.cast_until > time.time(), ROOT_BEGINS_S):
            return False
        s.wait_until(lambda: s.world.dead or time.time() >= s.world.cast_until, ROOT_CAST_S)
        log.info("Roots %s", foe.get("name"))
        return True

    def _ways_off(self, away: float, turns: tuple[float, ...], hit_by: list[dict]) -> list[float]:
        """The turns from the way straight off: to a mate near enough first, then past the fewest other monsters."""
        s = self.session
        x, y, _ = s.position
        after = {m["object_id"] for m in hit_by}
        others = [(m["x"], m["y"]) for oid, m in s.world.char.radar.entries.items() if oid not in after]
        party = getattr(s, "party", None)
        mates = [p for oid, m in (party.members.items() if party is not None else ())
                 if m.get("cur_hp", 1) > 0 and (p := s._place_of(oid)) is not None and 0 < s.distance(*p) <= TO_MATE]

        def met(turn: float) -> int:
            dx, dy = math.cos(away + turn), math.sin(away + turn)
            along = [((mx - x) * dx + (my - y) * dy, abs((my - y) * dx - (mx - x) * dy)) for mx, my in others]
            return sum(1 for far, beside in along if 0 < far < RAID_FLEE + OTHERS_NEAR and beside < OTHERS_NEAR)

        order = sorted(turns, key=met)  # of equals the one straightest away
        if mates:
            mx, my = min(mates, key=lambda p: s.distance(*p))
            order.insert(0, math.atan2(my - y, mx - x) - away)
        return order

    def _leg_away(self, hit_by: list[dict], stop: Callable[[], bool], wary: bool = False) -> None:
        """One leg away from them; ``wary``: to where others of the party are, or past as few monsters as it can."""
        s = self.session
        x, y, z = s.position
        away = math.atan2(y - sum(m["y"] for m in hit_by) / len(hit_by), x - sum(m["x"] for m in hit_by) / len(hit_by))
        s.world.target_id = 0
        turns = (0.0, 0.8, -0.8, 1.6, -1.6)  # straight away first, then to either side if that leads nowhere
        for turn in self._ways_off(away, turns, hit_by) if wary else turns:
            goal = Point(int(x + RAID_FLEE * math.cos(away + turn)), int(y + RAID_FLEE * math.sin(away + turn)), int(z))
            self.nav.move_to(goal, arrive=150.0, timeout=RAID_FLEE_S, interrupt=stop)
            if s.world.dead or stop() or s.distance(x, y) > RAID_FLEE / 3:
                break

    @recorded("revive", lambda self, *a: {})
    def revive(self, timeout: float = 60.0) -> bool:
        """Dead: ask for the town respawn and wait until the character stands there again."""
        s = self.session
        deadline = time.time() + timeout
        while s.world.dead and time.time() < deadline:
            s.pump(0.1)
            self._on_dead(time.time())
        if not s.world.dead:
            s.idle(2.0)  # the new surroundings arrive
        return not s.world.dead

    def defend(self, timeout: float = 180.0, or_run: bool = False) -> HuntResult:
        """
        Fight back the monsters attacking the character (as a player does on the way), rest if it took much, then go on.
        ``or_run``: no longer than until one it does not stand up to is among them; what then is up to the caller.
        """
        s = self.session
        log.info("Attacked on the way by %s", [m.get("name") for m in self.attackers()])
        with self._careful():
            return self.fight(until=lambda: or_run and self.runs_on()
                              or not self.attackers() and not s.world.target_alive() and not self.loot_near()
                              and not self.needs_rest(),
                              timeout=timeout)

    def threat_ahead(self) -> bool:
        """An aggressive monster a mystic should cast at before it comes: in spell range with a clear line to it."""
        s, now = self.session, time.time()
        if now - self._looked_at < 0.5 or self.nav.geomap is None:
            return False
        self._looked_at = now
        x, y, z = s.position
        threats = []
        for entry in s.world.char.radar.entries.values():
            npc_id, far = entry.get("npc_id"), math.hypot(entry["x"] - x, entry["y"] - y)
            npc = s.knowledge.npc(npc_id) if npc_id is not None else None
            if far > STRIKE_RANGE or abs(entry["z"] - z) > 250 or npc is None or npc_data.is_raid(npc_id):
                continue
            if not self.fights_well(entry["level"]) or not self.stands_up_to(entry["level"]):
                continue  # to cast first is of no use: past it, as a fighter would
            if npc["is_aggressive"] and -5 <= entry["level"] - s.char.level <= TOO_STRONG \
                    and self.nav.geomap.straight(Point(x, y, z), self.nav.geomap.grounded(
                        Point(int(entry["x"]), int(entry["y"]), int(entry["z"]))), False):
                threats.append((far, npc_id, entry.get("name")))
        self._threat = min(threats, key=lambda t: t[0])[1:] if threats else None
        return self._threat is not None

    def strike_first(self) -> bool:
        """
        A mystic does not wait until the monster of :meth:`threat_ahead` reaches it: it stops in spell range, healthy,
        and casts first. ``True`` when it fought.
        """
        s, now = self.session, time.time()
        if self._threat is None:
            return False
        (npc_id, name), self._threat = self._threat, None
        x, y, z = s.position
        log.info("Casting first at %s", name)
        if s.motion is not None and not s.motion.arrived(now):
            s.send(packets.build_move_to_location(x, y, z, x, y, z))  # stand still
        # rest first: a character that sits picks no target, and the wait for a kill would run out
        self.recover(timeout=STRIKE_REST_S)
        if s.world.dead:
            return True
        kills, engaged_at = s.world.events.kills, time.time()

        def over() -> bool:
            nonlocal engaged_at
            if self.attackers() or s.world.target_alive():
                engaged_at = time.time()
                return False
            if s.world.events.kills > kills:
                return not self.needs_rest() and not self.loot_near()
            return time.time() - engaged_at > STRIKE_IDLE_S  # it walked off or cannot be reached

        with self._careful():
            self.fight(until=over, timeout=60.0, monsters={npc_id})
        if s.world.events.kills == kills:
            self._looked_at = time.time() + STRIKE_AGAIN_S  # nothing came of it: walk on
        return True

    @contextmanager
    def _careful(self):
        """Rest earlier: the next fight may come before the character wants it."""
        cfg = self.session.executor.cfg
        before = cfg.rest_hp, cfg.rest_hp_dagger
        cfg.rest_hp = cfg.rest_hp_dagger = CAREFUL_HP
        try:
            yield
        finally:
            cfg.rest_hp, cfg.rest_hp_dagger = before

    def recover(self, timeout: float = 120.0) -> None:
        """Sit until healthy, e.g. in town after a death."""
        s = self.session
        deadline = time.time() + timeout
        with self._careful():
            while time.time() < deadline and not s.world.dead and not self.attackers() and self.needs_rest():
                s.pump(0.1)
                s.executor.rest(time.time())

    def _raise_wait(self) -> float:
        """
        How long the dead character waits before it asks for the town: a party member alive within 3000 may have a
        scroll; longer when someone there knows Resurrection (a dead one, or the character itself, is raised first). With
        nobody there it waits for a healer that ran off (:meth:`_comes_back`). From level :data:`~.density.HIGH` on so much
        longer as a death costs more there.
        """
        s, cfg = self.session, self.cfg
        party = getattr(s, "party", None)
        members = list(party.members.values()) if party is not None else []
        near = [m for m in members if self._within(m, 3000)]
        if any(m.get("cur_hp", 1) > 0 for m in near):
            raiser = any(sk.get("id") == RESURRECTION for sk in s.char.skills) or any(heals(m) for m in near)
            wait = cfg.wait_for_raise if raiser else cfg.wait_for_scroll
        elif any(self._comes_back(m) for m in members):
            wait = cfg.wait_for_return
        else:
            return cfg.respawn_after
        return wait * (HIGH_WAITS if s.char.level >= HIGH else 1.0)

    def _within(self, member: dict, reach: float) -> bool:
        """Whether a party member is so near; one whose place is not known counts as near."""
        pos = member.get("pos")
        return pos is None or self.session.distance(pos[0], pos[1]) <= reach

    def _comes_back(self, member: dict) -> bool:
        """
        Whether a member may still come to raise the dead character: a healer, alive, no farther than one runs from
        monsters (2026-12-28: 5900 off, and the dead one was in Dion after 26 s), that did not say since that it will not.
        """
        s = self.session
        return heals(member) and member.get("cur_hp", 1) > 0 and self._within(member, RUN_OFF) \
            and not any(line["name"] == member.get("name") and line["time"] >= s.world.dead_since and says_no_raise(line["text"])
                        for line in getattr(s, "chat", ()))

    def _tell_death(self, now: float) -> None:
        world = self.session.world
        if not world.lived:
            log.info("It lay dead already when it came in")
            return
        self.deaths += 1
        party = getattr(self.session, "party", None)
        self.deadly.died(*self.session.position[:2], self.session.char.level, now,
                         alone=party is None or not party.members,
                         by=[int(m["level"]) for m in self.attackers(now) if m.get("level")])
        log.warning("Died at %s", world.pos)
        by = self.session.journal.killer(now)
        self.session.journal.write({"kind": "death", "status": "note", "did": list(self.did), "by": by,
                                    "by_player": by in {i.get("name") for i in self.session.player_info.values()},
                                    "attackers": [m.get("name") for m in self.attackers(now)]})

    def _on_dead(self, now: float) -> None:
        world = self.session.world
        if world.dead_since != self._death_at:
            self._death_at = world.dead_since
            self._tell_death(now)
        wait = self._raise_wait()
        if getattr(self.session, "raise_due", 0.0):
            return  # somebody raises it: about to click
        if now - world.dead_since >= wait and now - self._restart_sent > 10.0:
            self.session.send(packets.build_request_restart_point(0))  # to the nearest town
            self._restart_sent = now

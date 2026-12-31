"""
The fight of one character's party play: the picture (:class:`view.FightView`), how we mean to fight
(:class:`plan.FightPlan`) and the target (:class:`choice.TargetChoice`) put together, and what follows from them for the
hands: the tank turns the monsters that hit others, the target is taken and held, a crowd is put to sleep.

``PartyPlay`` asks :meth:`PartyFight.guard` first in every tick (somebody of us is hit: get up, leave the loot) and
fights :meth:`PartyFight.wanted`. The combat model chooses how to hit, never whom.
"""

from __future__ import annotations

import logging
import math
from dataclasses import replace

from l2_client import packets

from ..approach import SPELL_CLASSES
from ..raid.permit import forbidden
from ..roles import heals, mp_cost
from ..sight.verdict import Verdicts
from . import plan as _plan
from .choice import DRINKS_AT, Target, TargetChoice, rescuer
from .plan import FightPlan, heard
from .view import FightView, View, puts_to_sleep

log = logging.getLogger(__name__)

#: Aggression (knights) and the same on all monsters around, within this distance (affectRange 200, the places are a
#: little off); after either a monster is given this long to turn
AGGRESSION, AURA_OF_HATE, AURA_RANGE, TURNS_S = 28, 18, 180.0, 2.5
#: Aggression is cast from this near
PROVOKES = 600.0
#: the choice is thought over this often (at once when somebody new is hit); a target the model or a cast let go of is
#: taken again after this long
THINKS_S, AGAIN_S = 0.5, 1.0
#: hit again so often while it hits one of us and no hate could be cast
STRIKE_S = 2.5
#: one sleep after the other
SLEEP_AGAIN_S = 3.0


class PartyFight:
    """Whom to fight now, for :class:`..mind.party_play.PartyPlay`."""

    def __init__(self, play, persona=None):
        self.play = play
        self.session = play.session
        self.persona = persona
        self.seen = FightView(play.session)
        self.choice = TargetChoice()
        #: what the party and the planner asked for, on top of the defaults: (wish, until when)
        self.wishes: list[tuple[dict, float]] = []
        self.view: View | None = None
        self._thought_at = 0.0
        self._dirty = True
        #: the pull thought of last: a new one is a target at once, not at the next thought
        self._pulled = 0
        self._heard_at = 0.0
        self._aggression_at = self._engaged_at = self._slept_at = 0.0
        #: monster -> when the character last cast hate on it
        self._aggro_at: dict[int, float] = {}
        self._engaged_for: Target | None = None
        self._told: tuple[int, str] = (0, "")
        #: the monsters whose taking is in the journal already
        self._taken: set[int] = set()
        self.seen.shots = getattr(play.rooms, "shots", None)

    # -- what goes on -----------------------------------------------------------------------------------------------

    def listen(self, body: bytes, now: float) -> None:
        before = {m: who for m, (who, _) in self.seen.on_us.items()}
        self.seen.listen(body, now)
        me = self.session.char.object_id
        for mob, (who, _) in self.seen.on_us.items():
            if before.get(mob) != who:
                self._dirty = True
                if who != me:
                    self.play._unhide(mob)  # a monster on a party member is never kept off the radar

    def forget(self, now: float) -> None:
        self.seen.forget(now)

    def wish(self, wish: dict, now: float, seconds: float) -> None:
        """A word about how to fight: a player's, the planner's."""
        self.wishes = [(w, t) for w, t in self.wishes if t > now][-7:] + [(wish, now + seconds)]
        self._dirty = True

    def _listen_words(self, now: float) -> None:
        s = self.session
        members = self.play.members()
        for line in list(getattr(s, "chat", ())):
            if line["time"] <= self._heard_at or line["own"] or line["channel"] != "party":
                continue
            self._heard_at = line["time"]
            names = {m.get("name") or "": o for o, m in members.items()}
            speaker = names.get(line.get("name") or "")
            if speaker is None or now - line["time"] > 60.0:
                continue
            wish = heard(str(line["text"]), speaker, names | {getattr(s.char, "name", ""): s.char.object_id},
                         [o for o, m in members.items() if heals(m)])
            if wish:
                log.info("How to fight: %s (%s)", wish, line["text"])
                self.wish(wish, now, _plan.GUARD_S)

    def plan(self, view: View) -> FightPlan:
        plan = FightPlan.default(view.allies, self.persona)
        self.wishes = [(w, t) for w, t in self.wishes if t > view.now]
        for wish, _ in self.wishes:
            plan = plan.apply(wish)
        return replace(plan, focus=self.play._focus)

    def look(self, now: float) -> View:
        """The fight as it is now."""
        play, s = self.play, self.session
        ahead = play.leader_target(now) if play.way == "follow" else None
        extra = {play.pull if play.way == "lead" else 0, play._focus[0] if play._focus[1] > now else 0, ahead or 0} - {0}
        failed = play.fighter.approach.failed
        barred = {m for m in self.seen.engaged(now) | extra
                  if failed.get(m, 0.0) > now or forbidden(s, (play._entry(m) or {}).get("npc_id"))
                  or not s.noticed(m, now, m in self.seen.on_us or m in self.seen.hit)}
        barred |= {m for m in self.seen.engaged(now) | extra if play.theirs(m, now)}
        barred |= play.tactics.beyond(play, (self.seen.engaged(now) | extra) - barred, now)
        rooms = play.rooms if play.in_rooms else None
        facts = (1.0, 1.0)
        if rooms is not None:
            mates = rooms.mates()
            facts = rooms.comfort._known(rooms.team(mates))[:2]
        potion = rooms.potion()[1] if rooms is not None else 0.0
        leader = s.char.object_id if play.way == "lead" else play.member_id(play.leader) or 0
        view = self.seen.look(now, extra, barred, leader, self._taunts(now), facts, potion)
        if play.way == "lead" and view.front != view.me:
            view = replace(view, front=view.me)  # the tank idles and we took over
        elif play.way == "follow" and leader in view.allies and play.asked == "follow" \
                and view.allies[leader].member.role != "healer":
            view = replace(view, front=leader)  # told whom to follow
        return view

    def think(self, now: float) -> Target:
        """The target now; worked out again every half a second and when somebody new is hit."""
        held = self.choice.last.object_id
        npc = self.session.npcs.get(held)
        gone = held and (npc is None or npc.dead)
        pull, self._pulled = self._pulled, self.play.pull if self.play.way == "lead" else 0
        if not self._dirty and not gone and pull == self._pulled and 0 <= now - self._thought_at < THINKS_S and self.view is not None:
            return self.choice.last
        self._thought_at, self._dirty = now, False
        self._listen_words(now)
        self.view = view = self.look(now)
        target = self.choice.choose(view, self.plan(view)) if view.me in view.allies else Target()
        self._tell_choice(view, target, now)
        if (target.object_id, target.why) != self._told and target.object_id:
            if target.object_id != self._told[0]:
                foe = view.foes[target.object_id]
                sighted = getattr(self.session, "sighted", {}).get(target.object_id)
                self.session.journal.write({
                    "kind": "target", "status": "note", "target": target.object_id, "why": target.why, "cost": target.cost,
                    "from": self._told[0], "foes": len(view.foes), "on": foe.on, "front": view.front,
                    "hp": round(view.allies[view.me].share, 2), **({"sighted_s": round(now - sighted, 1)} if sighted else {})})
                log.info("Target %s: %s (%d in the fight, %.2f)", foe.kind.name or target.object_id, target.why,
                         len(view.foes), target.cost)
            self._told = (target.object_id, target.why)
        return target

    def _tell_choice(self, view: View, target: Target, now: float) -> None:
        """For who watches: what each monster of the fight would cost, and why the others were not weighed."""
        verdicts = Verdicts.of(self.session)
        if not verdicts.on or not view.foes:
            return  # out of a fight the last word is the one on the pull
        weighed = [(o.target, o.cost) for o in self.choice.weighed]
        verdicts.choose("fight", target.object_id, target.why, now, weighed, "loss")
        for oid, foe in view.foes.items():
            if oid == target.object_id or any(oid == m for m, _ in weighed):
                continue
            why = "barred" if foe.barred else "asleep" if foe.asleep else "not_begun" if not foe.fought \
                else "rescued" if weighed or target.object_id else "waits"
            verdicts.refuse(oid, why, "fight", now)

    # -- the hands --------------------------------------------------------------------------------------------------

    def threats(self, now: float) -> list[int]:
        """
        The monsters that hit others of us and are ours to take: for a tank those that no other tank holds or has just
        turned, those nobody nearer or abler takes for the others. First the one hate was not cast on for the longest, then the latest hit.
        """
        self.think(now)
        view, play, s = self.view, self.play, self.session
        out = []
        for mob, (who, at) in self.seen.on_us.items():
            foe = view.foes.get(mob)
            if foe is None or foe.on in (0, view.me) or now - at > play.tuning["guard_s"] or foe.barred:
                continue
            if foe.on == view.front and play.role != "tank":
                continue  # where they should be
            if play.role != "tank" and rescuer(view, mob) != view.me:
                continue
            if play.role == "tank" and self._held(foe, now):
                continue
            if foe.far.get(view.me, math.inf) > play.tuning["guard_range"] or play._unhide(mob) is None:
                continue
            track = s.tracker.tracks.get(mob)
            if track is not None and track.follows == view.me:
                continue  # it has turned to the character already and is on its way
            out.append((self._aggro_at.get(mob, 0.0), -at, mob))
        return [mob for *_, mob in sorted(out)]

    def _held(self, foe, now: float) -> bool:
        """Another tank has the monster: it hits that tank, who can bear it, or that one's hate was cast on it just now."""
        view, tuning = self.view, self.play.tuning
        who, at = self.seen.turned.get(foe.object_id, (0, 0.0))
        if who not in (0, view.me) and who in view.allies and now - at < tuning["aggression_every_s"] / 2:
            return True
        holder = view.allies.get(foe.on)
        if holder is None or holder.member.role != "tank":
            return False
        return holder.share >= tuning["relieve_tank_hp"] or view.allies[view.me].share <= holder.share

    def wanted(self, now: float) -> set[int]:
        """The monster the character fights now, back on the radar when it was kept off it."""
        target = self.think(now).object_id
        npc = self.session.npcs.get(target)
        return {target} if target and npc is not None and not npc.dead and self.play._unhide(target) is not None else set()

    def guard(self, now: float) -> bool:
        """The reflex above all: monsters hit others of us. Up, and hate on them (who has it). Whether there is anything to guard."""
        play, s = self.play, self.session
        threats = self.threats(now)
        if not threats:
            return False
        if s.world.sitting:
            s.send(packets.build_request_action_use(0))  # up: the party is attacked
            play._sat_for_leader = False
        waiting = [m for m in threats if now - self._aggro_at.get(m, 0.0) >= play.tuning["aggression_every_s"]]
        skill = self._taunt(waiting, now) if play.role == "tank" and waiting else 0
        if skill:
            self._hate(skill, threats[0], self._around(waiting) if skill == AURA_OF_HATE else [threats[0]], now)
        return True

    def provoke(self, mob: int, now: float, every_s: float) -> bool:
        """Hate on a monster that is on the tank already, so that it stays there; ``True`` when it was cast."""
        entry = self.play._entry(mob)
        if entry is None or now - self._aggro_at.get(mob, 0.0) < every_s \
                or self.session.distance(entry["x"], entry["y"]) > PROVOKES or self._taunt([mob], now) != AGGRESSION:
            return False
        self._hate(AGGRESSION, mob, [mob], now)
        return True

    def _hate(self, skill: int, mob: int, taken: list[int], now: float) -> None:
        play, s = self.play, self.session
        if skill == AGGRESSION:
            s.send(packets.build_action(mob, *s.position))
            s.world.target_id = mob
        s.send(packets.build_use_skill(skill))
        self._aggression_at = now
        self._aggro_at.update({m: now for m in taken})
        name = (play._entry(mob) or {}).get("name")
        play.note = f"aggression on {name}" if skill == AGGRESSION else f"hate on {len(taken)} around"
        log.info("%s on %s", "Aggression" if skill == AGGRESSION else "Aura of Hate",
                 name if skill == AGGRESSION else f"{len(taken)} around")
        s.journal.write({"kind": "reflex", "status": "note", "skill": skill, "target": mob, "taken": len(taken)})

    def hold(self, now: float) -> None:
        """
        The hands on the chosen target: taken when another one or none is selected, struck again when it hits one of us
        and does not turn. Not in the middle of a cast, nor while the hate just cast may still turn it.
        """
        s, world = self.session, self.session.world
        target = self.choice.last.object_id
        self.play.fighter.keeps = target
        if not target or world.sitting or now < world.cast_until or now - self._aggression_at < 0.6:
            return
        foe = self.view.foes.get(target)
        if world.target_id == target:
            self.note_taken(target, now)  # the model had it already
        loose = foe is not None and foe.on not in (0, self.view.me, self.view.front)
        if world.target_id != target:
            if now - self._engaged_at >= AGAIN_S or self.choice.last is not self._engaged_for:
                self._engage(target, now)
        elif loose and now - self._engaged_at > STRIKE_S and now - self._aggression_at > TURNS_S:
            self._engage(target, now)

    def _engage(self, target: int, now: float) -> None:
        self._engaged_at, self._engaged_for = now, self.choice.last
        self.play._engage(target, strike=getattr(self.session.char, "class_id", 0) not in SPELL_CLASSES)

    def note_taken(self, target: int, now: float) -> None:
        """The journal: when the monster came into sight, when a player would have noticed it, when it was taken as the target."""
        if target in self._taken:
            return
        s = self.session
        self._taken = {m for m in self._taken if m in s.npcs and not s.npcs[m].dead} | {target}
        sighted, noticed = (getattr(s, name, {}).get(target) for name in ("sighted", "_noticed"))
        since = self.seen.since.get(target)
        entry = self.play._entry(target)
        s.journal.write({"kind": "taken", "status": "note", "target": target,
                         "why": "pull" if target == self.play.pull else self.choice.last.why,
                         "sighted_at": round(sighted, 2) if sighted else None, "noticed_at": round(noticed, 2) if noticed else None,
                         "joined_at": round(since, 2) if since else None, "taken_at": round(now, 2),
                         "pause_s": round(now - sighted, 2) if sighted else None,
                         "far": round(s.distance(entry["x"], entry["y"])) if entry else None})

    def sleep(self, now: float) -> bool:
        """
        Too many for us and a skill that puts to sleep: on one that is on somebody and nobody's target. ``True`` when it
        was cast. A sleeper is not hit (:meth:`TargetChoice.candidates`).
        """
        view, s = self.view, self.session
        if view is None or now < s.world.cast_until or now - self._slept_at < SLEEP_AGAIN_S:
            return False
        plan = self.plan(view)
        awake = [f for f in view.foes.values() if f.fought and not f.asleep]
        if not plan.control or len(awake) < plan.crowd:
            return False
        skill = next((k for sk in s.char.skills if puts_to_sleep(k := sk.get("id", sk.get("skill_id")))
                      and s.encoder._cooldown_until.get(k, 0.0) <= now and s.char.cur_mp >= mp_cost(k, sk.get("level", 1))), 0)
        if not skill:
            return False
        aims = {a.target for a in view.allies.values()} | {self.choice.last.object_id}
        free = [f for f in awake if f.on and f.object_id not in aims and not f.barred and f.far.get(view.me, math.inf) < 600]
        if not free:
            return False
        worst = max(free, key=lambda f: (view.blow(f, f.on) / max(view.allies[f.on].hp, 1.0) if f.on in view.allies else 0.0,
                                         f.object_id))
        x, y, z = s.position
        s.send(packets.build_action(worst.object_id, x, y, z))
        s.world.target_id = worst.object_id
        s.send(packets.build_use_skill(skill))
        self._slept_at = now
        s.journal.write({"kind": "sleep", "status": "note", "skill": skill, "target": worst.object_id, "foes": len(awake)})
        return True

    def lasts(self, now: float) -> float:
        """Seconds until the fight is over as it stands."""
        self.think(now)
        view = self.view
        us = [a for a, v in view.allies.items() if v.member.role != "healer"]
        return sum(t for f in view.foes.values() if f.fought and (t := view.time_to_kill(f, us)) < math.inf)

    def in_danger(self) -> bool:
        """Somebody of us is low while monsters are on us."""
        view = self.view
        return view is not None and any(f.on for f in view.foes.values()) and any(a.share < DRINKS_AT / 2 for a in view.allies.values())

    def _around(self, mobs: list[int]) -> list[int]:
        """Those of the monsters an aura around the character reaches."""
        return [m for m in mobs if (e := self.play._entry(m)) is not None
                and self.session.distance(e["x"], e["y"]) <= AURA_RANGE]

    def _hates(self) -> dict[int, float]:
        """The character's skills of hate and their MP."""
        return {k: mp_cost(k, sk.get("level", 1)) for sk in self.session.char.skills
                if (k := sk.get("id", sk.get("skill_id"))) in (AGGRESSION, AURA_OF_HATE)}

    def _taunts(self, now: float) -> float | None:
        """In how many seconds the character can turn a monster, ``None``: it has no such skill or no MP for it."""
        if self.play.role != "tank":
            return None
        cool = self.session.encoder._cooldown_until
        ready = [max(cool.get(k, 0.0) - now, 0.0) for k, mp in self._hates().items() if self.session.char.cur_mp >= mp]
        return min(ready) if ready else None

    def _taunt(self, threats: list[int], now: float) -> int:
        """
        The hate to cast for these monsters: Aura of Hate when it costs less than Aggression on each one it reaches,
        0 when there is none to cast now.
        """
        s = self.session
        if now < s.world.cast_until or now - self._aggression_at < 1.0:
            return 0
        cost = self._hates()
        ready = {k for k, mp in cost.items() if s.char.cur_mp >= mp and s.encoder._cooldown_until.get(k, 0.0) <= now}
        around = len(self._around(threats))
        if AURA_OF_HATE in ready and around >= 2 and cost[AURA_OF_HATE] < cost.get(AGGRESSION, math.inf) * around:
            return AURA_OF_HATE
        return AGGRESSION if AGGRESSION in ready else 0

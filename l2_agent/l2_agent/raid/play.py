"""
The trip of a party to one raid boss, for one character of it: to the camp, a look whether the boss is there and free, rest
and buffs, the pull by the tank, guards, boss, loot; and the way back when it goes badly. A part of ``PartyPlay`` that is
asked first in every tick: it walks and waits itself, in the fight it only names the target, the hands stay the same.

Nobody is told anything behind the scenes: each character sees the party window, the monsters and the party chat, and
comes by itself to the same step as the others.
"""

from __future__ import annotations

import logging
import math
import re
import time
from typing import Callable

from l2_actor.executor import drains_mana
from l2_client import packets
from l2_client.packets import GameServerPacket as G

from ..knowledge import Knowledge, Point
from ..tactics.facts.party import PartyProfile, Seat
from .book import Boss, boss as boss_of
from .forecast import RaidForecast
from .permit import CURSE, RaidPermit
from .roles import RaidRoles

log = logging.getLogger(__name__)

#: the camp is so far from the boss; the leader is there within the first more, who follows it within the second
CAMP, LEADS_TO, AT_CAMP = 900.0, 100.0, 500.0
#: the leader waits on the way for who is farther behind, and at the camp until all are this near
BEHIND, TOGETHER = 1200.0, 700.0
#: who is farther than this is not with us (a town)
AWAY = 6000.0
#: before the pull everybody has at least this share of HP and of MP; up from a rest at the second number
RESTED, RESTED_UP = 0.85, 0.97
#: no boss in sight for so long at the camp: it is dead; the party stands ready, and nobody buffs any
#: more, for so long before the tank goes
SEE_S, READY_S = 12.0, 6.0
#: nobody gets the party ready within this long: home
PATIENCE_S = 600.0
#: the others hold their blows until the boss is on the tank, at most so long
HOLD_FIRE_S, HOLD_FIRE_MOST_S = 3.0, 10.0
#: the tank renews its hate on the boss this often
TAUNT_EVERY_S = 8.0
#: with the boss on it the tank drinks a potion below this share of its HP
POTION_HP = 0.85
#: a stance is switched off at most this often (the answer takes a moment, a second use would switch it on)
STANCES_EVERY_S = 5.0
#: a boss with less HP than this is finished whatever happens
FINISH = 0.05
#: a healer without MP: below this share; the tank is lost without heals below that share of its HP
DRY, LOW = 0.06, 0.45
#: the healers of a fight that is going to be lost have on average less than this share of MP, after at least so long, and by
#: the pace so far the boss lasts so many times longer than their MP (the trials of 2026-12-31: 40 % after a minute and 15 %
#: after two in the lost one, never under 57 % in the won one)
SHORT, SHORT_S, SHORT_TIMES = 0.35, 40.0, 4.0
#: away from the boss so far on a retreat; nothing hits us for so long: it is over
BACK, QUIET_S = 3000.0, 8.0
#: the party begins so many times at the most, with this share of those who came
TRIES, ENOUGH = 2, 0.75
#: ... and again only when the boss was below this share of its HP
HALF = 0.5
#: what a boss left alone gets back of its HP a second (Princess Molrang: 18 HP every 3 s of 101,000), on the safe side
HEALS_ITSELF = 1e-4
#: a member away for so long is no longer waited for
ABSENT_S = 120.0
#: on a retreat the tank keeps the boss on itself for at most so long, down to this share of its HP, while another one of us
#: is this near: the boss is faster than we are and does not let go
COVER_S, COVER_HP, COVERS = 30.0, 0.2, 2500.0
#: this far from the boss with nothing on it a character reads its Scroll of Escape, which takes at most so long
READS_FAR, READS_S = 900.0, 22.0
#: the fallen are waited for so long
REGROUP_S = 300.0
#: the loot is looked for at most so long, and at least so long (it falls a moment after the death)
LOOT_S, LOOT_LEAST_S = 45.0, 5.0
#: nobody fights the boss any more after this long
LEFT_S = 20.0
#: a word in the party chat counts this long
WORD_S = 20.0
RETREAT = re.compile(r"\b(відходимо|відступаємо|тікаємо|тікайте)\b", re.I)
OFF = re.compile(r"^\s*відбій\b", re.I)
GO = re.compile(r"^\s*йдемо на\b", re.I)
WORDS = {
    "go": "йдемо на {boss}, тримаємось разом", "ready": "стаємо тут: реген, баф, тоді {boss}", "pull": "тягну {boss}",
    "retreat": "відходимо!", "regroup": "збираємось тут, піднімаємо своїх", "absent": "відбій, {boss} нема",
    "taken": "відбій, {boss} вже б'ють інші", "weak": "відбій, {boss} нам не по силах", "curse": "відбій, ми завеликі для {boss}",
    "beaten": "відбій, цього разу не вийшло", "late": "відбій, не зібрались", "killed": "є! {boss} готовий",
}


class RaidPlay:
    """What the character does on a trip to a raid boss."""

    def __init__(self, play, boss: Boss):
        self.play = play
        self.session = play.session
        self.boss = boss
        self.roles = RaidRoles(self)
        self.permit = RaidPermit.of(play.session)
        self.phase, self.since = "go", time.time()
        self.why = ""
        self.note = ""
        #: the boss as an object in sight, 0: not seen yet
        self.oid = 0
        self.tries = 0
        #: a place far from the boss on the way we came
        self.back: Point | None = None
        self.party = 0
        self._began = self._ticked = time.time()
        self._fought_s = 0.0
        self._fight_at = self._boss_hit_at = self._hit_at = self._ready_since = 0.0
        #: when a healer of the party last cast something on one of us
        self._buffed_at = 0.0
        self._hp_left = 1.0
        self._heard_at = time.time()
        self._fallen: set[int] = set()
        self.deaths = 0
        self._said: set[tuple] = set()
        #: the HP of the boss was seen, not only taken for whole
        self._hp_told = False
        self._hp_at = 0.0
        #: member -> since when it is not with us
        self._gone: dict[int, float] = {}
        #: the leader called it off while we ran
        self._called_off = False
        #: what the healers had when the fight began, and the boss
        self._mp_then, self._hp_then = 0.0, 1.0
        #: the teleports it had when it ran from the boss: one more, and it is in a town
        self._teleports = 0
        #: since when it reads a Scroll of Escape; when it last began to
        self._reading = 0.0
        self._read_at = 0.0
        self._stances_at = 0.0

    @classmethod
    def of(cls, play, npc_id: int) -> RaidPlay | None:
        """The trip of the session to this boss: a new play of the party goes on with it."""
        boss = boss_of(npc_id)
        if boss is None:
            log.warning("No raid boss %s in the book", npc_id)
            return None
        old = getattr(play.session, "raid", None)
        if old is not None and type(old).__name__ == cls.__name__ and old.boss.npc_id == npc_id and old.on:
            old.__class__ = cls  # a hot reload
            old.play = play
            return old
        play.session.raid = trip = cls(play, boss)
        return trip

    @property
    def on(self) -> bool:
        return self.phase != "over"

    @property
    def fights(self) -> bool:
        return self.phase == "fight"

    @property
    def holds(self) -> bool:
        """The character is the one who keeps the boss on itself now."""
        if self.phase == "retreat":
            return self._covers(self._ticked)
        return self.fights and self.roles.main_tank() == self.session.char.object_id

    #: no other monsters are looked for on the way (a trip through the Rift asks for them room by room)
    hunts = False

    def shuns(self, entry: dict) -> bool:
        """Whether a monster is never to be hit."""
        return False

    def behind(self, spot) -> bool:
        """Whether no way leads to a place."""
        return False

    @property
    def leads(self) -> bool:
        return self.play.way == "lead"

    def listen(self, body: bytes, now: float) -> None:
        """Session listener: the healers at their buffs."""
        if body[0] == G.MAGIC_SKILL_USE and self.phase == "ready":
            cast = packets.parse_magic_skill_use(body)
            if cast and cast["caster_id"] in self.roles.healers() and cast["target_id"] in self.roles.everyone():
                self._buffed_at = now

    # -- what is seen -----------------------------------------------------------------------------------------------

    def _entries(self) -> dict[int, dict]:
        world = self.session.world
        return {**world._ignored_entries, **world.char.radar.entries}

    def _alive(self, oid: int) -> bool:
        npc = self.session.npcs.get(oid)
        return npc is not None and not npc.dead

    def _look(self, now: float) -> dict[int, dict]:
        """Finds the boss; the living guards in sight."""
        guards = {}
        for oid, e in self._entries().items():
            if e.get("npc_id") == self.boss.npc_id:
                if self._alive(oid):
                    self.oid = oid
                    if e.get("max_hp"):
                        self._hp_left, self._hp_told = e.get("cur_hp", e["max_hp"]) / e["max_hp"], True
                        self._hp_at = now
            elif e.get("npc_id") in self.boss.ids and self._alive(oid):
                guards[oid] = e
        seen = self.play.fight.seen
        if self.oid and (self.oid in seen.hit or self.oid in seen.on_us):
            self._boss_hit_at = now
        if any(m in guards or m == self.oid for m in seen.on_us):
            self._hit_at = now
        living = self.roles.alive()
        fallen = set(self.roles.everyone()) - set(living)
        self.deaths += len(fallen - self._fallen)
        self._fallen = fallen
        far = self._distances()
        self._gone = {o: self._gone.get(o, now) for o, d in far.items() if d is None or d > 2 * AT_CAMP}
        return guards

    def _strangers(self) -> dict[int, dict]:
        """The monsters on one of us that are not the boss's."""
        entries = self._entries()
        return {m: entries[m] for m in self.play.fight.seen.on_us
                if m in entries and self._alive(m) and entries[m].get("npc_id") not in self.boss.ids}

    def spot(self) -> Point:
        """Where the boss is, as far as known."""
        e = self._entries().get(self.oid)
        return Point(int(e["x"]), int(e["y"]), int(e.get("z", self.boss.spot.z))) if e else self.boss.spot

    def _far(self, spot: Point | None = None) -> float:
        spot = spot or self.spot()
        return self.session.distance(spot.x, spot.y)

    def _distances(self) -> dict[int, float | None]:
        """
        Member -> how far it is now, ``None``: not known. Who walks is where it has come to, not where it goes: on the way
        all go to one place ahead, and the leader waited for good for those beside it (2026-12-31).
        """
        now = time.time()
        at = {o: self.session.tracker.walker(o, now) or self.play.where(o) for o in self.play.members()}
        return {o: self.session.distance(p[0], p[1]) if p is not None else None for o, p in at.items()}

    def _others_far(self) -> list[float]:
        """How far the living members are, those in a town left out."""
        alive = self.roles.alive()
        return [d for o, d in self._distances().items() if o in alive and d is not None and d <= AWAY]

    def _left_out(self, now: float) -> set[int]:
        """
        Who has been away from the camp for too long: the others go without, if they are enough (2026-12-31: one stuck far
        off, eight waited ten minutes among monsters).
        """
        if self.phase != "ready":
            return set()
        out = {o for o, since in self._gone.items() if now - max(since, self.since) > ABSENT_S}
        return out if len(self.roles.everyone()) - len(out) >= ENOUGH * self.party else set()

    def _boss_on(self) -> int:
        return self.play.fight.seen.on_us.get(self.oid, (0, 0.0))[0]

    def _heard(self, now: float) -> str:
        """``retreat``, ``off`` or ``go``: a member said so just now (the last two are for the leader to say)."""
        names = {(m.get("name") or "").lower() for m in self.play.members().values()}
        word = ""
        for line in list(getattr(self.session, "chat", ())):
            if line["time"] <= self._heard_at or line["own"] or line["channel"] != "party":
                continue
            self._heard_at = line["time"]
            who, text = (line.get("name") or "").lower(), str(line["text"])
            if who not in names or now - line["time"] > WORD_S:
                continue
            if RETREAT.search(text):
                word = word or "retreat"
            elif OFF.search(text) and who == (self.play.leader or "").lower():
                word = "off"
            elif GO.search(text) and who == (self.play.leader or "").lower():
                word = word or "go"
        return word

    # -- the steps --------------------------------------------------------------------------------------------------

    def tick(self, now: float, stop: Callable[[], bool] = lambda: False) -> bool:
        """``True``: this tick is spent; ``False``: the party play goes on, with what is set here."""
        if not self.on or self.play.in_rooms:
            return False
        guards = self._look(now)
        heard = self._heard(now)
        gap, self._ticked = now - self._ticked, now
        if gap > REGROUP_S:
            self._over("late", now)  # it lay dead for so long: the others have given up
            return False
        self.party = max(self.party, len(self.roles.everyone()))
        if heard == "off" and self.phase == "retreat":
            self._called_off = True  # away from here first
        elif heard == "off":
            self._over("called off", now, say=False)
            return False
        if self.phase in ("fight", "retreat") and getattr(self.session.npcs.get(self.oid), "dead", False):
            self._killed(now)
        done = getattr(self, f"_{self.phase}")(now, stop, guards, heard)
        if self.phase != "over":
            self.play.pull = 0
        return done

    def _to(self, phase: str, now: float, **more) -> None:
        log.info("Raid of %s: %s after %.0f s", self.boss.name, phase, now - self.since)
        self.session.journal.write({"kind": "raid", "status": "note", "boss": self.boss.npc_id, "phase": phase,
                                    "after_s": round(now - self.since, 1), "hp_left": round(self._hp_left, 3), **more})
        self.phase, self.since = phase, now
        self._ready_since = 0.0

    def _say(self, word: str) -> None:
        """Once in each try."""
        if self.play.say is not None and self.play.members() and (word, self.tries) not in self._said:
            self._said.add((word, self.tries))
            self.play.say(WORDS[word].format(boss=self.boss.name))

    def _over(self, why: str, now: float, say: bool = True) -> None:
        self.permit.end()
        self.play._focus = (0, 0.0)
        self.why, self.note = why, f"raid over: {why}"
        if say and self.leads and why in WORDS:
            self._say(why)
        self._to("over", now, why=why, tries=self.tries, deaths=self.deaths, fight_s=round(self._fought_s, 1),
                 trip_s=round(now - self._began), party=self.party)

    def _engaged(self, now: float, guards: dict[int, dict]) -> bool:
        seen = self.play.fight.seen
        return any(m in seen.hit or m in seen.on_us for m in (self.oid, *guards) if m)

    def _fight_begins(self, now: float) -> bool:
        if not self.permit.give(self.boss, now):
            self._over("curse", now)
            return False
        self._fight_at = self._boss_hit_at = now
        self._mp_then, self._hp_then = 0.0, self._hp_left
        self._to("fight", now, tries=self.tries)
        return True

    def _go(self, now: float, stop, guards, heard) -> bool:
        """On the way: the leader goes ahead and waits for those behind, the others follow it as ever."""
        if self._engaged(now, guards):
            return self._fight_begins(now) and self._fight(now, stop, guards, heard)
        far = self._far()
        if self.back is None and far <= BACK * 1.2 or far > BACK:
            self.back = Point(*map(int, self.session.position))
        if far <= CAMP + (LEADS_TO if self.leads else AT_CAMP):
            self._halt(now)
            self._to("ready", now)
            return self._ready(now, stop, guards, heard)
        if not self.leads:
            return False
        if max((m.get("level") or 0 for m in self.roles.everyone().values()), default=0) > self.boss.level + CURSE:
            self._over("curse", now)
            return False
        if not self._weighs(now):
            return False
        self._say("go")
        if self.play._in_fight(now) or self.play.fighter.attackers(now) or self._fallen:
            return False
        if max(self._others_far(), default=0.0) > BEHIND:
            self.note = "waits for those behind"
            self._halt(now)
            return False
        self._stand()
        self.note = f"leads to {self.boss.name} ({far:.0f})"
        self.play.note = self.note
        self.play.nav.move_to(self.spot(), arrive=CAMP, timeout=6.0, interrupt=lambda: stop() or bool(
            self.play.fighter.attackers()) or max(self._others_far(), default=0.0) > BEHIND)
        return True

    def _ready(self, now: float, stop, guards, heard) -> bool:
        """At the camp: is it there, is it free, can we take it; rest and buffs; then the tank goes."""
        if self._engaged(now, guards):
            return self._fight_begins(now) and self._fight(now, stop, guards, heard)
        if self._far() > CAMP + 2 * AT_CAMP and not (self.oid and self._alive(self.oid)):
            self._to("go", now)
            return False
        self.note = f"prepares for {self.boss.name}"
        if not (self.oid and self._alive(self.oid)):
            if now - self.since > SEE_S:
                self._over("absent", now)
            return False
        if self.play.strangers.began(self.oid, now):
            self._over("taken", now)
            return False
        if self.leads:
            if not self._weighs(now):
                return False
            self._say("ready")
        if now - self.since > PATIENCE_S:
            self._over("late", now)
            return False
        if not self._all_ready(now):
            self._ready_since = 0.0
            return False
        self._ready_since = self._ready_since or now
        if self.roles.main_tank() != self.session.char.object_id or now - max(self._ready_since, self._buffed_at) < READY_S \
                or not self.play.preparation.ready(now):
            return False
        self._stand()
        if self.session.world.sitting or not self._fight_begins(now):
            return False
        self._say("pull")
        self.play._engage(self.oid)
        return True

    def _weighs(self, now: float) -> bool:
        """The leader's look whether those who are there can take the boss: once a try, and again without who stayed away."""
        key = ("weighed", self.tries, frozenset(self._left_out(now)))
        if key in self._said:
            return True
        self._said.add(key)
        cast = self.forecast()
        self.session.journal.write({"kind": "raid_forecast", "status": "note", "boss": self.boss.npc_id, "fits": cast.fits,
                                    "fight_s": round(min(cast.fight_s, 1e6)), "strain": round(min(cast.strain, 99.0), 2),
                                    "party": len(self.roles.alive()) - len(key[2]), "strangers": self.strangers()})
        if not cast.fits:
            self._over("weak", now)
        return cast.fits

    def _all_ready(self, now: float) -> bool:
        """Everybody alive, here and rested, and no other fight; without those who stay away."""
        share = lambda m, what: m.get(f"cur_{what}", 1) / m[f"max_{what}"] if m.get(f"max_{what}") else 1.0
        out = self._left_out(now)
        us = {o: m for o, m in self.roles.everyone().items() if o not in out}
        near = [d for o, d in self._distances().items() if o in us and d is not None and d <= AWAY]
        return not self._fallen - out and len(near) == len(us) - 1 and max(near, default=0.0) <= TOGETHER * 1.5 \
            and all(min(share(m, "hp"), share(m, "mp")) >= RESTED for m in us.values()) \
            and not self.play._in_fight(now) and not self.play.fighter.attackers(now)

    def _fight(self, now: float, stop, guards, heard) -> bool:
        play, me = self.play, self.session.char.object_id
        self.permit.give(self.boss, now)
        why = "told" if heard == "retreat" else self._lost(now)
        if why:
            self._retreats(why, now)
            return self._retreat(now, stop, guards, heard)
        if now - max(self._boss_hit_at, self._hit_at, self._fight_at) > LEFT_S:
            self._leave_fight(now)  # it let go of us and we of it
            self._to("regroup", now, why="let go")
            return False
        main = self.roles.main_tank()
        self.note = f"fights {self.boss.name}"
        self._stand()
        if me != main and not play.fighter.attackers(now):
            waited = now - self._fight_at
            if waited < HOLD_FIRE_S or waited < HOLD_FIRE_MOST_S and self._boss_on() != main:
                play._focus = (0, 0.0)
                if play.role == "healer":
                    return False
                play.note = "holds its blows until the tank has it"
                return True
        self._stances_off(now)
        near = {o: g for o, g in guards.items() if self._far(Point(int(g["x"]), int(g["y"]), 0)) < 2 * CAMP}
        target = self.roles.target(self.oid, near, self._strangers())
        if target and play.role != "healer" and self._alive(target):
            play._unhide(target)
            if play._focus[0] != target:
                play.fight._dirty = True
            play._focus = (target, now + 3.0)
        if me == main and self._boss_on() in (0, me) and not play.fight.threats(now):
            play.fight.provoke(self.oid, now, TAUNT_EVERY_S)
        return False

    def _stances_off(self, now: float) -> None:
        """An archer's shots cost MP: in a long fight the stances that eat it as well go off."""
        s, approach = self.session, self.play.fighter.approach
        if approach.melee or approach.spells or now - self._stances_at < STANCES_EVERY_S:
            return
        for b in getattr(s.char, "buffs", None) or ():
            if drains_mana(b.get("skill_id") or 0):
                self._stances_at = now
                s.send(packets.build_use_skill(b["skill_id"]))  # used again: off

    def _lost(self, now: float) -> str:
        """Why the fight is to be broken off, "": it is not."""
        if self._hp_left < FINISH and self.oid:
            return ""
        us, alive = self.roles.everyone(), self.roles.alive()
        if len(alive) * 2 <= len(us) and len(us) > 1:
            return "half are down"
        main = self.roles.main_tank()
        had_tank = any(self.roles.role(o, m) == "tank" for o, m in us.items())
        if had_tank and not self.roles.tanks():
            return "no tank"
        if not any(self.roles.role(o, m) == "healer" for o, m in us.items()):
            return ""
        wet = [o for o in self.roles.healers() if not us[o].get("max_mp") or us[o].get("cur_mp", 1) / us[o]["max_mp"] > DRY]
        tank = us.get(main, {})
        if not wet and tank.get("max_hp") and tank["cur_hp"] / tank["max_hp"] < LOW:
            return "no heals"
        return "no mp" if self._short(now) else ""

    def _short(self, now: float) -> bool:
        """The MP of the healers ends long before the boss does: better to go while the tank is whole."""
        us, spent = self.roles.everyone(), now - self._fight_at
        shares = [us[o].get("cur_mp", 0) / us[o]["max_mp"] for o in self.roles.healers() if us[o].get("max_mp")]
        if not shares or not self._hp_told:
            return False
        mean = sum(shares) / len(shares)
        self._mp_then = max(self._mp_then, mean) if spent < 5.0 else self._mp_then
        if spent < SHORT_S or mean >= SHORT or mean >= self._mp_then:
            return False
        lasts = mean / (self._mp_then - mean) * spent
        needs = self._hp_left / max(self._hp_then - self._hp_left, 1e-3) * spent
        return needs > SHORT_TIMES * lasts

    def _leave_fight(self, now: float) -> None:
        self._fought_s += now - self._fight_at
        self.permit.end()
        self.play._focus = (0, 0.0)
        self.tries += 1

    def _retreats(self, why: str, now: float) -> None:
        if why != "told":
            self._say("retreat")
        self._leave_fight(now)
        self._hit_at, self._teleports = now, self.session.world.teleports
        self._to("retreat", now, why=why, living=len(self.roles.alive()))

    def _retreat(self, now: float, stop, guards, heard) -> bool:
        """Back along the way we came until nothing follows, or to the town: there we gather as well."""
        if self.session.world.teleports > self._teleports:
            self.permit.end()
            self._to("regroup", now, why="in town")
            return False
        far = self._far()
        chased = any(e.get("npc_id") in self.boss.ids for e in self.play.fighter.attackers(now))
        if chased:
            self._hit_at = now
        goal = self._back()
        there = self.session.distance(goal.x, goal.y) < 300.0
        if self._covers(now):
            self.permit.give(self.boss, now)
            self._stand()
            self.play._focus = (self.oid, now + 3.0)
            self.play.fight.provoke(self.oid, now, TAUNT_EVERY_S)
            self.note = "holds the boss while the others get away"
            return False
        self.permit.end()
        if self._reads_escape(now):
            self.play.note = self.note = "reads a Scroll of Escape"
            return True
        if (there or far > BACK * 0.8) and now - self._hit_at > QUIET_S:
            self._to("regroup", now)
            return False
        self._stand()
        self.session.world.target_id = 0
        self.play.note = self.note = "retreats"
        if there:
            return not chased  # what still hits us is run from as from any raid (Fighter.leave_raid)
        before = self.session.position
        self.play.nav.move_to(goal, arrive=150.0, timeout=5.0, interrupt=stop)
        return self.session.distance(before[0], before[1]) > 50.0  # no way there: off by the common rule

    def _covers(self, now: float) -> bool:
        """The tank stays with the boss for the others' sake."""
        char, spot = self.session.char, self.spot()
        if self.roles.tanks()[:1] != [char.object_id]:
            return False
        if now - self.since > COVER_S or not (self.oid and self._alive(self.oid)) or char.cur_hp < COVER_HP * (char.max_hp or 1):
            return False
        alive = self.roles.alive()
        near = (self.play.where(o) for o in self.play.members() if o in alive)
        return any(at is not None and spot.distance(at[0], at[1]) < COVERS for at in near)

    def _reads_escape(self, now: float) -> bool:
        """Reading a Scroll of Escape, where nothing is on the character: ``True`` while it reads."""
        from ..travel import SCROLL_OF_ESCAPE  # noqa: PLC0415 (it imports the fighter)

        s, began = self.session, self._reading
        if began and now - began < READS_S and s.cast_broken_at <= began and not self.play.fighter.attackers(now):
            return True
        self._reading = 0.0
        scroll = next(iter(s.items_of(SCROLL_OF_ESCAPE)), None)
        if scroll is None or self._far() < READS_FAR or self.play.fighter.attackers(now) or now - self._read_at < READS_S:
            return False
        self._stand()
        self._halt(now)
        s.idle(0.6)  # it is not read on the run
        s.send(packets.build_use_item(scroll["object_id"]))
        self._reading = self._read_at = now
        return True

    def _back(self) -> Point:
        if self.back is not None and self.back.distance(self.boss.spot.x, self.boss.spot.y) > BACK / 2:
            return self.back
        (x, y, z), spot = self.session.position, self.spot()
        away = math.atan2(y - spot.y, x - spot.x)
        return Point(int(spot.x + BACK * math.cos(away)), int(spot.y + BACK * math.sin(away)), int(z))

    def _regroup(self, now: float, stop, guards, heard) -> bool:
        """The healers raise the fallen, all rest; the leader says whether there is another try."""
        if self._engaged(now, guards) and now - self.since > QUIET_S:
            if any(e.get("npc_id") in self.boss.ids for e in self.play.fighter.attackers(now)):
                self._hit_at = now
                self._teleports = self.session.world.teleports
                self._to("retreat", now, why="followed")
                return False
        if self._called_off:
            self._over("called off", now, say=False)
            return False
        self.note = "gathers after the retreat"
        if not self.leads:
            if heard == "go" or not self._fallen and self._far() < BACK * 0.6:
                self._to("go", now)  # the leader goes again
            elif now - self.since > PATIENCE_S:
                self._over("late", now)  # it lies there still, or went to a town
            return False
        if self._hp_told and self._hp_left > HALF:
            self._over("beaten", now)  # the same again would end the same
            return False
        self._say("regroup")
        goal = self._back()
        if self.session.distance(goal.x, goal.y) > 600.0 and not self.play.fighter.attackers(now) and self._far() < BACK * 0.8:
            self._stand()  # raised where it fell: to the others
            self.play.note = "goes back to the others"
            self.play.nav.move_to(goal, arrive=200.0, timeout=5.0, interrupt=stop)
            return True
        here = len(self._others_far()) + 1
        whole = not self._fallen and here >= len(self.roles.everyone())
        if not whole and now - self.since < REGROUP_S:
            return False
        if self.tries >= TRIES or here < ENOUGH * self.party:
            self._over("beaten", now)
        elif self._all_ready(now):
            self._to("go", now)
        elif now - self.since > PATIENCE_S:
            self._over("late", now)
        return False

    def _killed(self, now: float) -> None:
        self._fought_s += now - self._fight_at if self.phase == "fight" else 0.0
        self.permit.end()
        self.play._focus = (0, 0.0)
        self._hp_left = 0.0
        self._to("loot", now, fight_s=round(self._fought_s, 1), deaths=self.deaths)
        if self.leads:
            self._say("killed")

    def _loot(self, now: float, stop, guards, heard) -> bool:
        """What the boss dropped is the party's, whoever hit it last: each takes what lies near."""
        left = [i for i in self.session.world.pending_loot if i.get("dropper_id") == self.oid]
        for item in left:
            item["mine"] = True
        self.note = "takes the drop"
        if now - self.since > LOOT_S or not left and now - self.since > LOOT_LEAST_S:
            self._over("killed", now, say=False)
        return False

    # -- for the party play ------------------------------------------------------------------------------------------

    @property
    def recovers(self) -> bool:
        """All get whole now, for the next step: the healers too, once the buffs are given."""
        return self.phase in ("ready", "regroup")

    @property
    def stays(self) -> bool:
        """The leader lies near the boss, or we are in a town and it is not: nobody but who raises it goes there."""
        if self.phase not in ("retreat", "regroup") or self.leads:
            return False
        leader = self.play.member_id(self.play.leader)
        return leader in self._fallen or (self._distances().get(leader) or 0.0) > AWAY

    def rests(self, fighting: bool) -> tuple[float, float, float]:
        """Below which share of MP and HP the character sits down, and gets up again."""
        if self.recovers and not fighting:
            return RESTED + 0.05, RESTED + 0.05, RESTED_UP
        if self.phase == "go" and not fighting:
            return 0.4, 0.5, 0.8
        return 0.0, 0.0, 0.0

    def may_raise(self, spot) -> bool:
        """Whether a fallen one can be raised where it lies: not beside a living boss that attacks whoever comes near."""
        if self.phase == "retreat" or self.phase in ("over", "regroup") and self.session.distance(spot[0], spot[1]) > AWAY:
            return False  # not on foot from the town back to the boss
        if self.phase == "fight" or not (self.oid and self._alive(self.oid)):
            return True
        at = self.spot()
        aggro = self.boss.kind.aggro
        return not aggro or at.distance(spot[0], spot[1]) > aggro + 200.0

    def forecast(self) -> RaidForecast:
        """The fight of those who are here, by what the party window tells and what lives around the boss."""
        out = self._left_out(time.time())
        seats = [Seat(m.get("class_id") or 0, m.get("level") or 1, o, "", m.get("max_hp") or 0.0, m.get("max_mp") or 0.0)
                 for o, m in self.roles.alive().items() if o not in out]
        left = 1.0
        if self.tries and self._hp_told:  # another try: what the last one took off is gone but for what grew back
            left = min(self._hp_left + (time.time() - self._hp_at) * HEALS_ITSELF, 1.0)
        return RaidForecast.of(PartyProfile.of(seats), self.boss, strangers=self.strangers(), left=left)

    def strangers(self) -> int:
        """How many other monsters that attack on sight live around the boss."""
        at, geomap = self.boss.spot, self.play.nav.geomap
        ground = geomap.height_near(at.x, at.y, at.z) if geomap is not None else None  # a boss's own height may be off
        spot = Point(at.x, at.y, int(at.z if ground is None else ground))
        return (Knowledge.shared().fierce_at([spot], self.boss.level) or [0])[0]

    def _halt(self, now: float) -> None:
        """
        Stops where it is: a walk that is over for us goes on at the server to where it was sent (trial of 2026-12-31: the
        party camped at 250 from the boss).
        """
        s = self.session
        if s.motion is not None and not s.motion.arrived(now):
            s.send(packets.build_move_to_location(*s.position, *s.position))

    def _stand(self) -> None:
        s = self.session
        if s.world.sitting:
            s.send(packets.build_request_action_use(0))
            s.wait_until(lambda: not s.world.sitting, 2.0)

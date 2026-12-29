"""
What to do next in a catacomb or necropolis: hit, rest, wait for the monsters, go to another room, leave - or take a
fight that goes badly out into the corridor.

One keeper for a character, the same whether it hunts alone (:class:`..hunting.Hunter`) or plays with a party
(:class:`..mind.party_play.PartyPlay`); it takes nobody for granted, neither a healer nor a tank. The one who leads asks
:meth:`RoomKeeper.decide`; the others follow and hear the word to withdraw. Which skill to use stays with the combat model.

A room is ours while we clear it; one with strangers in it (:mod:`watch`) is not entered, and when strangers come into
ours we stay and leave their monsters alone. What attacks us is always fought.
"""

from __future__ import annotations

import logging
import math
import re
import time
from dataclasses import dataclass, field, replace

from l2_client import packets
from l2_client.packets import GameServerPacket as G
from l2_client.tools.data import npc_data

from ..knowledge import Point
from ..roles import role_of, roots_caster
from ..servitors import owners
from ..sight.verdict import CANDIDATE, Verdicts
from ..talk.phrases import ASKS_ON, BEGIN, WAITS
from .comfort import JOINS_AGGRESSIVE, JOINS_KIND, Comfort, Fight, Forecast, Member, Verdict
from .map import FAR, NEAR, SEES, Room, RoomMap
from .table import mob as kind_of
from .shots import ShotWatch
from .watch import RoomWatch

log = logging.getLogger(__name__)

#: a monster that hit one of us, or was hit by one, is in the fight for this long; so long without one ends a fight
FIGHTS_S, OVER_S = 8.0, 5.0
#: a member farther than this went to a town; one farther than this is behind: nothing new is begun without it
AWAY, TOGETHER = 4000.0, 900.0
#: one that fell and went to a town is waited for so long; one that lies there holds up the next monster so long
RETURNS_S, LIES_S = 300.0, 300.0
#: a rest somebody asked for is over after this long at the latest; a member that struck nothing in so many fights stands by
ASKED_REST_S, STANDS_BY = 480.0, 2
#: ... and after so long the one who leads goes back for it
BEHIND_S = 8.0
#: a new monster with at least this share of HP of each; a rest once begun goes on until this one
MATE_HP, RESTED_HP = 0.5, 0.9
#: ... for a comfortable room until its next fight leaves this much more than the least, and not below this share
RESTED_OVER, RESTED_LEAST = 0.15, 0.7
#: who lives on its MP is ready with this share of it, and rested with this one
MIND_MP, RESTED_MP = 0.25, 0.7
#: one that leads and stands this long among monsters, or where there are none, is asked whether we go on; it leads again
#: when it walks farther from us than this
STANDS_S, IDLES_S, LEFT = 6.0, 30.0, 700.0
#: no answer and no step for this long: who asked begins; the next in line asks when the one before it does not for so long
ANSWER_S, NEXT_S = 30.0, 30.0
#: a question that was not said (the chat is slow) is asked again after so long; one answer to several questions this close
ASK_AGAIN_S, ANSWERED_S = 20.0, 10.0
#: whose HP the party waits for, when the rest begins and as an answer; the same answer again only after so long
HURT, HURT_STILL, NAMED_AGAIN_S = "чекаю, поки в {} буде HP", "ще чекаю, поки в {} буде HP", 90.0
#: "we wait" of who leads holds for so long, each next time in the same place twice as long, up to this
WAIT_SAID_S, WAIT_SAID_MOST_S = 120.0, 1200.0
#: monsters of a room are seen from this far of its middle
IN_SIGHT = 1500.0
#: an empty room is looked at for so long before it is called empty
LOOKS_S = 2.0
#: from the word that we go on until we go: time to object (seconds)
NOTICE_S = 10.0
#: choosing a room again at most this often, and when one goes to it; a room without a way to it, one we were beaten in (seconds)
CHOOSE_S, UNDER_WAY_S, NO_WAY_S, BEATEN_S = 5.0, 90.0, 300.0, 1200.0
#: on the way to a room it is ours from this far of the nearest monster of it: out of their sight still, so that the plan
#: and the dances are made before the first of them comes
BEFORE = 700.0
#: a room the tactics know no way to begin in is left alone for so long, twice as long each time, up to this (seconds)
REFUSED_S, REFUSED_MOST_S = 120.0, 1200.0
#: a member in a room farther from us than this and nearer to its monsters has gone in ahead
AHEAD = 200.0
#: back to our room to look for its monsters at most this often (seconds)
RETURNS_S = 60.0
#: another room must be this much better than staying
BETTER = 1.3
#: a room is compared by what a stay of this long gives; ours is given up when nothing is back this long after it should
STAY_S, OVERDUE_S = 1200.0, 60.0
#: a withdrawal lasts at most this long, the next one not before this long, the last one waits so long for the others
RETREAT_S, RETREAT_AGAIN_S, COVER_S = 25.0, 40.0, 3.0
#: two monsters on a member this far from all the others: it runs to them, again only after so long
CUT_OFF, CUT_OFF_AGAIN_S = 500.0, 10.0
#: one of us that set off so lately counts as near where it stood
SET_OFF_S = 2.0
#: nobody withdraws with more HP than this
RUNS_FROM = 0.85
#: a retreat must save at least this share of HP; the monsters behind a runner hit it this much of the time (estimate)
SAVES, CHASED = 0.08, 0.6
#: a flight goes at most this far at once, must leave this share of HP when others fight on; a runner turns round to fight
#: from this share on
FLIGHT, GETS_OUT, TURNS_AT = 3000.0, 0.15, 0.5
#: ... begun so many seconds before it would be too late (the estimate is made once a second and a blow may be a crit)
LAST_MOMENT_S = 3.0
#: ... and goes at least this far: out of the reach of spells; alone, where nobody takes the monsters off, farther
FLIGHT_LEAST, FLIGHT_ALONE = 600.0, 1500.0
#: who runs from a fight gets no farther than this from the others; who goes after it is with it at this distance
LEASH, WITH_IT = 700.0, 250.0
#: the way we came is remembered in steps of this length, so many of them
TRAIL_STEP, TRAIL = 150.0, 60
#: potions: item -> HP a second (skills 2037, 2032, 2031), for 15 s, one in ten
POTIONS, POTION_EVERY_S = {1539: 50.0, 1061: 24.0, 1060: 8.0}, 12.0
#: a monster this many levels below gives little
LOW_LEVEL = 8
#: so many of us near one another are a party that needs a room of at least so many monsters
PARTY, PARTY_ROOM = 3, 6
RUN = 120.0
#: the executor's thresholds of a rest
RESTS = ("rest_mp", "rest_mp_caster", "rest_hp", "rest_hp_dagger", "rest_until")

WITHDRAW = re.compile(r"^(?!я\b).*\b(виходимо|відходимо|відступаємо|тікаємо|тікай|назад у коридор|в коридор)\b")
#: order -> what the party reads
#: a word of the party to stay in the room where the one who says it stands, until a word to go on or to follow
KEEP = re.compile(r"\b(ц(я|ю|ій|ієї) кімнат\w*|(будемо|стоїмо|стаємо|лишаємо?сь?|залишаємо?ся?|качаємо?ся?|фармимо?) тут"
                  r"|тут (будемо|стоїмо|стаємо|лишаємо?сь?|залишаємо?ся?|качаємо?ся?|фармимо?))\b")
NOT_KEEP = re.compile(r"\?|\bне\b")
#: ... an answer: who agrees may stand elsewhere than the one who named the room
AGREES = re.compile(r"^\s*(ок|ага|добре|домовились|так)\b")
MOVE_ON = re.compile(r"\b(за мною|(го|пішли|йдемо?|ходімо?) далі|наступн\w+ кімнат\w*|інш\w+ кімнат\w*)\b")
WORDS = {"keep": "ок, тримаємо цю кімнату", "retreat": "виходимо в коридор", "go": "йдемо далі", "rest": "відпочинемо в коридорі", "leave": "тут заважко, йдемо звідси",
         "ask": "йдемо?", "wait": "чекаємо поки", "begin": "так, починайте"}


@dataclass(frozen=True)
class Order:
    """What to do now: ``hit``, ``rest``, ``wait``, ``go``, ``leave``, ``retreat`` or ``stand``."""

    kind: str
    why: str = ""
    mob: int = 0
    spot: Point | None = None
    room: int = 0


@dataclass
class Mate:
    """One of us as seen now."""

    member: Member
    at: tuple[float, float] | None
    hp: float = 1.0
    mp: float = 1.0
    sits: bool = False
    dead: bool = False
    class_id: int = 0


@dataclass
class _Retreat:
    spot: Point
    began: float
    hp: float
    flees: bool = False
    #: whether this one has begun to run
    runs: float = 0.0
    said: bool = field(default=False)
    #: the member we go after, 0: to a place of our own
    after: int = 0
    #: whether it stands until the others are near again
    waits: bool = False


@dataclass
class _Stay:
    """A member that stays in a room when the others go."""

    member: int
    room: int
    #: whether we have begun a fight there since
    fought: bool = False
    #: since when it is seen outside, 0: it is not
    out_since: float = 0.0


class RoomKeeper:
    """The rules of the rooms for one character."""

    def __init__(self, session, approach, risk: float = 0.5):
        self.session = session
        self.approach = approach
        self.comfort = Comfort(risk)
        self.watch = RoomWatch(session)
        self.map: RoomMap | None = None
        self._map_at = self._seen_at = 0.0
        #: the room we clear and since when
        self.room: Room | None = None
        self.held_since = 0.0
        #: monster -> (which of us it hit, when), monster -> when one of us hit it
        self.on_us: dict[int, tuple[int, float]] = {}
        self.hit: dict[int, float] = {}
        self.fight: Fight | None = None
        #: room -> monster -> when it died there; room -> when it was seen empty
        self.killed: dict[int, dict[int, float]] = {}
        self._empty: dict[int, float] = {}
        self._bad: dict[int, float] = {}
        self._beaten: dict[int, float] = {}
        self._level = 0
        self.resting = False
        self._behind_since = 0.0
        #: member -> (where it stands, since when)
        self._stood: dict[int, tuple[tuple[float, float], float]] = {}
        #: member -> where it stood before that: the place we know of another is the one it walks to
        self._stood_before: dict[int, tuple[float, float]] = {}
        self.acting = False
        #: whom we follow and when that was last so; when it said something, may be begun for, and waits until, how many times
        self._follows: tuple[int, float] = (0, 0.0)
        self._lead_spoke = self._lets = self._waits_until = 0.0
        self._waits_said = 0
        #: the last question whether we go on (when, whose); when ours was put, when we answered one, when we began
        self._asked: tuple[float, int] = (0.0, 0)
        self._asking = self._answered = self._began = 0.0
        #: a room seen without living monsters, since when; the room nearest to a place in the passages
        self._bare: tuple[int, float] = (0, 0.0)
        self._by: tuple[tuple[float, float], Room | None] | None = None
        self._ready_since = self._fight_over = 0.0
        #: when we last went back to our room to look whether its monsters are there
        self._returned_at = 0.0
        #: the room a member asked to stay in, 0: ours to choose
        self.kept = 0
        #: room -> (until when the tactics refuse it, how many times in a row, how many of us there were)
        self.refused: dict[int, tuple[float, int, int]] = {}
        #: a member that did not come with us from a room with monsters: where it stays, so do we
        self.stays: _Stay | None = None
        self.shots = ShotWatch(session)
        #: members that fell here -> (when first seen so, when last seen lying); who struck in this fight; member -> fights
        #: in a row it struck nothing in
        self._fell: dict[int, tuple[float, float]] = {}
        self._struck: set[int] = set()
        self._stood_by: dict[int, int] = {}
        #: who the monsters are on in this fight, first of all
        self._front = 0
        #: a member asked for a rest at this time, 0: no
        self.asked_rest = 0.0
        #: «веди» of a member: when it was said and until when it holds; whose HP we wait for, "": of nobody
        self.told_on = (0.0, 0.0)
        self.hurt = ""
        #: since when somebody has too little HP, 0: nobody
        self._hurt_since = 0.0
        #: when an answer last named it
        self._named = 0.0
        self._chosen: tuple[float, Order | None] = (0.0, None)
        self._notice: tuple[int, float] = (0, 0.0)
        self._spot: tuple[int, float, Point | None] = (-1, 0.0, None)
        self.withdrawal: _Retreat | None = None
        self._left_fight: Fight | None = None
        self._fled_fight: Fight | None = None
        #: the fight that came to us while we rested in the corridor
        self._caught: Fight | None = None
        #: where we have walked in the passages, the last at the end
        self._trail: list[tuple[float, float]] = []
        #: how far the one who leads was a moment ago (when, how far); when it last said that we withdraw
        self._lead_was: tuple[float, float] = (0.0, 0.0)
        self._lead_said = 0.0
        self._weighed_at = self._withdrew_at = self._drank_at = self._toggled_at = self._looked_at = 0.0
        self._heard_at = time.time()
        self.order = Order("stand")
        #: the rooms to choose from: id -> (way, forecast); a room the planner would like next
        self.choice: dict[int, tuple[float, Forecast]] = {}
        #: room -> the rooms its way leads through
        self._through: dict[int, frozenset[int]] = {}
        self._wish = 0
        self.said: list[str] = []
        self._rests: dict[str, float] | None = None
        listeners = getattr(session, "listeners", None)
        if listeners is not None:
            listeners.extend((self.listen, self.watch.listen))

    # ------------------------------------------------------------------
    # What goes on
    # ------------------------------------------------------------------

    def active(self, now: float) -> bool:
        """Whether the character is in a dungeon with rooms."""
        if now - self._map_at >= 1.0 or now < self._map_at:
            self._map_at = now
            before, self.map = self.map, self._find_map()
            if self.map is not before:
                self._forget_place()
        return self.map is not None

    def _find_map(self) -> RoomMap | None:
        ground = getattr(self.approach, "map", None)
        try:
            return RoomMap.at(ground.geomap, *self.session.position) if ground is not None else None
        except Exception:  # no rules of the rooms rather than no game
            log.exception("No map of the rooms")
            return None

    def _forget_place(self) -> None:
        self.room, self.withdrawal, self.fight, self.acting, self.resting = None, None, None, False, False
        self._chosen, self._notice, self._spot, self.choice, self._wish = (0.0, None), (0, 0.0), (-1, 0.0, None), {}, 0
        self.kept, self.stays, self.refused = 0, None, {}
        self._trail = []

    def listen(self, body: bytes, now: float) -> None:
        """Session listener: who of us fights which monster."""
        if body[0] == G.ATTACK:
            attack = packets.parse_attack(body)
            if attack:
                self.shots.blow(attack)
                self._blow(attack["attacker_id"], [h[0] for h in attack["hits"]], now)
        elif body[0] == G.MAGIC_SKILL_USE:
            cast = packets.parse_magic_skill_use(body)
            if cast and cast["caster_id"] != cast["target_id"]:
                self._blow(cast["caster_id"], [cast["target_id"]], now)

    def _blow(self, attacker: int, targets: list[int], now: float) -> None:
        s = self.session
        party = getattr(s, "party", None)
        us, whose = {s.char.object_id, *(party.members if party is not None else ())}, owners(s)
        attacker = whose.get(attacker, attacker)  # what a servitor does and suffers counts as its owner's
        for t in dict.fromkeys(whose.get(t, t) for t in targets):
            if attacker in us and t in s.npcs:
                self.hit[t] = now
                self._struck.add(attacker)
            elif t in us and attacker in s.npcs:
                self.on_us[attacker] = (t, now)

    def monsters(self) -> dict[int, dict]:
        """The living monsters in sight on this floor."""
        s = self.session
        z, out = s.position[2], {}
        for oid, e in [*s.char.radar.entries.items(), *s.world._ignored_entries.items()]:
            npc = s.npcs.get(oid)
            if npc is not None and not npc.dead and npc.attackable and abs(e.get("z", z) - z) <= 250:
                out[oid] = e
        return out

    def engaged(self, now: float) -> set[int]:
        """The monsters of the fight."""
        near = self.monsters()
        out = {m for m, (_, at) in self.on_us.items() if now - at <= FIGHTS_S} | {m for m, at in self.hit.items() if now - at <= FIGHTS_S}
        return {m for m in out if m in near} | {m for m, e in near.items() if e.get("attacking_me_until", 0.0) > now}

    def mates(self) -> list[Mate]:
        """Us: the character first."""
        s = self.session
        c = s.char
        share = lambda a, b: a / b if b else 1.0
        me = Mate(Member(c.object_id, getattr(c, "level", 1), role_of(getattr(c, "class_id", 0)), c.cur_hp, max(c.max_hp, 1),
                         getattr(c, "p_atk", 0), getattr(c, "p_atk_spd", 0), getattr(c, "p_def", 0),
                         shots=self.shots.of(c.object_id)),
                  s.position[:2], share(c.cur_hp, c.max_hp), share(c.cur_mp, c.max_mp), s.world.sitting, s.world.dead,
                  getattr(c, "class_id", 0))
        out = [me]
        party = getattr(s, "party", None)
        for oid, m in (party.members if party is not None else {}).items():
            pos = s.players.get(oid) or (m.get("pos") or (None,))[:2]
            known = m.get("max_hp", 0) > 0
            role = role_of(m.get("class_id") or 0)
            out.append(Mate(Member(oid, m.get("level") or me.member.level, "dps" if role == "spoiler" else role,
                                   m.get("cur_hp", 1), max(m.get("max_hp", 1), 1), shots=self.shots.of(oid),
                                   strikes=self._stood_by.get(oid, 0) < STANDS_BY),
                            pos if len(pos) == 2 else None, share(m.get("cur_hp", 1), m.get("max_hp", 0)),
                            share(m.get("cur_mp", 1), m.get("max_mp", 0)), oid in s.players_sitting,
                            known and m.get("cur_hp", 1) <= 0, m.get("class_id") or 0))
        return out

    def near(self, mates: list[Mate]) -> list[Mate]:
        """Those of us who are alive and not gone to a town."""
        s = self.session
        return [m for m in mates if not m.dead and m.at is not None and s.distance(*m.at) <= AWAY]

    def lead_id(self, mates: list[Mate]) -> int:
        """Who leads: the tank, without one the party's leader, without that the first by role and level."""
        here = self.near(mates) or mates[:1]
        tanks = sorted(m.member.object_id for m in here if m.member.role == "tank")
        if tanks:
            return tanks[0]
        leader = getattr(getattr(self.session, "party", None), "leader_id", 0)
        if any(m.member.object_id == leader for m in here):
            return leader
        return min(here, key=self._rank).member.object_id

    @staticmethod
    def _rank(m: Mate) -> tuple[int, int, int]:
        """Who leads before whom: not by HP, which the buffs change, so it is the same one every time and for each of us."""
        return {"tank": 0, "dps": 1, "spoiler": 1, "healer": 2}[m.member.role], -m.member.level, m.member.object_id

    def who_leads(self, mates: list[Mate], now: float) -> int:
        """:meth:`lead_id`, but one that fell stays who leads: nobody goes on over its body."""
        lead = self.lead_id(mates)
        roles = {m.member.object_id: m.member.role for m in mates}
        if roles.get(lead) == "tank":
            return lead
        leader = getattr(getattr(self.session, "party", None), "leader_id", 0)
        down = [o for o in self._fell if self.down(o, now) and (roles.get(o) == "tank" or o == leader)]
        return min(down, key=lambda o: (roles[o] != "tank", o)) if down else lead

    def down(self, member: int, now: float) -> bool:
        """Whether a member lies dead near us, or fell here a while ago and is on its way back."""
        seen = self._fell.get(member)
        return seen is not None and now - seen[1] <= RETURNS_S

    def _note_the_fallen(self, mates: list[Mate], now: float) -> None:
        near = {m.member.object_id: m for m in mates[1:] if m.at is not None and self.session.distance(*m.at) <= AWAY}
        for oid, m in near.items():
            if m.dead:
                self._fell[oid] = (self._fell.get(oid, (now, now))[0], now)
            else:
                self._fell.pop(oid, None)
        ours = {m.member.object_id for m in mates}
        self._fell = {o: t for o, t in self._fell.items() if o in ours and now - t[1] <= RETURNS_S}

    def _lie(self, mates: list[Mate], now: float) -> bool:
        """Whether one of us lies here and may still be raised: nothing new is begun."""
        return any(m.dead and (seen := self._fell.get(m.member.object_id)) is not None and now - seen[0] <= LIES_S
                   and m.at is not None and self.session.distance(*m.at) <= AWAY for m in mates[1:])

    def next_in(self, mates: list[Mate]) -> bool:
        """Whether the character is the one to decide while who leads is down (the way out of a fight)."""
        return self._fighters(self.near(mates) or mates[:1])[0] == self.session.char.object_id

    def fell(self, now: float) -> None:
        """The character itself died: the fight is lost, whoever raises it and however soon."""
        if self.fight is not None:
            self.fight.lost = True
            self._over(now, self.team(self.mates()))
        self.asked_rest, self.withdrawal = 0.0, None

    @staticmethod
    def _fighters(mates: list[Mate]) -> list[int]:
        """The members by how fit they are to begin a fight."""
        rank = {"tank": 0, "dps": 1, "spoiler": 1, "healer": 2}
        return [m.member.object_id for m in sorted(mates, key=lambda m: (rank[m.member.role], -m.member.max_hp, m.member.object_id))]

    def _abler(self, mates: list[Mate], lead: int) -> list[Mate]:
        """Those who begin before us behind ``lead``: who leads by what we are, then by :meth:`_rank`."""
        first = self.lead_id(mates)
        key = lambda m: (m.member.role == "healer", m.member.object_id != first, self._rank(m))
        return [m for m in self.near(mates) if m.member.object_id != lead and key(m) < key(mates[0])]

    def leads(self, now: float, leader: int | None = None) -> bool:
        """
        Whether the character decides for the party now: it is the one who leads, or it asked ``leader`` (by a word or by
        :meth:`lead_id`), which stands for no reason to be seen, whether we go on, and got neither an answer nor a step.

        Nobody knows who of us is a player: all are treated alike. 2026-12-26: the tank was told to stand at the door, after
        30 s the dancer went in and brought four.
        """
        mates = self.mates()
        me = self.session.char.object_id
        lead = leader if leader is not None else self.lead_id(mates)
        if lead == me:
            return True
        if self.down(lead, now):
            self.acting = False
            return False
        find = lambda who: next((m for m in self.near(mates) if m.member.object_id == who), None)
        mate = find(lead)
        if mate is None:  # gone: who leads by what we are
            lead = self.lead_id(mates)
            if lead == me:
                self.acting = False
                return True
            mate = find(lead)
        self._follows = (lead, now)
        _, since = self._stood.get(lead, (mate.at, now))
        if self.acting:
            # it is somewhere else, or fights without us: after it; and at once when who should lead goes on or says a word
            goes = lead == self.lead_id(mates) and (mate.sits or now - since < 1.0) or self._lead_spoke > self._began and not self.fight
            self.acting = not goes and self.session.distance(*mate.at) <= LEFT and (
                self.fight is not None or not any(who == lead and now - at < 2.0 for who, at in self.on_us.values()))
            return self.acting
        if since > self._lead_spoke:
            self._waits_said = 0  # it went on since
        if mates[0].member.role != "healer" and not self.fight and self.session.distance(*mate.at) <= LEFT:
            self.acting = self._begins_for(mate, since, mates, now)
        return self.acting

    def _begins_for(self, mate: Mate, since: float, mates: list[Mate], now: float) -> bool:
        """The one who leads stands: ask when it lasts and nothing shows why, begin when nothing comes of it."""
        if self._reason(mate, mates, now):
            self._ready_since = now
        still = max(since, self._ready_since, self._fight_over, self._lead_spoke)
        tactics = getattr(self, "tactics", None)
        waits = tactics.PATIENCE_S if tactics is not None and tactics.waits(mate.at, now) else \
            STANDS_S if self._among(mate.at) else IDLES_S
        at, who = self._asked
        if at > still and who == mates[0].member.object_id:
            if now - at <= ANSWER_S and self._lets <= at:
                return False
            room = self._room_by(mate.at)
            if room is not None and not self.theirs(room, now):
                self._hold(room, now)  # the monsters beside us, not the room we had before
            self._began = now
            return True
        if at > still:
            asker = next((m for m in self.near(mates) if m.member.object_id == who), None)
            if asker is not None and now - max(at, self._stood.get(who, (asker.at, now))[1]) <= ANSWER_S + NEXT_S:
                return False  # it is its turn
        if now - still > waits + NEXT_S * len(self._abler(mates, mate.member.object_id)) and now - self._asking > ASK_AGAIN_S:
            self._asking = now
            self.said.append(WORDS["ask"])
        return False

    def _reason(self, mate: Mate, mates: list[Mate], now: float) -> bool:
        """Whether anybody can see why the one who leads stands: a rest, little HP or MP, an empty room, its word."""
        room = self._room_by(mate.at)
        if mate.sits or now < self._waits_until or self._behind(mates) or self.unfit(room, mates, now):
            return True
        if any(m.mp < MIND_MP and (m.member.role == "healer" or self._casts(m.class_id)) for m in self.near(mates)):
            return True
        if room is None or self.session.distance(room.middle.x, room.middle.y) > IN_SIGHT or self._among((room.middle.x, room.middle.y)):
            self._bare = (0, 0.0)
            return False
        if self._bare[0] != room.id:
            self._bare = (room.id, now)
        # they should be back by then; a fight since: some were
        return now - max(self._bare[1], self._fight_over) <= room.respawn_s[1] + OVERDUE_S

    def _room_by(self, at: tuple[float, float]) -> Room | None:
        """The room of a place, in the passages the nearest one."""
        if self._by is None or math.dist(self._by[0], at) > 60:
            room = self.map.room_of(*at)
            if room is None:
                ways = self.map.ways(Point(*map(int, at), int(self.session.position[2])))
                room = self.map.rooms[min(ways, key=ways.__getitem__)] if ways else None
            self._by = (at, room)
        return self._by[1]

    def answers(self, now: float) -> bool:
        """Whether the character is the one to say why we stand: it leads by what we are and follows nobody else."""
        return self.map is not None and self.lead_id(self.mates()) == self.session.char.object_id and now - self._follows[1] > 5.0

    def _told_to_wait(self, line: dict, now: float, mates: list[Mate]) -> None:
        """A question whether we go on, and what the one who leads says to it."""
        text, who = str(line["text"]).lower(), mates[0].member.object_id if line["own"] else line.get("object_id")
        if ASKS_ON.search(text):
            self._asked = (line["time"], who)
            if not line["own"] and self.answers(now) and not mates[0].dead and now - self._answered > ANSWERED_S:
                self._answered = now
                self.said.append(WORDS["begin"] if mates[0].member.role == "healer" else self._wait_words(now))
        elif not line["own"] and who == self._follows[0]:
            if BEGIN.search(text) and "?" not in text:
                self._lets = line["time"]
                return
            self._lead_spoke = line["time"]
            if WAITS.search(text) and "?" not in text:
                self._waits_until = line["time"] + min(WAIT_SAID_S * 2 ** self._waits_said, WAIT_SAID_MOST_S)
                self._waits_said += 1

    def _wait_words(self, now: float) -> str:
        """The answer of who leads, with the HP it waits for; the same line twice in a minute would not be said."""
        if self.order.kind != "rest" or self.order.why != "hp" or not self.hurt or now - self._named < NAMED_AGAIN_S:
            return WORDS["wait"]
        self._named = now
        return HURT_STILL.format(self.hurt)

    def _among(self, at: tuple[float, float]) -> bool:
        """Whether a place is a room with living monsters."""
        room = self.map.room_of(*at)
        return room is not None and any(self.map.room_of(e["x"], e["y"]) == room for e in self.monsters().values())

    def _behind(self, mates: list[Mate]) -> list[Mate]:
        return [m for m in self.near(mates)[1:] if self.session.distance(*m.at) > TOGETHER]

    def team(self, mates: list[Mate]) -> list[Member]:
        """Us for a forecast: the one the monsters are on first."""
        here = self.near(mates) or mates[:1]
        order = self._fighters(here)
        lead = self.lead_id(mates)
        first = lead if any(m.member.object_id == lead and m.member.role != "healer" for m in here) else order[0]
        return [m.member for m in sorted(here, key=lambda m: m.member.object_id != first)]

    def tick(self, now: float) -> bool:
        """Look around (a few times a second); whether the rules of the rooms hold here."""
        if not self.active(now):
            return False
        if now - self._looked_at < 0.25:
            return True
        self._looked_at = now
        s = self.session
        mates = self.mates()
        for m in mates[1:]:
            if m.at is not None:
                old = self._stood.get(m.member.object_id)
                if old is None or m.sits or math.dist(old[0], m.at) > 60:  # who sits rests: it is not idle
                    if old is not None and old[0] != m.at:
                        self._stood_before[m.member.object_id] = old[0]
                    self._stood[m.member.object_id] = (m.at, now)
        if now - self._seen_at >= 1.0:
            self._seen_at = now
            self.watch.see(self.map, now)
            self.comfort.dry = self.team(mates)[0].object_id == mates[0].member.object_id and not self.potion()[0]
        if self._level != getattr(s.char, "level", 0) or any(now - t > BEATEN_S for t in self._beaten.values()):
            self._level = getattr(s.char, "level", 0)
            for room in list(self._beaten):
                self.comfort.forgive(room)
            self._beaten.clear()
        self._note_the_fallen(mates, now)
        self._listen(now, mates)
        self._record(now, mates)
        outside = self.map.room_of(*s.position[:2]) is None
        if outside and (not self._trail or math.dist(self._trail[-1], s.position[:2]) > TRAIL_STEP):
            self._trail = [*self._trail, tuple(s.position[:2])][-TRAIL:]
        if outside and self.fight is not None and self.order.kind in ("rest", "wait") and self.engaged(now):
            self._caught = self.fight
        return True

    def _listen(self, now: float, mates: list[Mate]) -> None:
        """A word of the party to withdraw."""
        for line in list(getattr(self.session, "chat", ())):
            if line["time"] <= self._heard_at:
                continue
            self._heard_at = line["time"]
            if line["channel"] == "party":
                self._told_to_wait(line, now, mates)
                self._told_a_room(line, now, mates)
            if line["own"] or line["channel"] != "party" or not self.fight or not WITHDRAW.search(str(line["text"]).lower()):
                continue
            if line.get("object_id") == self.who_leads(mates, now):
                self._lead_said = now
            if self.withdrawal:
                continue
            who = next((m.at for m in mates if m.member.object_id == line.get("object_id")), None)
            start = Point(*map(int, who), self.session.position[2]) if who else Point(*map(int, self.session.position))
            spots = self._ways_out(start) or self._ways_out(Point(*map(int, self.session.position)))
            if spots:
                self.withdrawal = _Retreat(spots[0].point, now, mates[0].hp, said=True)

    def _told_a_room(self, line: dict, now: float, mates: list[Mate]) -> None:
        """«Займаємо цю кімнату», «будемо тут»: the room of the one who says it is ours; «за мною», «йдемо далі»: free again."""
        text = str(line["text"]).lower()
        if MOVE_ON.search(text):
            self.kept, self.stays = 0, None
            return
        if not KEEP.search(text) or NOT_KEEP.search(text) or self.kept and AGREES.search(text):
            return
        # the place where it was said: we may read the line much later, after a fight. One we do not see is beside us most likely
        at = line.get("at") or (mates[0].at if line["own"] else next(
            (m.at for m in mates if m.member.object_id == line.get("object_id") and m.at is not None), mates[0].at))
        room = self.map.room_of(*at)
        if room is None:  # in the door of it
            ways = self.map.ways(Point(*map(int, at), int(self.session.position[2])))
            room = self.map.rooms[min(ways, key=ways.__getitem__)] if ways else None
        if room is None:
            return
        self.kept = room.id
        # their word counts for more than a fight lost there: with it held against the room we would walk off again
        self.comfort.forgive(room.id)
        self._beaten.pop(room.id, None)
        self._bad.pop(room.id, None)
        self._hold(room, now)
        self._chosen, self.acting = (0.0, None), False
        if self.lead_id(mates) == mates[0].member.object_id and not line["own"]:
            self.said.append(WORDS["keep"])

    def _record(self, now: float, mates: list[Mate]) -> None:
        """The fight under way, and what it taught when it is over."""
        s = self.session
        for m in [m for m in {*self.on_us, *self.hit} if m in s.npcs and s.npcs[m].dead]:
            room = self.map.room_of(*self._last_at(m)) or self.room
            if room is not None and now - max(self.on_us.get(m, (0, 0.0))[1], self.hit.get(m, 0.0)) < 30.0:
                self.killed.setdefault(room.id, {}).setdefault(m, now)
            if self.fight is not None:
                self.fight.dead |= {m} & self.fight.mobs.keys()
            self.on_us.pop(m, None)
            self.hit.pop(m, None)
        self.on_us = {m: v for m, v in self.on_us.items() if now - v[1] <= 60.0}
        self.hit = {m: t for m, t in self.hit.items() if now - t <= 60.0}
        engaged, near = self.engaged(now), self.monsters()
        if engaged and self.fight is None:
            # on the way through a room: the one the monsters are of
            theirs = (self.map.room_of(*self._last_at(m)) for m in engaged)
            here = self.map.room_of(*s.position[:2]) or next((r for r in theirs if r is not None), None) or self.room
            self.fight = Fight(here.id if here is not None else 0, now)
            self._front, self._struck = self.team(mates)[0].object_id, set()
        if self.fight is None:
            return
        team = self.team(mates)
        front = next((m for m in mates if m.member.object_id == team[0].object_id), mates[0])
        if engaged:
            states = {}
            for m in engaged:
                e = near.get(m)
                npc = self.session.npcs.get(m)
                left = e["cur_hp"] / e["max_hp"] if e and e.get("max_hp") else self.fight.mobs.get(m, (0, 1.0))[1]
                states[m] = (getattr(npc, "npc_id", None) or (e or {}).get("npc_id") or 0, left)
            self.fight.note(now, front.member.hp, front.member.max_hp, states)
        # the one in front may lie dead: another is in front then, and the fight is lost all the same
        self.fight.lost |= mates[0].dead or any(m.dead for m in mates if m.member.object_id in (self._front, front.member.object_id))
        if now - self.fight.ended > OVER_S or mates[0].dead:
            self._over(now, team)

    def _over(self, now: float, team: list[Member]) -> None:
        """The fight is over: what it taught."""
        fight, self.fight, self._fight_over = self.fight, None, now
        for m in team:
            self._stood_by[m.object_id] = 0 if m.object_id in self._struck else self._stood_by.get(m.object_id, 0) + 1
        self.comfort.learn(fight, team)
        if fight.lost and fight.room == self.fixed:
            # a player chose this room: not given up for a lost fight, but nothing new before all of us are whole
            self.comfort.forgive(fight.room)
            self.resting = True
        elif fight.lost:
            self._beaten[fight.room] = now
        self.session.journal.write({"kind": "room_fight", "status": "note", "room": fight.room, "seconds": round(fight.seconds, 1),
                                    "low": round(fight.low, 2), "start": round(fight.start, 2), "dead": len(fight.dead),
                                    "together": fight.together, "lost": fight.lost, "shots": [m.shots for m in team]})

    def _last_at(self, mob: int) -> tuple[float, float]:
        npc, e = self.session.npcs.get(mob), self.session.char.radar.entries.get(mob)
        x, y = (e["x"], e["y"]) if e else (getattr(npc, "x", None), getattr(npc, "y", None))
        return (x, y) if x is not None else self.session.position[:2]

    # ------------------------------------------------------------------
    # The rooms
    # ------------------------------------------------------------------

    def theirs(self, room: Room, now: float) -> bool:
        """Whether strangers hold a room; in ours they are guests."""
        return self.watch.occupied(room, now) and not (
            self.room is not None and self.room.id == room.id and self.held_since <= self.watch.since(room))

    def may_pull(self, mob: int, now: float) -> bool:
        """Whether a monster is ours to begin with (one that attacks us always is)."""
        e = self.monsters().get(mob)
        if e is None or self.map is None or npc_data.is_raid(e.get("npc_id") or 0):
            return False
        if e.get("attacking_me_until", 0.0) > now or mob in self.on_us:
            return True
        if self.watch.theirs(mob, now) or e.get("by_other_until", 0.0) > now and mob not in self.hit:
            return False
        room = self.map.room_of(e["x"], e["y"])
        return room is None or self.room is not None and room.id == self.room.id

    def _hold(self, room: Room, now: float) -> None:
        if self.room is None or self.room.id != room.id:
            self.room, self.held_since = room, now
            log.info("Keeps room %d (level %.0f)", room.id, room.level)

    def back_in(self, room: Room, now: float) -> float:
        """Seconds until a dead monster of a room is back, 0: one lives there as far as we know."""
        dead = self.killed.get(room.id, {})
        for m in [m for m, t in dead.items() if now - t > room.respawn_s[1]]:
            del dead[m]
        if len(dead) >= room.count:
            return max(min(dead.values()) + room.respawn_s[0] - now, 1.0)
        empty = self._empty.get(room.id)
        if empty is not None and now - empty < room.respawn_s[1]:
            first = min(dead.values(), default=empty)
            return max(first + sum(room.respawn_s) / 2 - now, 5.0)
        return 0.0

    def _worth(self, room: Room, f: Forecast, way: float, now: float) -> float:
        """
        What a room gives in a second of a stay of :data:`STAY_S`, the way and the wait counted once: the HP to kill
        stands for the experience. A room we stay in gives no more than what is born again in it.
        """
        level = getattr(self.session.char, "level", 1)
        gain = sum(m.hp * n * (1.0 if m.level > level - LOW_LEVEL else 0.3) for m, n in room.mobs)
        run = max(float(getattr(self.session.char, "run_spd", 0) or 0), RUN)
        round_s = max(f.clear_s, sum(room.respawn_s) / 2 + f.clear_s / max(room.count, 1))
        late = min(max(way / run, self.back_in(room, now)) / STAY_S, 0.9)
        return gain / round_s * (1.0 - late) * (0.6 if f.verdict == Verdict.HARD else 1.0)

    def _overdue(self, room: Room, now: float) -> bool:
        """Whether the monsters of a room we wait for should have been back a while ago."""
        since = self._empty.get(room.id)
        return since is not None and now - since > room.respawn_s[1] + OVERDUE_S

    def forecast(self, room: Room, team: list[Member]) -> Forecast:
        """How we will do in a room; the one a player chose for us is at most a hard one."""
        f = self.comfort.forecast(room, team)
        until, _, of_us = self.refused.get(room.id, (0.0, 0, 0))
        if until > time.time() and len(team) <= of_us:
            f = replace(f, verdict=Verdict.DANGEROUS)
        return replace(f, verdict=Verdict.HARD) if room.id == self.fixed and f.verdict == Verdict.DANGEROUS else f

    def refuse(self, room: Room, now: float) -> bool:
        """
        The tactics know no way to begin in a room: it is too strong for us for a while, longer each time, or a party
        that all rooms are refused to would walk to and fro. Not (``False``) with a member among its monsters already:
        where it stays, so do we.
        """
        mates = self.mates()
        ahead = self._ahead(room, mates)
        if ahead is not None:
            self._stay_with(ahead, now)
            if self.fixed == room.id:
                return False
        times = self.refused.get(room.id, (0.0, 0, 0))[1] + 1
        pause = min(REFUSED_S * 2 ** (times - 1), REFUSED_MOST_S)
        self.refused[room.id] = now + pause, times, len(self.team(mates))
        log.info("No tactic for room %d: looks for another one, back in %d s at the earliest", room.id, pause)
        return True

    def accept(self, room: Room) -> None:
        """There is a safe tactic for the room again."""
        self.refused.pop(room.id, None)

    def _ahead(self, room: Room, mates: list[Mate]) -> Mate | None:
        """Who of us stands among the monsters of a room, deeper in it than we."""
        there = [(e["x"], e["y"]) for e in self.monsters().values() if self.map.room_of(e["x"], e["y"]) == room]
        if not there:
            return None
        near = lambda at: min(math.dist(at, m) for m in there)
        me = self.session.position[:2]
        return next((m for m in self.near(mates)[1:] if not m.dead and self.map.room_of(*m.at) == room
                     and math.dist(m.at, me) > AHEAD and near(m.at) < min(near(me), SEES)), None)

    def survey(self, now: float) -> dict[int, tuple[float, Forecast]]:
        """The rooms we may go to: free, with a way through no dangerous one, not too strong for us."""
        here, team = Point(*map(int, self.session.position)), self.team(self.mates())
        out: dict[int, tuple[float, Forecast]] = {}
        self._through = {}
        for reach in (NEAR, FAR):
            forecasts = {n: self.forecast(r, team) for n, r in self.map.rooms.items()}
            closed = {n for n, f in forecasts.items() if f.verdict == Verdict.DANGEROUS and (self.room is None or n != self.room.id)}
            for n, (way, through) in self.map.routes(here, reach).items():
                f = forecasts[n]
                if f.verdict != Verdict.DANGEROUS and not through & closed and self._bad.get(n, 0.0) <= now \
                        and not self.theirs(self.map.rooms[n], now):
                    out[n] = (way, f)
                    self._through[n] = through
            others = {n for n in out if self.room is None or n != self.room.id}
            if others:
                break
        self.choice = out
        return out

    def wish(self, room: int) -> bool:
        """The planner would like a room next: only one of :attr:`choice`."""
        if self.map is None or room not in self.map.rooms:
            return False
        if room not in self.choice:
            self.survey(time.time())  # the last look may be from before the party was together
        if room not in self.choice or self.theirs(self.map.rooms[room], time.time()) or self.fixed not in (0, room):
            return False  # the room a member asked for comes before it
        self._wish, self._chosen = room, (0.0, None)
        return True

    # ------------------------------------------------------------------
    # Deciding
    # ------------------------------------------------------------------

    def unfit(self, room: Room | None, mates: list[Mate], now: float) -> str:
        """
        Why nothing new is begun: who sits, lacks HP, or MP where it matters; empty when we may. «веди» said during the
        wait for HP ends it (2026-12-28: a player at 60 % said it, the party stood for two minutes more).
        """
        self.hurt = ""
        here = self.near(mates)
        team = self.team(mates)
        if self._lie(mates, now):
            return "fallen"
        f = self.forecast(room, team) if room is not None else None
        front = next((m for m in here if m.member.object_id == team[0].object_id), mates[0])
        if any(m.sits and self._lacks(m) for m in here if m is not mates[0]):
            return "sits"
        whole, hurt = RESTED_HP if self.resting else MATE_HP, []
        if f is not None and f.verdict != Verdict.DANGEROUS:
            # not until it is whole: until the next fight here ends well above the line, a hard one above the line of a
            # comfortable one (2026-12-25: a tank at 85-89 % sat down 12 times before a fight that takes 26 %)
            hard = f.verdict == Verdict.HARD
            enough = 1.0 - max(f.low, 0.0) + (self.comfort.comfortable if hard else self.comfort.hard)
            if self.resting:
                whole = min(RESTED_HP, max(enough + RESTED_OVER, RESTED_LEAST))
            elif hard:
                whole = min(RESTED_HP, max(enough, MATE_HP))
        if front.hp < whole or f is not None and front.hp - (1.0 - max(f.low, 0.0)) < self.comfort.hard:
            if front.hp < RESTED_HP:
                hurt.append(front)
        hurt = hurt or [m for m in here if m is not front and m.hp < (0.8 if self.resting else MATE_HP)]
        self._hurt_since = (self._hurt_since or now) if hurt else 0.0
        if hurt and not (self.told_on[0] > self._hurt_since and now < self.told_on[1]):
            self.hurt = self._called(min(hurt, key=lambda m: m.hp), mates)
            return "hp"
        dry = {m.member.object_id for m in here if m.mp < (RESTED_MP if self.resting else MIND_MP)
               and (m.member.role == "healer" or self._casts(m.class_id))}
        if dry and f is not None:
            able = [m for m in team if m.object_id not in dry]
            if not able or self.forecast(room, able).verdict == Verdict.DANGEROUS:
                return "mp"
        return ""

    def _called(self, m: Mate, mates: list[Mate]) -> str:
        """How the character names one of us in "I wait until ... has HP"."""
        if m is mates[0]:
            return "мене"
        party = getattr(self.session, "party", None)
        return (party.members.get(m.member.object_id, {}).get("name") if party is not None else "") or "когось"

    def _lacks(self, m: Mate) -> bool:
        """Whether one who sits still needs it: HP, or MP where the fight hangs on it. The others get up when we go."""
        return m.hp < RESTED_HP or m.mp < RESTED_MP and (m.member.role == "healer" or self._casts(m.class_id))

    @staticmethod
    def _casts(class_id: int) -> bool:
        from ..approach import SPELL_CLASSES  # noqa: PLC0415

        return class_id in SPELL_CLASSES

    def decide(self, now: float, further: bool = False, skip=()) -> Order:
        """
        What the one who leads does now (outside of a withdrawal). ``further``: a member said to go on; ``skip``:
        monsters given up a moment ago.
        """
        s = self.session
        mates = self.mates()
        here = self.map.room_of(*s.position[:2])
        if self.engaged(now):
            self.resting = False
            return self._set(Order("hit", "attacked"), now)
        self._still_stays(mates, now, further)
        # who stays in our room is not behind: we may rest in the corridor of it
        behind = [m for m in self._behind(mates) if self.stays is None or m.member.object_id != self.stays.member]
        if behind:
            self._behind_since = self._behind_since or now
            if now - self._behind_since > BEHIND_S:
                self._stay_with(behind[0], now)
                return self._set(Order("go", "behind", spot=Point(*map(int, behind[0].at), s.position[2])), now)
            return self._set(Order("stand", "behind"), now)
        self._behind_since = 0.0
        if self.room is not None and (self.theirs(self.room, now)
                                      or self.forecast(self.room, self.team(mates)).verdict == Verdict.DANGEROUS):
            self.room = None
        if self.room is None and here is not None and not self.theirs(here, now) \
                and self.forecast(here, self.team(mates)).verdict != Verdict.DANGEROUS:
            self._hold(here, now)
        why = self.unfit(self.room, mates, now)
        if why:
            self.resting = self.resting or why != "sits"
            return self._set(Order("rest", why, spot=self.safe_spot(now)), now)
        self.resting = False
        if s.world.sitting and self.room is not None and self._nearest(now, skip):
            self.sit(False, now)
            return self._set(Order("stand", "gets up"), now)
        if self.room is not None and not further and not self._goes_as_wished():
            mob = self._nearest(now, skip)
            if mob:
                self._empty.pop(self.room.id, None)
                self._chosen, self._notice = (0.0, None), (0, 0.0)
                if self.stays is not None and self.stays.room == self.room.id:
                    self.stays.fought = True
                return self._set(Order("hit", "", mob=mob, room=self.room.id), now)
            if here is not None and here.id == self.room.id:
                if now - self._empty.setdefault(self.room.id, now) < LOOKS_S:
                    return self._set(Order("stand", "looks round"), now)
        return self._set(self._elsewhere(now, mates, further), now)

    @property
    def fixed(self) -> int:
        """The room that is not ours to change: a member asked for it, or stays in it. 0: none."""
        return self.kept or (self.stays.room if self.stays is not None else 0)

    def _goes_as_wished(self) -> bool:
        """Whether we are to leave our room for one that was chosen for us: the monsters here do not hold us."""
        order = self._chosen[1]
        wish = self._wish or (order.room if order is not None and order.kind == "go" and order.why == "wish" else 0)
        return wish not in (0, self.room.id) and self.stays is None

    def _stay_with(self, mate: Mate, now: float) -> None:
        """
        We go back for a member that did not come with us. It stands in a room: that one is ours then, or we would
        leave again as soon as we are with it (2026-12-25: twice to and fro in 50 s, full of HP, a room of monsters
        beside us and the player among them).
        """
        room = self.map.room_of(*mate.at)
        if room is None or mate.dead or self.theirs(room, now):
            return
        self.stays = _Stay(mate.member.object_id, room.id)
        self._bad.pop(room.id, None)
        self._hold(room, now)
        self._chosen, self._notice = (0.0, None), (0, 0.0)
        log.info("Stays in room %d with a member that did not come", room.id)

    def _still_stays(self, mates: list[Mate], now: float, further: bool) -> None:
        """Ours to choose again: the member left the room or us, said to go on, or the room is cleared."""
        stay = self.stays
        if stay is None:
            return
        mate = next((m for m in self.near(mates)[1:] if m.member.object_id == stay.member), None)
        at = self.map.room_of(*mate.at) if mate is not None else None
        if at is not None and at.id == stay.room or self.resting:
            stay.out_since = 0.0  # beside us in the corridor while we rest it has not left
        elif not stay.out_since:
            stay.out_since = now
        # the monsters of it are dead: the leader may go on, once; one that does not follow is stayed with again
        cleared = stay.fought and now - self._empty.get(stay.room, now) >= LOOKS_S
        if further or cleared or mate is None or mate.dead or at is not None and at.id != stay.room \
                or stay.out_since and now - stay.out_since > BEHIND_S or self.theirs(self.map.rooms[stay.room], now):
            self.stays, self._chosen = None, (0.0, None)

    def _set(self, order: Order, now: float) -> Order:
        if (order.kind, order.why, order.room) != (self.order.kind, self.order.why, self.order.room):
            self.session.journal.write({"kind": "room_order", "status": "note", "order": order.kind, "why": order.why,
                                        "room": order.room or (self.room.id if self.room else 0), "mob": order.mob})
        self.order = order
        return order

    def _nearest(self, now: float, skip=()) -> int:
        """The next monster of our room: the nearest on foot."""
        s = self.session
        ways, verdicts = [], Verdicts.of(s)
        for m, e in self.monsters().items():
            if m in skip or not self.may_pull(m, now) or not s.noticed(m, now):
                if verdicts.on:
                    verdicts.refuse(m, "skipped" if m in skip else self._why_not(m, e, now), "rooms", now)
                continue
            straight = s.distance(e["x"], e["y"])
            if straight > 2500 or self.map.room_of(e["x"], e["y"]) is None and straight > 700:
                verdicts.refuse(m, "far", "rooms", now, n=round(straight))
                continue
            ways.append((straight, m))
        walked = []
        best = (math.inf, 0)
        for straight, m in sorted(ways):
            if straight >= best[0]:
                verdicts.judge(m, CANDIDATE, "farther", "rooms", now, straight=round(straight))
                continue
            way = self.approach.way_length(m, now)
            if way is None:
                verdicts.refuse(m, "no_way", "rooms", now)
                continue
            walked.append((m, way))
            if way < best[0]:
                best = (way, m)
        if ways:
            verdicts.choose("rooms", best[1], "nearest", now, sorted(walked, key=lambda w: w[1]), "way")
        return best[1]

    def _why_not(self, mob: int, entry: dict, now: float) -> str:
        """Why :meth:`may_pull` or the eyes leave a monster out (for who watches)."""
        if npc_data.is_raid(entry.get("npc_id") or 0):
            return "raid"
        if self.watch.theirs(mob, now) or entry.get("by_other_until", 0.0) > now and mob not in self.hit:
            return "others"
        return "unnoticed" if self.may_pull(mob, now) else "other_room"

    def _elsewhere(self, now: float, mates: list[Mate], further: bool) -> Order:
        """Nothing to hit in our room: wait for it, or go to a better one; where to is not ours to say behind another one."""
        if self.acting and not further:
            return Order("wait", "respawn", room=self.room.id) if self.room is not None else Order("stand", "behind the leader")
        at, order = self._chosen
        if order is not None and order.kind == "go":
            # under way it does not think it over again, unless somebody was faster
            stale = now - at > UNDER_WAY_S or self._bad.get(order.room, 0.0) > now or self.theirs(self.map.rooms[order.room], now)
        else:
            stale = order is None or now - at > CHOOSE_S
        if stale or further and order.kind != "go":
            order = self._choose(now, further)
            self._chosen = (now, order)
        if order.kind == "wait":
            if not further and self._to_return(self.map.rooms[order.room], now):
                self._returned_at = now
                return Order("go", "back", spot=self.map.rooms[order.room].middle, room=order.room)
            return Order("wait", order.why, spot=self.safe_spot(now), room=order.room)
        if order.kind == "go" and self.room is not None and self.room.id != order.room:
            others = len(self.near(mates)) > 1
            if self._notice[0] != order.room:
                self._notice = (order.room, now)
                if others and order.room != self.fixed:  # back to the room we keep: «йдемо далі» would give it up
                    self.said.append(WORDS["go"])
            if others and not further and now - self._notice[1] < NOTICE_S:
                return Order("stand", "goes on", room=order.room)
        return order

    def _to_return(self, room: Room, now: float) -> bool:
        """
        Whether we wait for the monsters of a room outside of it although some live there as far as we know: out of sight
        after a flight they never come (2026-12-25: ten minutes with full HP before a room full of them).
        """
        under_way = self.order.kind == "go" and self.order.why == "back"
        return not self._inside(room.id) and not self.back_in(room, now) and (under_way or now - self._returned_at > RETURNS_S)

    def _choose(self, now: float, further: bool) -> Order:
        rooms = self.survey(now)
        wish, self._wish = self._wish, 0
        if wish in rooms and self.stays is None:
            return Order("go", "wish", spot=self.map.rooms[wish].middle, room=wish)
        own = self.room.id if self.room is not None else 0
        if self.fixed and not further:
            if own == self.fixed:
                return Order("wait", "respawn", room=own)
            if self.fixed in rooms:
                return Order("go", "asked", spot=self.map.rooms[self.fixed].middle, room=self.fixed)
        worth = {n: self._worth(self.map.rooms[n], f, way, now) for n, (way, f) in rooms.items()}
        if len(self.near(self.mates())) >= PARTY and any(self.map.rooms[n].count >= PARTY_ROOM for n in rooms):
            # four monsters do for one or two; a party would sit until they are back
            worth = {n: w for n, w in worth.items() if self.map.rooms[n].count >= PARTY_ROOM}
        others = {n: w for n, w in worth.items() if n != own}
        if own and self._overdue(self.map.rooms[own], now):
            self._bad[own] = now + NO_WAY_S
            others.pop(own, None)
            own = 0
        if further and others:
            own = 0
        if own and own in worth and (not others or worth[own] * BETTER >= max(others.values())):
            return Order("wait", "respawn", room=own)
        if not others:
            if own:
                return Order("wait", "respawn", room=own)
            return Order("leave", "too strong here", spot=self.map.dungeon.inside)
        best = max(others, key=others.__getitem__)
        # not through a room full of monsters with all of them behind: the rooms on the way come first
        first = [n for n in self._through.get(best, ()) if n in rooms and n != own and not self.back_in(self.map.rooms[n], now)]
        if first:
            best = min(first, key=lambda n: rooms[n][0])
        return Order("go", rooms[best][1].verdict.name.lower(), spot=self.map.rooms[best].middle, room=best)

    def safe_spot(self, now: float) -> Point | None:
        """Where to rest, found once for a stay: in the corridor, whether the room is clear or not (they come back)."""
        s = self.session
        key = self.room.id if self.room else 0
        known, at, spot = self._spot
        if known == key and now - at < (60.0 if spot is not None else 10.0) \
                and (spot is None or s.distance(spot.x, spot.y) < 3000):
            return spot
        strangers = [Point(int(x), int(y), s.position[2]) for oid, (x, y) in s.players.items() if oid not in self.watch.friends()]
        # none without waking others: where it stands
        spots = self._ways_out(Point(*map(int, s.position)), strangers)
        self._spot = (key, now, spots[0].point if spots else None)
        return self._spot[2]

    def _ways_out(self, start: Point, strangers: list[Point] = ()) -> list:
        """The places of rest one reaches from ``start`` without waking more monsters."""
        return self.map.safe_spots(start, avoid=strangers, wild=self._wild())

    def wakes(self, at: tuple[float, float]) -> bool:
        """Whether somebody who stands there has aggressive monsters on it at once."""
        return any(math.dist(at, (x, y)) < sees + 100.0 for x, y, sees in self._wild())

    def _wild(self) -> list[tuple[float, float, float]]:
        """The living aggressive monsters in sight that do not fight us yet: (x, y, how far they see)."""
        out, engaged = [], self.engaged(time.time())
        for m, e in self.monsters().items():
            if m in engaged:
                continue
            kind = kind_of(e.get("npc_id") or getattr(self.session.npcs.get(m), "npc_id", 0) or 0)
            if kind is not None and kind.aggro:
                out.append((e["x"], e["y"], min(float(kind.aggro), SEES)))
        return out

    # ------------------------------------------------------------------
    # A fight that goes badly
    # ------------------------------------------------------------------

    def joining(self, now: float, seconds: float) -> int:
        """Monsters that come into the fight soon: some of those that stand in the room, and those born again in it."""
        room = self.map.rooms.get(self.fight.room) if self.fight else None
        if room is None:
            return 0
        back = sum(t + room.respawn_s[0] < now + seconds for t in self.killed.get(room.id, {}).values()
                   if now - t < room.respawn_s[1])
        wild = {m.npc_id for m, _ in room.mobs if m.aggro}
        idle = [e.get("npc_id") for m, e in self.monsters().items()
                if m not in self.fight.mobs and getattr(self.map.room_of(e["x"], e["y"]), "id", 0) == room.id]
        return round(back * (JOINS_AGGRESSIVE if wild else JOINS_KIND)
                     + sum(JOINS_AGGRESSIVE if npc in wild else JOINS_KIND for npc in idle))

    def potion(self) -> tuple[int, float]:
        return next(((i, hp) for i, hp in POTIONS.items() if self.session.item_count(i)), (0, 0.0))

    def retreat(self, now: float, leading: bool) -> Order | None:
        """
        Whether the fight is to be taken out to the corridor, and the way there while that lasts; ``None``: fight on.
        Every way out is compared by how low the HP gets: to finish here (with a potion), in the corridor, or to run.
        """
        mates = self.mates()
        if self.rooted():
            self.withdrawal = None  # it cannot go now, and would not hit back either while it tries
            return None
        r = self.withdrawal
        if not leading and not mates[0].dead and (r is None or not r.flees and not r.after) and (runner := self._runs_off(mates, now)):
            self._withdrew_at = now
            r = self.withdrawal = _Retreat(self._place(runner), now, mates[0].hp, said=True, after=runner.member.object_id)
        if r is not None:
            return self._withdraw(r, now, mates, leading)
        if self.fight is None or mates[0].dead:
            return None
        front = next((m for m in mates if m.member.object_id == self.team(mates)[0].object_id), mates[0])
        left = self._left_by(mates, now)
        if left is not None and leading:
            self.withdrawal = _Retreat(Point(*map(int, left), self.session.position[2]), now, mates[0].hp, said=True)
            return self._withdraw(self.withdrawal, now, mates, leading)
        party = self._cut_off(mates, now) if not leading else None
        if party is not None:
            self._withdrew_at = now
            self.withdrawal = _Retreat(Point(*map(int, party), self.session.position[2]), now, mates[0].hp, said=True)
            return self._withdraw(self.withdrawal, now, mates, leading)
        if not leading or front.hp > RUNS_FROM or not self.fight.alive or now - self._weighed_at < 1.0:
            return None
        self._weighed_at = now
        team = self.team(mates)
        _, seconds = self.comfort.outlook(self.fight, team)
        # they came to us where we rest: we are in the corridor already, and those left in the room do not see us there
        caught = self._caught is self.fight
        more = 0 if caught else self.joining(now, seconds)
        gives = self.potion()[1] if front is mates[0] else 0.0
        low, _ = self.comfort.outlook(self.fight, team, more)
        if gives and low < self.comfort.comfortable:
            self._drink(front.hp, now)
        here, _ = self.comfort.outlook(self.fight, team, more, extra=gives)
        if here >= self.comfort.hard:
            return None
        # a party takes a fight to the corridor once: to and fro only spreads it over more rooms. It may still flee
        party = len(self.near(mates)) > 1
        again = now - self._withdrew_at < RETREAT_AGAIN_S or self._left_fight is self.fight and party
        # none with living monsters all around
        spots = [] if again else self._ways_out(Point(*map(int, self.session.position)))
        run = max(float(getattr(self.session.char, "run_spd", 0) or 0), RUN)
        taken, _ = self.fight.lately()
        # who stands in the corridor already gains nothing by running
        out = -1.0 if caught or not spots or spots[0].way < 150 else self.comfort.outlook(
            self.fight, team, 0, taken * CHASED * spots[0].way / run, gives)[0]
        self.session.journal.write({"kind": "outlook", "status": "note", "here": round(here, 2), "corridor": round(out, 2),
                                    "way": round(spots[0].way) if spots else None, "hp": round(front.hp, 2), "more": more})
        if out > here + SAVES and out > 0:
            self.withdrawal = _Retreat(spots[0].point, now, mates[0].hp)
        elif max(here, out) <= 0 and self.engaged(now) and not (len(mates) > 1 and self._fled_fight is self.fight) and (
                flight := self._flight(mates, front, taken, run, gives)) is not None:
            self.withdrawal = _Retreat(flight, now, mates[0].hp, flees=True)
            self._fled_fight = self.fight  # once: what followed to the end of the way follows back, too
            self.fight.lost = True
        else:
            return None
        self._withdrew_at, self._left_fight = now, self.fight
        return self._withdraw(self.withdrawal, now, mates, leading)

    def rooted(self) -> bool:
        """Whether an own defence holds the character to its place (Ultimate Defense): behind it one fights on."""
        return any(roots_caster(int(b.get("skill_id", 0))) for b in getattr(self.session.char, "buffs", None) or ())

    def _drink(self, hp: float, now: float) -> None:
        """A healing potion when the last one is over."""
        item, _ = self.potion()
        if item and hp < 0.75 and now - self._drank_at > POTION_EVERY_S:
            self._drank_at = now
            self.session.send(packets.build_use_item(self.session.items_of(item)[0]["object_id"]))

    def _flight(self, mates: list[Mate], front: Mate, taken: float, run: float, gives: float) -> Point | None:
        """
        Where to run when neither the room nor the corridor can be held: the nearest place along the passages out of the
        sight of every other room (:meth:`RoomMap.flight`); ``None``: not now, or no such way, then it is fought out here.
        With others beside it only one that lives to see the end of it runs: they kill what it holds, and nobody takes the
        monsters off a runner. It fights on until half of its HP is gone, but no longer than the longest way still can be
        survived (2026-12-25: a tank that knew at 84 % that it was lost waited for 50 %, too late to run).
        """
        most = front.member.max_hp
        costs = lambda way: (taken * CHASED - gives) * way / run
        waits = lambda way: front.member.hp - costs(way) - taken * LAST_MOMENT_S > GETS_OUT * most
        if front.hp >= 0.5 and waits(FLIGHT):
            return None
        start = Point(*map(int, self.session.position))
        ours = frozenset(r for r in (self.fight.room, self.room.id if self.room else 0, self.kept) if r)
        wild = [w for w in self._wild() if getattr(self.map.room_of(*w[:2]), "id", 0) not in ours]
        spot = None
        for least in (FLIGHT_LEAST,) if len(self.near(mates)) > 1 else (FLIGHT_ALONE, FLIGHT_LEAST):
            spot = spot or self.map.flight(start, FLIGHT, least, ours, self._trail, wild)
        if spot is None:
            return None
        return spot.point if len(self.near(mates)) < 2 or front.member.hp - costs(spot.way) > GETS_OUT * most else None

    def _holds(self, mates: list[Mate], now: float) -> bool:
        """A runner looks back once a second: whether what is still behind can be fought now."""
        if self.fight is None or not self.fight.alive or now - self._weighed_at < 1.0 or mates[0].hp < TURNS_AT:
            return False
        self._weighed_at = now
        return self.comfort.outlook(self.fight, self.team(mates), extra=self.potion()[1])[0] >= self.comfort.hard + SAVES

    def _cut_off(self, mates: list[Mate], now: float) -> tuple[float, float] | None:
        """Alone among monsters away from the others: the way back to them, the monsters come along."""
        me = self.session.char.object_id
        on_me = sum(who == me and now - at < FIGHTS_S for who, at in self.on_us.values())
        others = self.near(mates)[1:]
        if on_me < 2 or not others or now - self._withdrew_at < CUT_OFF_AGAIN_S:
            return None

        def far(m: Mate) -> float:
            """One that set off a moment ago is near still (2026-12-27: an archer beside a tank, the tank ran where it was to go)."""
            oid = m.member.object_id
            before = self._stood_before.get(oid) if now - self._stood.get(oid, (m.at, 0.0))[1] < SET_OFF_S else None
            return min(self.session.distance(*at) for at in (m.at, before) if at is not None)

        nearest = min(others, key=far)
        return nearest.at if far(nearest) > CUT_OFF else None

    def _place(self, mate: Mate) -> Point:
        return Point(*map(int, mate.at), self.session.position[2])

    def _runs_off(self, mates: list[Mate], now: float) -> Mate | None:
        """
        The one who leads, when it runs from the fight we are in: it said so and goes, or it gets farther and farther.
        2026-12-25: a tank fled 2000 away, the dancer held the corridor and it died alone.
        """
        lead = self.who_leads(mates, now)
        mate = next((m for m in self.near(mates)[1:] if m.member.object_id == lead and not m.sits), None)
        if mate is None or self.fight is None or not self.engaged(now):
            return None
        far, (at, was) = self.session.distance(*mate.at), self._lead_was
        if now - at >= 1.0 or now < at:
            self._lead_was = (now, far)
        if now - self._lead_said < RETREAT_S * 3 and far > WITH_IT * 1.5:
            return mate if now - self._stood.get(lead, (mate.at, now))[1] < 1.5 else None
        # nearly whole it does not run, it leads a monster to its place in the corridor
        return mate if mate.hp <= RUNS_FROM and far > CUT_OFF and 1.0 <= now - at < 3.0 and far - was > 100 else None

    def _strays(self, r: _Retreat, mates: list[Mate]) -> bool:
        """On a flight: whether one of the others is too far behind (who stays in a room on its own will does not count)."""
        stays = self.stays.member if self.stays is not None else 0
        most = LEASH - WITH_IT if r.waits else LEASH
        r.waits = r.flees and any(self.session.distance(*m.at) > most for m in self.near(mates)[1:] if m.member.object_id != stays)
        return r.waits

    def _aim_moved(self, now: float) -> bool:
        """While it withdraws: whether to look anew, the one we go after is elsewhere or the others do not keep up."""
        self.tick(now)
        r, mates = self.withdrawal, self.mates()
        if r is None:
            return False
        if r.after:
            mate = next((m for m in mates if m.member.object_id == r.after and m.at is not None), None)
            return mate is None or mate.dead or r.spot.distance(*mate.at) > WITH_IT
        return self._strays(r, mates)

    def _left_by(self, mates: list[Mate], now: float) -> tuple[float, float] | None:
        """A member with little HP that runs from the fight: we go with it and cover."""
        s = self.session
        for m in self.near(mates)[1:]:
            where, since = self._stood.get(m.member.object_id, (m.at, 0.0))
            if m.hp < 0.4 and now - since < 1.5 and 500 < s.distance(*m.at) < TOGETHER * 2 \
                    and now - self._withdrew_at > RETREAT_AGAIN_S:
                self._withdrew_at = now
                return m.at
        return None

    def _withdraw(self, r: _Retreat, now: float, mates: list[Mate], leading: bool) -> Order | None:
        """The withdrawal under way: who has little HP goes first, the one the monsters are on last."""
        s = self.session
        others = [m for m in self.near(mates)[1:]]
        runner = next((m for m in others if m.member.object_id == r.after), None) if r.after else None
        if runner is not None:
            r.spot = self._place(runner)
        if not r.said:
            r.said = True
            if others:
                self.said.append(WORDS["retreat"])
        arrived = s.distance(r.spot.x, r.spot.y) < 120
        if r.after:  # with it again, and it runs no more; or it is gone
            stands = runner is not None and now - self._stood.get(r.after, (runner.at, 0.0))[1] > 1.0
            arrived = runner is None or stands and s.distance(*runner.at) < WITH_IT
        calm = r.flees and (not self.engaged(now) or self._holds(mates, now))
        if r.flees:
            self._drink(mates[0].hp, now)
        if arrived or calm or now - r.began > (RETREAT_S * 3 if r.flees or r.after else RETREAT_S) or mates[0].dead:
            # a runner still followed at the end of the way runs on when it must
            self.withdrawal, self._withdrew_at = None, 0.0 if r.flees else now
            s.journal.write({"kind": "retreat", "status": "note", "seconds": round(now - (r.runs or r.began), 1), "arrived": arrived,
                             "flees": r.flees, "after": bool(r.after), "hp": [round(r.hp, 2), round(mates[0].hp, 2)]})
            return None
        on_me = any(who == s.char.object_id and now - at < FIGHTS_S for who, at in self.on_us.values())
        wait = 0.0 if not others or mates[0].hp < 0.4 and not leading else COVER_S if leading or on_me else 1.0
        if not r.after and now - r.began < wait and any(s.distance(*m.at) < 300 for m in others):
            return None  # covers the others
        if self._strays(r, mates):
            return None  # they fight where they are: it does so too until they are here
        if not r.runs:
            r.runs, r.hp = now, mates[0].hp
        return Order("retreat", "flees" if r.flees else "after" if r.after else "corridor", spot=r.spot)

    # ------------------------------------------------------------------
    # Doing it
    # ------------------------------------------------------------------

    def act(self, order: Order, nav, stop, now: float) -> bool:
        """Carry out an order that is no fight; ``True`` while it takes this tick."""
        s = self.session
        if order.kind in ("hit", "stand"):
            return False
        spot = order.spot
        quiet = order.kind != "retreat"
        if spot is not None and s.distance(spot.x, spot.y) > (400 if order.kind == "leave" else 100):
            if s.world.sitting:
                self.sit(False, now)
                s.wait_until(lambda: not s.world.sitting, 2.0)
            room = order.room if order.kind == "go" else 0

            def over() -> bool:
                at = time.time()
                if stop() or quiet and len(self.engaged(at)) > 0:
                    return True
                if not quiet:
                    return s.world.dead or self._aim_moved(at)
                self.tick(at)
                if room and self._behind(self.mates()):
                    return True  # not too far ahead of the others
                return bool(room) and (self.watch.occupied(room, at) or self._inside(room) or self._before(room, at))

            before = s.distance(spot.x, spot.y)
            began = time.time()
            arrived = nav.move_to(spot, arrive=60, timeout=8.0, interrupt=over)
            if not arrived and not over() and room and s.distance(spot.x, spot.y) > before - 30 and time.time() - began < 6.0:
                self._bad[room] = now + NO_WAY_S
                self._chosen = (0.0, None)
                log.info("No way to room %d", room)
            if room and (self._inside(room) or self._before(room, time.time())) and not self.watch.occupied(room, time.time()):
                self._hold(self.map.rooms[room], time.time())
                self._chosen = (0.0, None)
            return True
        if order.kind in ("rest", "wait", "leave"):
            c = s.char
            hp, mp = c.cur_hp / max(c.max_hp, 1), c.cur_mp / max(c.max_mp, 1)
            lacks = min(hp, mp if self._casts(getattr(c, "class_id", 0)) or role_of(getattr(c, "class_id", 0)) == "healer" else 1.0)
            if order.why == "sits" and self.acting:
                lacks = min(hp, mp)  # beside one that rests: sit too when there is something to regain
            if order.kind == "wait":
                self.sit(True, now)  # they are back in a minute or two: as players wait
            elif not s.world.sitting and lacks < RESTED_HP or s.world.sitting and lacks >= 0.97:
                # whole again it stands up first: those who sat down with it stand up after it
                self.sit(not s.world.sitting, now)
            return True
        return False

    def _before(self, room: int, now: float) -> bool:
        """
        Whether a room we go to for the first time lies before us with its monsters. Taken only once we stood in it, it
        had two aggressive ones on the tank before the first thought of a tactic (2026-12-25).
        """
        s = self.session
        if self.map is None or self.room is not None and self.room.id == room:
            return False
        return any(s.distance(e["x"], e["y"]) <= BEFORE and s.noticed(m, now)
                   and getattr(self.map.room_of(e["x"], e["y"]), "id", 0) == room for m, e in self.monsters().items())

    def _inside(self, room: int) -> bool:
        here = self.map.room_of(*self.session.position[:2]) if self.map is not None else None
        return here is not None and here.id == room

    def own_rest(self, on: bool) -> None:
        """In a dungeon the executor's own rests are off: it would sit down in the middle of a room."""
        cfg = self.session.executor.cfg
        if on and self._rests is None:
            self._rests = {k: getattr(cfg, k) for k in RESTS if hasattr(cfg, k)}
            for k in self._rests:
                setattr(cfg, k, 0.0)
        elif not on and self._rests is not None:
            for k, v in self._rests.items():
                setattr(cfg, k, v)
            self._rests = None

    def rests_as_asked(self, now: float) -> bool:
        """
        A member called for a rest: down until all of us here have HP and MP again, however little the next fight would
        ask for. A word to go on ends it (``asked_rest`` = 0), and so does a while.
        """
        if not self.asked_rest:
            return False
        mates = self.near(self.mates())
        if now - self.asked_rest > ASKED_REST_S or all(m.hp >= RESTED_HP and m.mp >= RESTED_MP for m in mates):
            self.asked_rest = 0.0
            return False
        return True

    def sit(self, down: bool, now: float) -> None:
        """Sit down or stand up, asked again only after a while."""
        if self.session.world.sitting != down and now - self._toggled_at > 2.5:
            self._toggled_at = now
            self.session.send(packets.build_request_action_use(0))

    def brief(self) -> dict | None:
        """For the status and the planner: where we are, what we do, which rooms we may choose."""
        if self.map is None:
            return None
        return {"dungeon": self.map.dungeon.name, "room": self.room.id if self.room else None,
                "doing": f"{self.order.kind} {self.order.why}".strip(),
                "answers": self.answers(time.time()),
                "rooms": [{"room": n, "level": round(self.map.rooms[n].level), "way": round(way), "forecast": f.line()}
                          for n, (way, f) in sorted(self.choice.items(), key=lambda c: c[1][0])[:8]]}

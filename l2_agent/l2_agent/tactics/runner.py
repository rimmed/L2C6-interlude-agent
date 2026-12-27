"""
Carries a tactic out for one character. The one who leads in a dungeon looks at the room, has the director choose, tells
the party and lures the monsters to the place; the others stay there and let them come. What is not led by a tactic (no
safe one, the tuning ``tactics`` off, no room) goes on as before.
"""

from __future__ import annotations

import logging
import math
from collections import Counter

from l2_client.tools.data import item_data

from ..knowledge import Point
from ..rooms.map import Room
from ..rooms.table import mob as kind_of
from .accord import AGAIN, PartyAccord, heard
from .director import Choice, TacticDirector
from .facts.pack import PackProfile
from .facts.party import PartyProfile, Seat
from .facts.place import RoomPlace
from .facts.situation import Situation
from .maneuvers import can
from .maneuvers.hold import FRESH_S, NEAR, Hold
from .maneuvers.lure import NEARER, SEES, STRIKES_FROM, Lure
from .tactic import Tactic

log = logging.getLogger(__name__)

#: the places of a room are looked for again after so long
PLACES_S = 120.0
#: ... and after this long when no corridor was found
NO_PLACE_S = 10.0
#: the members are at the place within this distance; nobody is waited for longer than this
GATHERED, WAITS_S = 400.0, 15.0
#: from the word to the first step: they have to read it; a line that does not show in the chat is waited for so long (other
#: lines may go before it, and only so many go out in a minute); the same line not again for so long
READS_S, TYPES_S, SAY_AGAIN_S = 3.0, 60.0, 600.0
#: who leads is out of sight in the room for so long before the others go after it: the way there, the blow and the way back
AWAY_S = 40.0
#: a leader hit on the way back is helped at once below this share of HP, else at the place
HELPED_HP = 0.5
#: the place counts for who is within this of it
OURS = 1500.0
#: nobody goes for a monster with others beside it for so long: one of them may walk off
APART_S = 12.0
#: ... and when we could not bear all that come, for this long before the room is given up
PARTS_S = 45.0
#: for a plan for more than one: those within this of the lured one come with it, the first that sees us ends the way in
BESIDE = 250.0
#: such a wait not gone on with for so long is over: the next one begins anew
CROWD_S = 15.0
#: how far a struck monster calls its kin when its table does not say; the size of its body
HELP, BODY = 300.0, 20.0
#: one brought from the room is left alone until it is this near to one of us at the place, or for so long: struck earlier
#: it calls the calm ones it still walks past
MEETS, COMES_S = 150.0, 6.0
#: after so many monsters that did not come we fight as before for a while
TRIES, WITHOUT_S = 3, 300.0
#: the HP of the members is told in steps: a new situation only when it changes by this much
STEP_HP = 100


def kind_help(kind) -> float:
    """How far from a struck monster its kin comes to help."""
    return (kind.help if kind is not None else HELP) + BODY


def _from_way(at: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    """How near one passes to a point on the straight way from ``a`` to ``b``."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    long = dx * dx + dy * dy
    t = min(max(((at[0] - a[0]) * dx + (at[1] - a[1]) * dy) / long, 0.0), 1.0) if long else 0.0
    return math.dist(at, (a[0] + t * dx, a[1] + t * dy))


class TacticRunner:
    """One for a character."""

    #: a leader who waits at the place by the plan is given so long before another one begins
    PATIENCE_S = 90.0

    def __init__(self, rooms, session):
        self.rooms, self.session = rooms, session
        self.director = TacticDirector()
        self.accord = PartyAccord(session)
        self.choice: Choice | None = None
        self.note = ""
        #: the monster to begin with where they stand, 0: the nearest
        self.first = 0
        self._place: tuple[int, float, RoomPlace] | None = None
        self._room = 0
        self._fight = None
        self._fails, self._without = 0, 0.0
        self._waits_since = self._said_at = 0.0
        #: plan (outside or not) -> when it was last told in full; the plan told last
        self._said: dict[bool, float] = {}
        self._told: str = ""
        self._led_away = 0.0
        #: since when they stand together, and when that was last seen
        self._crowd = 0.0, 0.0
        self._journal: tuple[int, str] = (0, "")
        #: monster -> since when it is left alone on its way to us
        self._on_way: dict[int, float] = {}

    @classmethod
    def of(cls, rooms, session) -> TacticRunner:
        """The runner of a character: it lives with the keeper of the rooms, a play is made anew for every word."""
        if rooms is None:
            return cls(None, session)
        if not isinstance(getattr(rooms, "tactics", None), cls):
            rooms.tactics = cls(rooms, session)
        return rooms.tactics

    # -- what goes on -----------------------------------------------------------------------------------------------

    def tick(self, play, now: float) -> None:
        """Hear the plan, learn from a fight that is over, forget what belongs to another room."""
        if not play.tuning.get("tactics"):
            self.accord.forget()
            self.choice = None
            return
        self.accord.listen(now, play.where, self._out_of_the_room)
        room = self.rooms.room.id if self.rooms.room is not None else 0
        if play.way == "lead" and room != self._room:
            self._room, self.choice, self._fails, self._without = room, None, 0, 0.0
            self._crowd = 0.0, 0.0
            self.accord.forget()
        fight, self._fight = self._fight, self.rooms.fight
        if fight is not None and fight is not self._fight and self.choice is not None \
                and self.choice.played[0] is not None:
            self.director.learn(fight.low + 1.0 - fight.start, fight.lost, fight.together)

    def _out_of_the_room(self, spot: Point) -> Point:
        """The place in the corridor for a plan told from inside a room: nobody waits among the monsters."""
        room_map = self.rooms.map if self.rooms is not None else None
        if room_map is None or room_map.room_of(spot.x, spot.y) is None:
            return spot
        return next((s.point for s in room_map.safe_spots(spot) if room_map.room_of(s.point.x, s.point.y) is None), spot)

    def frame(self, play, now: float) -> Hold | None:
        """The place we hold now, ``None``: everybody fights where the monsters are."""
        plan = self.accord.plan
        if not play.in_rooms or not play.tuning.get("tactics") or plan is None or not plan.outside or plan.spot is None \
                or self.session.distance(plan.spot.x, plan.spot.y) > OURS:
            return None
        if play.way == "lead":
            return Hold(plan.spot)
        # until who leads says to go in, whatever monsters are left; or it stays in there, or went elsewhere
        lead = play.where(play.member_id(play.leader))
        if lead is None:
            return None
        if math.dist(lead[:2], (plan.spot.x, plan.spot.y)) <= GATHERED:
            self._led_away = 0.0
        else:
            self._led_away = self._led_away or now
        return Hold(plan.spot) if not self._led_away or now - self._led_away <= AWAY_S else None

    def waits(self, at: tuple[float, float], now: float) -> bool:
        """Whether one who leads and stands there is busy with the plan: waits at the place, or is in for a monster."""
        plan = self.accord.plan
        if plan is None or not plan.outside or plan.spot is None:
            return False
        far = plan.spot.distance(*at)
        return far <= GATHERED or far <= OURS and now - (self._led_away or now) <= AWAY_S

    def beyond(self, play, mobs: set[int], now: float) -> set[int]:
        """Those of the monsters that are not to be fought: they are not at our place yet."""
        frame = self.frame(play, now) if self.rooms is not None else None
        if frame is None:
            self._on_way = {}
            return set()
        out, ours, idle = set(), None, {}
        self._on_way = {m: t for m, t in self._on_way.items() if m in mobs}
        for m in mobs:
            e = play._entry(m)
            who, hit_at = play.on_party.get(m, (0, 0.0))
            if self._brings(play, who):
                hit_at = 0.0  # it is on its way to us: whoever runs to meet it wakes the others in the room
            if not frame.lets((e["x"], e["y"]) if e else None, hit_at, now):
                out.add(m)
                continue
            if ours is None:
                ours = [x for x in self.rooms.near(self.rooms.mates()) if frame.spot.distance(*x.at) <= NEAR]
                engaged = self.rooms.engaged(now)
                idle = {o: x for o, x in self.rooms.monsters().items() if o not in engaged | mobs}
            if e and self._still_comes(play, m, e, play.on_party.get(m, (0, 0.0)), ours, idle, now):
                out.add(m)
        return out

    def _still_comes(self, play, mob: int, entry: dict, hit: tuple[int, float], ours: list, idle: dict[int, dict],
                     now: float) -> bool:
        """
        Whether a monster is on its way to us still past others that would come at the first blow on it. One that hits
        anybody but the leader who brings it, or does not come nearer, is fought all the same.
        """
        who, hit_at = hit
        at, lead = (entry["x"], entry["y"]), play.session.char.object_id if play.way == "lead" else play.member_id(play.leader)
        if any(math.dist(at, x.at) <= MEETS for x in ours):
            return False
        if now - hit_at <= FRESH_S and (who != lead or any(x.member.object_id == lead and x.hp < HELPED_HP
                                                           for x in self.rooms.mates())):
            return False
        near = kind_help(self._kind(mob, entry))
        if not any(math.dist(at, (o["x"], o["y"])) <= near for o in idle.values()):
            return False
        return now - self._on_way.setdefault(mob, now) < COMES_S

    def _brings(self, play, who: int) -> bool:
        """Whether the one hit is the leader on the way back with a monster, and strong enough to get here."""
        if play.way == "lead" or not self._led_away or who != play.member_id(play.leader):
            return False
        lead = next((m for m in self.rooms.mates() if m.member.object_id == who), None)
        return lead is not None and not lead.dead and lead.hp >= HELPED_HP

    # -- the one who leads ------------------------------------------------------------------------------------------

    def _kind(self, oid: int, entry: dict):
        return kind_of(entry.get("npc_id") or getattr(self.session.npcs.get(oid), "npc_id", 0) or 0)

    def living(self, room: Room) -> dict[int, dict]:
        """The living monsters of a room we see."""
        return {m: e for m, e in self.rooms.monsters().items() if self.rooms.map.room_of(e["x"], e["y"]) == room}

    def situation(self, play, room: Room, now: float) -> Situation | None:
        """The room, the monsters in it now and us; ``None`` when that cannot be told."""
        kinds = Counter(k for m, e in self.living(room).items() if (k := self._kind(m, e)) is not None)
        if not kinds:
            return None
        self._read_place(room, now)
        c, seats = self.session.char, []
        for m in self.rooms.near(self.rooms.mates()):
            who, own = m.member, m.member.object_id == c.object_id
            get = lambda name: float(getattr(c, name, 0) or 0) if own else 0.0
            seats.append(Seat(m.class_id, who.level, who.object_id, self._weapon(who.object_id),
                              round(who.max_hp / STEP_HP) * STEP_HP if who.max_hp > 1 else 0.0, 0.0,
                              round(get("p_atk"), -1), round(get("p_atk_spd"), -1), round(get("p_def"), -1)))
        here = self.rooms.map.room_of(*self.session.position[:2])
        inside = self.accord.plan is not None and not self.accord.plan.outside and here == room
        pack = PackProfile(tuple(sorted(kinds.items(), key=lambda k: k[0].npc_id)), sum(room.respawn_s) / 2)
        spot, living = self._corridor(), self.living(room)
        comes = min((self._company(m, living, spot) for m in living), default=None) if spot is not None else None
        return Situation(PartyProfile.of(seats), self._place[2], pack, entered=inside, comes=comes,
                         risk=self.rooms.comfort.risk)

    def _corridor(self) -> Point | None:
        """The place in the corridor of our room, if there is one."""
        return next((p.point for p in self._place[2].places() if p.kind == "corridor" and p.point is not None), None) \
            if self._place is not None else None

    def _read_place(self, room: Room, now: float) -> None:
        """
        The places to fight at. The corridor does not move: once found it stays known, wherever the character stands and
        whatever stands in the way now. Without it every tactic is one among the whole room (game of 2026-12-25: a room
        of eight refused from its door, where 47 % of HP and more were to be left in the corridor).
        """
        known = self._place if self._place is not None and self._place[0] == room.id else None
        outside = lambda p: any(x.kind == "corridor" for x in p.places())
        if known is not None and now - known[1] <= (PLACES_S if outside(known[2]) else NO_PLACE_S):
            return
        start = Point(*map(int, self.session.position))
        place = RoomPlace.of(room, self.rooms._ways_out(start))
        if not outside(place) and known is not None and outside(known[2]):
            place = known[2]
        elif not outside(place):
            # none without passing a monster: we stand among them already, the way back out is the one we came
            place = RoomPlace.of(room, self.rooms.map.safe_spots(start))
        self._place = room.id, now, place

    def _weapon(self, who: int) -> str:
        """What one of us has in hand, as everybody sees it."""
        s = self.session
        if who == s.char.object_id:
            doll = getattr(s.char, "paperdoll_display", None) or {}
            item = doll.get("RHAND", 0) or doll.get("RHAND2", 0)
        else:
            item = s.player_info.get(who, {}).get("weapon") or 0
        return item_data.get_weapon_type(item) if item else ""

    def lead(self, play, now: float, stop) -> bool:
        """
        Out of a fight, with a monster to begin with: whether the tactic takes this tick. ``False``: hit the nearest
        one where it stands, as ever, or :attr:`first`.
        """
        self.first = 0
        room = self.rooms.room if self.rooms is not None else None
        if not play.tuning.get("tactics") or room is None or now < self._without or len(self.rooms.near(self.rooms.mates())) < 2:
            return False
        s = self.situation(play, room, now)
        if s is None:
            return False
        self.choice = self.director.review(s, can)
        self._note_choice(room)
        if self.choice.tactic is not None:
            self.rooms.accept(room)
        tactic, spot = self.choice.tactic or self._careful(room), self._corridor()
        if tactic is None and s.comes and spot is not None:
            # too many only because they stand together now: out of their sight until they part, before the room is given up
            if self._crowded(now) < PARTS_S:
                self.note = "waits until they part"
                Hold(spot).step(play, now, stop)
                return True
        if tactic is None:
            if room.id != self.rooms.fixed and self.rooms.refuse(room, now):
                self._goes_in(play, now)
                self.note = f"does not begin here ({self.choice.refused})"
                return True
            tactic = self._careful(room)  # a member keeps us here
        if tactic is None:
            self._goes_in(play, now)
            return False
        if tactic.place.kind != "corridor" or tactic.place.point is None:
            self._tell(play, tactic, now)
            return self._where_they_stand(play, tactic, room, now)
        return self._from_the_corridor(play, tactic, room, now, stop)

    def _crowded(self, now: float) -> float:
        """How long we wait for them to part; from the beginning after something else came between."""
        since, last = self._crowd
        self._crowd = since if since and now - last <= CROWD_S else now, now
        return now - self._crowd[0]

    def _careful(self, room: Room) -> Tactic | None:
        """
        Nothing is safe here, by a forecast that errs. Where one monster leaves us standing, or a player keeps us in the
        room, the most careful tactic is played, never the nearest monster without any.
        """
        if self.choice.careful is None:
            return None
        tactic, rating = self.choice.careful
        return tactic if rating.low > 0.0 or room.id == self.rooms.fixed else None

    def _where_they_stand(self, play, tactic: Tactic, room: Room, now: float) -> bool:
        """
        In the room, too, one with others beside it comes after one that stands apart: the nearest of three calm ones
        brought the other two at the first blow (2026-12-25).
        """
        mob, more = self._which(play, room, tactic, now, Point(*map(int, self.session.position)))
        if mob and more and self._crowded(now) < APART_S:
            self.note = "waits until one stands apart"
            return True
        self.first, self._crowd = mob, (0.0, 0.0)
        return False

    def _from_the_corridor(self, play, tactic: Tactic, room: Room, now: float, stop) -> bool:
        s, spot = self.session, tactic.place.point
        mates = self.rooms.near(self.rooms.mates())
        # how much HP is enough the keeper has said already: two lines for it sat the tank down and up again
        if s.world.sitting:
            self.rooms.sit(False, now)
            self.note = "gets up"
            return True
        hold = Hold(spot)
        if hold.step(play, now, stop):
            self.note, self._waits_since = "goes to the corridor", 0.0
            return True
        # the others take for the place where we stand when they read it
        self._tell(play, tactic, now)
        self._waits_since = self._waits_since or now
        late = [m for m in mates[1:] if spot.distance(*m.at) > GATHERED]
        if not self._read(now) or late and now - self._waits_since < WAITS_S:
            self.note = "waits for the party in the corridor"
            return True
        mob, more = self._which(play, room, tactic, now)
        if not mob:
            return False
        if more:
            # they walk about: a moment later one may stand apart
            if self._crowded(now) < APART_S:
                self.note = "waits until one stands apart"
                return True
        self._crowd = 0.0, 0.0
        kind = self._kind(mob, play._entry(mob) or {})
        lure = Lure(mob, spot, bool(kind is not None and kind.aggro))
        self.note, self._waits_since = f"lures {getattr(kind, 'name', mob)}", 0.0
        log.info("Lures %s to the corridor", getattr(kind, "name", mob))
        if not lure.step(play, now, stop):
            return False
        if lure.done == "came":
            self._fails = 0
            # another one may have been nearer to the way
            play.pull, play._pull_at, play._pulled_back = lure.came or mob, now, True
        elif lure.done == "no":
            self._fails += 1
            play._give_up(mob, now, "does not follow")
            if self._fails >= TRIES:
                self._fails, self._without = 0, now + WITHOUT_S
                self._goes_in(play, now)
        s.journal.write({"kind": "lure", "status": "note", "target": mob, "came": lure.done, "who": lure.came,
                         "room": room.id})
        return True

    def _read(self, now: float) -> bool:
        """
        Whether the others had time to read our last word: it is typed first, some seconds after it was thought of. Before
        it shows they know no plan and go after us (trial of 2026-12-27: two followed the tank into the room, one died).
        """
        if now - self._said_at >= TYPES_S:
            return True
        shown = next((line["time"] for line in reversed(list(getattr(self.session, "chat", ())))
                      if line["own"] and line["channel"] == "party" and line["time"] >= self._said_at
                      and heard(str(line["text"])) is not None), None)
        return shown is not None and now - shown >= READS_S

    def _which(self, play, room: Room, tactic: Tactic, now: float, spot: Point | None = None) -> tuple[int, int]:
        """
        The monster to begin with, led to the ``spot`` (else the place of the tactic), and how many come along beyond
        those we mean to take: the one with the fewest of these, then who brings as many as we mean to take, an aggressive
        one before a calm one, the nearest.
        """
        living = self.living(room)
        best = []
        for m, e in living.items():
            if play._skip.get(m, 0.0) > now or not self.rooms.may_pull(m, now) or not self.session.noticed(m, now):
                continue
            kind = self._kind(m, e)
            come = self._company(m, living, spot or tactic.place.point) + 1
            beside = sum(math.dist((o["x"], o["y"]), (e["x"], e["y"])) <= BESIDE for o in living.values())
            best.append((max(come - tactic.amount.count, 0), max(tactic.amount.count - min(come, beside), 0),
                         not (kind is not None and kind.aggro), self.session.distance(e["x"], e["y"]), m))
        if not best:
            return 0, 0
        more, *_, mob = min(best)
        return mob, more

    def _company(self, mob: int, living: dict[int, dict], spot: Point) -> int:
        """
        How many come along when a monster is led to the spot. The server's rules: an aggressive one comes for who it sees
        near, on the way there too; a monster calls its kin only once it was struck (``AttackableAI.onActionAggression``).
        """
        e, kind = living[mob], self._kind(mob, living[mob])
        wild = kind is not None and bool(kind.aggro)
        far = max(spot.distance(e["x"], e["y"]), 1.0)
        step = min((SEES - NEARER if wild else STRIKES_FROM) / far, 1.0)
        stands = e["x"] + (spot.x - e["x"]) * step, e["y"] + (spot.y - e["y"]) * step
        out = 0
        for m, o in living.items():
            other = self._kind(m, o)
            if m == mob or other is None:
                continue
            at = o["x"], o["y"]
            sees = other.aggro and _from_way(at, (spot.x, spot.y), stands) <= SEES
            out += bool(sees or not wild and math.dist(at, (e["x"], e["y"])) <= kind_help(kind))
        return out

    def _tell(self, play, tactic: Tactic, now: float) -> None:
        line = self.accord.agree(tactic, now)
        if line:
            self._say(play, line, self.accord.outside(), now)

    def _goes_in(self, play, now: float) -> None:
        """No tactic any more: those who were told to wait outside have to know."""
        if self.accord.outside():
            self._say(play, AGAIN[False], False, now)
        self.accord.forget()

    def _say(self, play, line: str, outside: bool, now: float) -> None:
        """The whole plan the first time, a word or two when it comes back; never the same twice in a row."""
        if play.say is None or not play.members():
            return
        fresh = now - self._said.get(outside, -1e9) < SAY_AGAIN_S
        if fresh and line == self._told:
            return
        self._told, self._said_at = line, now
        if not fresh:
            self._said[outside] = now
        play.say(AGAIN[outside] if fresh else line, holds=lambda: self.accord.outside() == outside)

    def _note_choice(self, room: Room) -> None:
        text = "\n".join(self.choice.journal())
        if (room.id, text) != self._journal:
            self._journal = room.id, text
            self.session.journal.write({"kind": "tactic", "status": "note", "room": room.id, "why": self.choice.journal()})
            log.info("Tactic for room %d: %s", room.id, text)

    # -- the others -------------------------------------------------------------------------------------------------

    def follow(self, play, now: float, stop) -> bool:
        """Whether a member stays at the place while the one who leads is in the room for the next monster."""
        frame = self.frame(play, now) if self.rooms is not None and play.in_rooms else None
        if frame is None or not self._led_away:
            return False
        frame.step(play, now, stop)
        self.note = frame.note
        return True

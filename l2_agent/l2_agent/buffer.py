"""
A buffer in a window beside the main character (Blade Dancer, Sword Singer, a buffing mystic): it follows the main
character, stands where the monsters leave it alone while the main one hunts, and buffs it when it comes over.

States, one step per serving (never waits):

* ``follow``: the main character is on the move: keep 300-600 behind it;
* ``to_spot`` / ``parked``: the main character hunts round a place: walk to the parking spot the pilot found for it
  (``l2_agent.parking``) and sit there;
* ``near``: no safe spot round the hunt: stay close to the main character instead;
* ``defend``: attacked: stand up, drink a potion when hurt, run to the main character and call it; the spot is
  marked unsafe so the next one is chosen elsewhere;
* ``buffing``: the main character came over for its buffs (``l2_agent.buffrun``): cast the set
  (``l2_agent.buffsets``), dances and songs once it is in the party, then leave the party;
* ``trip``: the main character jumped (a gatekeeper, a Scroll of Escape; the pilot knows which,
  :class:`l2_agent.pilot.Departure`): make the same jumps after it (``l2_agent.windowtrip``);
* ``stranded``: a jump could not be made (no adena for the fare, no scroll, no way to the gatekeeper): wait, try again
  after a while; the main character meanwhile goes nowhere it would have to jump to (``l2_agent.escort``);
* ``far``: the main character is out of reach on foot: wait where it is;
* ``dead``: back to town after a while.

An invitation of the main character is taken, one of anybody else turned down after a moment; so is its trade (the
adena and scrolls it hands over for the fares), pressed OK once it put its things in and pressed OK itself.
"""

from __future__ import annotations

import logging
import math
import random
import time

from l2_client import packets

from . import buffsets
from .buffsets import TARGET_RANGE, Buff
from .equipment import LESSER_HEALING_POTION
from .knowledge import Point
from .parking import place
from .walker import STUCK, Walker
from .windowtrip import DONE as TRIP_DONE
from .windowtrip import FAILED as TRIP_FAILED
from .windowtrip import Trip

log = logging.getLogger(__name__)

#: how far behind the main character a buffer follows
FOLLOW_NEAR, FOLLOW_FAR = 300.0, 600.0
#: the main character farther than this: out of reach (it teleported)
FAR = 6000.0
#: sit down this long after arriving at the spot
SIT_AFTER_S = (2.0, 9.0)
#: potions: below this share of HP, at most this often
POTION_AT, POTION_EVERY_S = 0.55, 15.0
#: a party skill is cast this close to the main character (its 1000 reach needs a clear line as well)
PARTY_SIGHT = 250.0
#: still attacked this long beside the main character (it does not help): run off, this far from the attackers
FLEE_AFTER_S, FLEE_FAR = (15.0, 25.0), 1500.0
POTIONS = (1539, 1061, LESSER_HEALING_POTION)  # greater, normal, lesser healing potion
#: dead: ask for the town this long after
REVIVE_AFTER_S = (8.0, 25.0)
#: ready for the main character with at least this share of MP
READY_MP = 0.4
#: a cast not seen starting this long after it was asked for is given up
CAST_START_S = 2.0
#: getting up takes the server this long: a skill sent before it ends is refused without a word
STAND_UP_S = 2.5
#: someone else's invitation is turned down after this long
DECLINE_AFTER_S = (2.0, 6.0)
#: a stranded buffer tries the jumps again after this long
STRANDED_AGAIN_S = (240.0, 420.0)

FOLLOW, TO_SPOT, PARKED, NEAR, DEFEND, FAR_AWAY, DEAD = "follow", "to_spot", "parked", "near", "defend", "far", "dead"
TRIP, STRANDED = "trip", "stranded"
BUFFING = "buffing"


class BufferPlay:
    """What a buffer window does each time it is served."""

    def __init__(self, window, pilot, rng: random.Random | None = None):
        self.window = window
        self.pilot = pilot
        self.session = window.session
        self.rng = rng or random.Random(f"{window.account}/{time.time()}")
        self.walker = Walker(self.session, pilot.geo, pilot.pool)
        self.state = FOLLOW
        self.spot: Point | None = None
        self._sit_at: float | None = None
        self._stood_at = 0.0
        self._potion_at = 0.0
        self._defend_since = 0.0
        self._flee_after = self.rng.uniform(*FLEE_AFTER_S)
        self._fleeing = 0
        self._flee_to: Point | None = None
        self._dead_at: float | None = None
        self._attacked_spot: Point | None = None
        #: the request of the main character being answered, the skills of it left, the cast under way
        self._request = None
        self._queue: list[Buff] = []
        self._sent: tuple[int, float] | None = None
        self._targeted = False
        self._joined = False
        #: the main character's jumps made after it (``pilot.lead.jumps`` when with it), the trip under way, and
        #: whether a jump failed (when to try again)
        self.jumps = pilot.lead.jumps
        self.trip: Trip | None = None
        self.stranded = False
        self._again_at = 0.0
        self._trade_ok_at = 0.0
        self._pressed = None
        #: counters for the status and the tests
        self.attacked = 0
        self.potions = 0
        self.casts = 0
        self.failed_casts = 0
        self.trips = 0
        self.trades = 0

    @property
    def index(self) -> int:
        return self.pilot.windows.index(self.window)

    def describe(self) -> dict:
        return {"role": "buffer", "state": self.state,
                "spot": [self.spot.x, self.spot.y, self.spot.z] if self.spot else None, "attacked": self.attacked,
                "potions": self.potions, "casts": self.casts, "failed_casts": self.failed_casts,
                "trips": self.trips, "trades": self.trades, "jumps": self.jumps,
                "offer": [b.skill_id for b in self.offer]}

    @property
    def offer(self) -> list[Buff]:
        """The set this buffer casts on its main character (what it knows of it)."""
        known = {int(sk["id"]) for sk in self.session.char.skills if not sk.get("passive")}
        main = self.pilot.main
        mystic = main is not None and main.world is not None and main.char.class_id in buffsets.MYSTIC_CLASSES
        return buffsets.for_class(known, mystic)

    @property
    def ready(self) -> bool:
        """Parked (or close to the main character) with MP enough for its set."""
        char = self.session.char
        return self.state in (PARKED, NEAR) and bool(char.max_mp) and char.cur_mp / char.max_mp >= READY_MP

    # ------------------------------------------------------------------
    # A step
    # ------------------------------------------------------------------

    def step(self, now: float) -> None:
        s = self.session
        if s.world.dead:
            self._dead(now)
            return
        self._dead_at = None
        self._answer_invite(now)
        self._answer_trade(now)
        if self.pilot.trading == self.window.account:  # it comes over to trade: wait for it where it stands
            self.walker.stop()
            return
        attackers = {oid: m for oid, m in s.world.char.radar.entries.items() if m.get("attacking_me_until", 0.0) > now}
        if attackers:
            self._defend(now, attackers)
            return
        lead = self.pilot.lead
        main = lead.position()
        if main is None:
            return
        request = self.pilot.request
        if request is not None and self.pilot.done.get(self.window.account) != request["id"]:
            self._buff(now, request, main)
            return
        if self._request is not None:
            self._finish(now)
        if self._serve(now, main):
            return
        if self._journey(now, main):
            return
        if s.distance(main.x, main.y) > FAR:
            self._set(FAR_AWAY)
            self.walker.stop()
            return
        centre = lead.centre(now)
        if centre is None:
            self._follow(now, main)
            return
        spot = self.pilot.spot_for(centre, now)
        if spot is None:
            if self.pilot.no_spot(centre):
                self._set(NEAR)
                self._keep_close(now, main)
            else:
                self._follow(now, main)  # still being found
            return
        self._park(now, place(spot, self.index, random.Random(f"{self.window.account}/{spot}")))

    def _serve(self, now: float, main: Point) -> bool:
        """What another kind of helper does for its main character besides the buffs; ``True`` while it does."""
        return False

    # ------------------------------------------------------------------
    # After the main character's jumps
    # ------------------------------------------------------------------

    def _journey(self, now: float, main: Point) -> bool:
        """Make the main character's jumps after it; ``True`` while that takes the step."""
        lead, s = self.pilot.lead, self.session
        self.jumps = max(self.jumps, lead.dropped)
        if self.trip is not None:
            state = self.trip.step(now)
            if state == TRIP_DONE:
                self.jumps += self.trip.done
                self.trip = None
                return False
            if state == TRIP_FAILED:
                self.jumps += self.trip.done
                self.trip = None
                self.stranded = True
                self._again_at = now + self.rng.uniform(*STRANDED_AGAIN_S)
                self._set(STRANDED)
                return True
            more = lead.since(self.jumps + len(self.trip.legs))
            if more:
                self.trip.add(more)
            return True
        if self.jumps >= lead.jumps:
            self.stranded = False
            return False
        if s.distance(main.x, main.y) <= FOLLOW_FAR * 2:  # with it already (it came back, or the jump was short)
            self.jumps, self.stranded = lead.jumps, False
            return False
        if self.stranded and now < self._again_at:
            self._set(STRANDED)
            return True
        self.stranded = False
        self.trips += 1
        self.walker.stop()
        self.trip = Trip(s, self.walker, lead.since(self.jumps), self.rng)
        self._set(TRIP)
        self.trip.step(now)
        return True

    def _answer_trade(self, now: float) -> None:
        """The main character's trade: take it; press OK once it put its things in and pressed OK."""
        s, main = self.session, self.pilot.main
        own = main.char.object_id if main is not None and main.world is not None else None
        request = s.trade_request
        if request is not None and s.trade is None:
            if request[0] == own:
                s.send(packets.build_answer_trade_request(True))
                s.trade_request = None
            elif now - request[1] >= self.rng.uniform(*DECLINE_AFTER_S):
                s.send(packets.build_answer_trade_request(False))
                s.trade_request = None
        trade = s.trade
        if trade is None or trade.partner_id != own:
            return
        if trade.other_ok and trade.other and not trade.own_ok and now - self._trade_ok_at > 2.0:
            s.send(packets.build_trade_done(True))
            self._trade_ok_at = now
            if self._pressed is not trade:
                self._pressed = trade
                self.trades += 1
            log.info("Buffer takes %s from the main character", [(i.get("item_id"), i.get("count")) for i in trade.other])

    def _set(self, state: str) -> None:
        if state != self.state:
            log.info("Buffer: %s -> %s", self.state, state)
            self.state = state

    def _follow(self, now: float, main: Point) -> None:
        self._set(FOLLOW)
        self._sit_at = None
        dist = self.session.distance(main.x, main.y)
        if dist > FOLLOW_FAR or self.walker.busy:
            if dist > FOLLOW_FAR:
                x, y, _ = self.session.position
                keep = self.rng.uniform(FOLLOW_NEAR, (FOLLOW_NEAR + FOLLOW_FAR) / 2)
                share = keep / max(dist, 1.0)
                self.walker.go(Point(int(main.x + (x - main.x) * share), int(main.y + (y - main.y) * share), main.z),
                               arrive=80.0)
            self.walker.step(now)

    def _keep_close(self, now: float, main: Point) -> None:
        if self.session.distance(main.x, main.y) > FOLLOW_FAR:
            self.walker.go(main, arrive=FOLLOW_NEAR)
        if self.walker.busy:
            self.walker.step(now)
        else:
            self._sit_down(now)

    def _park(self, now: float, target: Point) -> None:
        s = self.session
        if s.distance(target.x, target.y) > 90 and self.walker.state != STUCK:
            self._set(TO_SPOT)
            self.spot = target
            self._sit_at = None
            self.walker.go(target, arrive=50.0)
            self.walker.step(now)
            return
        if self.state != PARKED:
            self._set(PARKED)
            self.spot = target
            self._sit_at = now + self.rng.uniform(*SIT_AFTER_S)
        self._sit_down(now)

    def _sit_down(self, now: float) -> None:
        s = self.session
        if self._sit_at is None:
            self._sit_at = now + self.rng.uniform(*SIT_AFTER_S)
        if now >= self._sit_at and not s.world.sitting and (s.motion is None or s.motion.arrived(now)):
            s.send(packets.build_request_action_use(0))
            self._sit_at = now + 30.0  # not again at once if the server says no

    # ------------------------------------------------------------------
    # Buffing
    # ------------------------------------------------------------------

    def _answer_invite(self, now: float) -> None:
        s = self.session
        invite = s.party_invite
        if not invite:
            return
        main = self.pilot.main
        name = main.conn.character_name if main is not None and main.conn is not None else ""
        if (invite.get("name") or "").lower() == name.lower():
            s.send(packets.build_answer_join_party(True))
            s.party_invite = None
            self._joined = True
        elif now - invite["received"] >= self.rng.uniform(*DECLINE_AFTER_S):
            s.send(packets.build_answer_join_party(False))
            s.party_invite = None
            log.info("Buffer turns down the invitation of %s", invite.get("name"))

    def _buff(self, now: float, request: dict, main: Point) -> None:
        """Cast the set on the main character, one skill after the other."""
        s = self.session
        if self._request is not request:
            self._request = request
            wanted = {b.skill_id for b in request["wanted"]}
            self._queue = [b for b in self.offer if b.skill_id in wanted]
            self._sent, self._targeted = None, False
            self._set(BUFFING)
        if not self._queue:
            self.pilot.done[self.window.account] = request["id"]
            self._finish(now)
            return
        b = self._queue[0]
        # a dance reaches the party only in sight of the dancer (the server checks it on the geodata): it comes close,
        # where no rock or slope stands between them, as dancers stand beside their party
        reach = PARTY_SIGHT if b.party else TARGET_RANGE - 100
        if s.distance(main.x, main.y) > reach:
            self.walker.go(main, arrive=reach / 2 if b.party else reach - 200)
            self.walker.step(now)
            return
        if self.walker.busy:
            self.walker.stop()
        if b.party and not self._in_party():
            return  # the invitation comes
        if not self._on_its_feet(now):
            return
        if not b.party and not self._targeted:
            x, y, z = s.position
            s.send(packets.build_action(request["target"], int(x), int(y), int(z)))
            self._targeted = True
            return
        if now < s.world.cast_until:
            return
        if self._sent is not None and self._sent[0] == b.skill_id:
            started = s.world.cast_until > self._sent[1]
            if started or now - self._sent[1] > CAST_START_S:
                self._queue.pop(0)
                self._sent = None
                if started:
                    self.casts += 1
                else:
                    self.failed_casts += 1
                    self.pilot.failed[b.skill_id] = now
                    self._targeted = False  # the target may have been lost: choose it again
            return
        s.send(packets.build_use_skill(b.skill_id))
        self._sent = (b.skill_id, now)

    def _on_its_feet(self, now: float) -> bool:
        """Gets up; ``True`` when it stands and can cast."""
        if self.session.world.sitting:
            if now - self._stood_at > STAND_UP_S:
                self.session.send(packets.build_request_action_use(0))
                self._stood_at = now
            return False
        return now - self._stood_at >= STAND_UP_S

    def _in_party(self) -> bool:
        party = self.session.party
        main = self.pilot.main
        return party is not None and main is not None and (
            party.leader_id == main.char.object_id or main.char.object_id in party.members)

    def _finish(self, now: float) -> None:
        """The set is cast (or the main character gave up): leave the party it was taken into."""
        s = self.session
        if s.party is not None and self._in_party():
            s.send(packets.build_withdraw_party())
        self._request, self._queue, self._sent = None, [], None
        self._joined = False
        self._set(FOLLOW)

    # ------------------------------------------------------------------
    # Trouble
    # ------------------------------------------------------------------

    def _defend(self, now: float, attackers: dict[int, dict]) -> None:
        s = self.session
        if self.state != DEFEND:
            self.attacked += 1
            names = [m.get("name") for m in attackers.values()]
            log.info("Buffer attacked by %s at %s: runs to the main character", names, s.position)
            here = Point(*s.position)
            if self.state in (PARKED, TO_SPOT, NEAR) and self._attacked_spot is None:
                self._attacked_spot = here
                self.pilot.ban(here)
            self.pilot.call_for_help(self.window, list(attackers))
            self._defend_since, self._fleeing = now, 0
            self._flee_after = self.rng.uniform(*FLEE_AFTER_S)
        self._set(DEFEND)
        self._sit_at = None
        char = s.char
        if char.max_hp and char.cur_hp / char.max_hp < POTION_AT and now - self._potion_at >= POTION_EVERY_S:
            for item_id in POTIONS:
                items = s.items_of(item_id)
                if items:
                    s.send(packets.build_use_item(items[0]["object_id"]))
                    self._potion_at = now
                    self.potions += 1
                    log.info("Buffer drinks a potion at %.0f%% HP", 100 * char.cur_hp / char.max_hp)
                    break
        if now - self._defend_since > self._flee_after:
            self._flee(now, attackers)
            return
        main = self.pilot.lead.position()
        if main is not None and s.distance(main.x, main.y) > 120:
            self.walker.go(main, arrive=100.0)
            self.walker.step(now)

    def _flee(self, now: float, attackers: dict[int, dict]) -> None:
        """Nobody helps: run off from the attackers (a monster gives up the chase far from its place)."""
        s = self.session
        if self.walker.busy and self._fleeing and self.walker.goal == self._flee_to:
            self.walker.step(now)
            return
        x, y, z = s.position
        ax = sum(m["x"] for m in attackers.values()) / len(attackers)
        ay = sum(m["y"] for m in attackers.values()) / len(attackers)
        # straight away first, then off to either side if that leads nowhere
        angle = math.atan2(y - ay, x - ax) + (0.0, 1.0, -1.0, 2.0, -2.0)[self._fleeing % 5]
        self._fleeing += 1
        if self._fleeing == 1:
            log.info("Buffer still attacked by %s: runs off", [m.get("name") for m in attackers.values()])
        self._flee_to = Point(int(x + FLEE_FAR * math.cos(angle)), int(y + FLEE_FAR * math.sin(angle)), int(z))
        self.walker.go(self._flee_to, arrive=150.0)
        self.walker.step(now)

    def _dead(self, now: float) -> None:
        self._set(DEAD)
        self.walker.stop()
        if self._dead_at is None:
            self._dead_at = now + self.rng.uniform(*REVIVE_AFTER_S)
        elif now >= self._dead_at:
            self.session.send(packets.build_request_restart_point(0))
            self._dead_at = now + 30.0

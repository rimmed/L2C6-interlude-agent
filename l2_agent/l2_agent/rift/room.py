"""
One room of the Rift for one character: what it lets alone, whether the party stays, and the raid boss. Whom to hit next among
the other monsters is the party play's as anywhere (:class:`..mind.party_play.PartyPlay`); this names the ground.
"""

from __future__ import annotations

import logging

from ..knowledge import Point
from ..raid.permit import CURSE, RaidPermit
from ..raid.roles import RaidRoles
from ..tactics.facts.party import PartyProfile, Seat
from .book import Room, Tier
from .forecast import LOW, RiftForecast, boss_of

log = logging.getLogger(__name__)

#: the server shakes the ground so long before the next jump: nothing new is begun
SHAKES_S = 7.0
#: nothing of the room in sight for so long: a rest
QUIET_S = 3.0
#: the monsters come so long after the party, and the party window tells only by and by where the others are now
SETTLES_S = 12.0
#: a chest is kept off the eyes for so long at a time
CHEST_S = 30.0
#: the tank renews its hate on the boss this often; the others hold their blows at most so long until the boss is on it
TAUNT_EVERY_S, HOLD_FIRE_S = 8.0, 8.0
#: below these shares of MP and HP one sits down between the waves, and gets up at the last one
RESTS_MP, RESTS_HP, RESTED = 0.5, 0.7, 0.95
#: without a healer's MP above the first share the one in front is lost below the second one of its HP
DRY, FALLS = 0.06, 0.35


class RoomFight:
    """What the character does in the room the party is in now."""

    def __init__(self, trip, tier: Tier, room: Room, last: bool, now: float):
        self.trip, self.tier, self.room, self.last = trip, tier, room, last
        self.play, self.session = trip.play, trip.session
        self.roles = RaidRoles(trip)
        self.permit = RaidPermit.of(trip.session)
        self.boss = boss_of(room) if room.boss else None
        self.since = now
        self.jump_at = 0.0
        #: the boss as an object in sight; since when it is fought
        self.oid, self.fight_at = 0, 0.0
        self._seen_at = 0.0
        #: what the leader made of the room, ``None``: it has not looked yet
        self.cast: RiftForecast | None = None

    @property
    def fights_boss(self) -> bool:
        return bool(self.fight_at)

    @property
    def main(self) -> bool:
        """The character is the one who keeps the boss on itself."""
        return self.fights_boss and self.roles.main_tank() == self.session.char.object_id

    def before_jump(self, now: float) -> bool:
        """The ground shakes: what lies there is picked up, nothing new is begun."""
        return 0.0 < self.jump_at - now <= SHAKES_S

    def calm(self, now: float) -> bool:
        """No monster of the room is there (yet, or any more): time for buffs and a rest."""
        return now - self._seen_at > QUIET_S and not self.fights_boss

    def shuns(self, entry: dict) -> bool:
        """A chest: it blows up when it is hit."""
        return any(entry.get("npc_id") == i for i, _ in self.room.chests)

    # -- the steps --------------------------------------------------------------------------------------------------

    def tick(self, now: float) -> str:
        """What the leader does about the room: ``stay``, ``change`` for another one or ``give_up`` the trip."""
        self._ground()
        self._look(now)
        if self.boss is not None and self.boss_dead():
            self._let_go()
        elif self.boss is not None:
            self._boss(now)
        if not self.trip.leads:
            return "stay"
        if now - self.since > SETTLES_S and self._lost():
            return "give_up"
        if self.cast is None:
            self.cast = self.forecast()
            self._note()
            if not self.takes_boss() if self.boss is not None else self.hard():
                return "give_up" if self.last else "change"
        elif self.boss is not None and (self.boss_dead() or not self.takes_boss()) and self.calm(now) \
                and not self.session.world.pending_loot:
            return "give_up" if self.last else "change"  # nothing else lives here
        return "stay"

    def takes_boss(self) -> bool:
        """Whether the party kills the boss before the server takes it away."""
        levels = [m.get("level") or 0 for m in self.roles.everyone().values()]
        return self.boss is not None and self.cast is not None and self.cast.takes_boss and max(levels) <= self.boss.level + CURSE

    def hard(self) -> bool:
        wave = self.cast.waves.get(self.room.number) if self.cast is not None else None
        return wave is not None and wave.low < LOW

    def forecast(self) -> RiftForecast:
        """The tier against those who are here, by what the party window tells."""
        seats = [Seat(m.get("class_id") or 0, m.get("level") or 1, o, "", m.get("max_hp") or 0.0, m.get("max_mp") or 0.0)
                 for o, m in self.roles.alive().items()]
        return RiftForecast.of(PartyProfile.of(seats), self.tier, self.trip.book)

    def leaves(self) -> None:
        """Out of the room, by whatever way."""
        self._let_go()
        self.play.field, self.play._radius = self.trip.field
        self.play._field_from = self.play.field

    # -- the ground -------------------------------------------------------------------------------------------------

    def _ground(self) -> None:
        """The whole room, and no more, is the party's field."""
        a, b, c, d, _, _ = self.room.box
        if self.play.way == "lead":
            middle = Point((a + b) // 2, (c + d) // 2, self.room.at.z)
            if self.play.field != middle:
                self.play.field = self.play._field_from = middle
                self.play._radius = max(b - a, d - c) * 0.75

    def _entries(self) -> dict[int, dict]:
        world = self.session.world
        return {**world._ignored_entries, **world.char.radar.entries}

    def _look(self, now: float) -> None:
        chests = {i for i, _ in self.room.chests}
        for oid, e in self._entries().items():
            npc = self.session.npcs.get(oid)
            if npc is None or npc.dead or not self.room.holds(e["x"], e["y"], e.get("z", self.room.at.z)):
                continue
            if e.get("npc_id") in chests:
                if oid in self.session.world.char.radar.entries:
                    self.session.world.ignore_target(oid, CHEST_S, now)
            elif self.boss is not None and e.get("npc_id") == self.boss.npc_id:
                self.oid = oid
            elif getattr(npc, "attackable", False):
                self._seen_at = now

    def _lost(self) -> bool:
        """The leader's word to end the trip before all lie there: half are down, or nobody heals the one in front any more."""
        us, alive = self.roles.everyone(), self.roles.alive()
        here = {o for o in us if o == self.session.char.object_id or not self.trip.away(o)}
        if len(here & alive.keys()) * 2 <= len(us) and len(us) > 1:
            return True
        if not any(self.roles.role(o, m) == "healer" for o, m in us.items()):
            return False
        share = lambda o, what: us[o].get(f"cur_{what}", 1) / us[o][f"max_{what}"] if us[o].get(f"max_{what}") else 1.0
        front = self.roles.main_tank()
        return not any(share(o, "mp") > DRY for o in self.roles.healers() if o in here) and front in us and share(front, "hp") < FALLS

    # -- the boss ---------------------------------------------------------------------------------------------------

    def boss_dead(self) -> bool:
        return bool(self.oid) and getattr(self.session.npcs.get(self.oid), "dead", False)

    def _boss(self, now: float) -> None:
        """The leader's look decides; the others see that it has begun."""
        seen, play, me = self.play.fight.seen, self.play, self.session.char.object_id
        if not self.oid:
            return
        begun = self.oid in seen.hit or self.oid in seen.on_us
        tank = self.roles.main_tank()
        if not self.fights_boss:
            begins = self.trip.leads and self.takes_boss() and self._ready(now)
            if not (begun or begins) or not self.permit.give(self.boss, now):
                return
            self.fight_at = now
            if begins:
                self.trip.say("boss", boss=self.boss.name)
            log.info("Fights %s", self.boss.name)
        self.permit.give(self.boss, now)
        on = seen.on_us.get(self.oid, (0, 0.0))[0]
        if me != tank and on != tank and now - self.fight_at < HOLD_FIRE_S:
            return
        if play.role != "healer":
            play._unhide(self.oid)
            if play._focus[0] != self.oid:
                play.fight._dirty = True
            play._focus = (self.oid, now + 3.0)
        if me == tank and on in (0, me) and not play.fight.threats(now):
            play.fight.provoke(self.oid, now, TAUNT_EVERY_S)

    def _ready(self, now: float) -> bool:
        share = lambda m, what: m.get(f"cur_{what}", 1) / m[f"max_{what}"] if m.get(f"max_{what}") else 1.0
        return now - self.since > SHAKES_S and all(share(m, "mp") > RESTS_MP and share(m, "hp") > RESTS_HP
                                                   for m in self.roles.everyone().values())

    def _let_go(self) -> None:
        if self.fights_boss:
            self.permit.end()
            self.play._focus = (0, 0.0)
            self.fight_at = 0.0

    def _note(self) -> None:
        wave, cast = self.cast.waves.get(self.room.number), self.cast
        self.session.journal.write({
            "kind": "rift_forecast", "status": "note", "tier": self.tier.number, "room": self.room.number,
            "low": round(wave.low, 2) if wave else None, "wave_s": round(wave.seconds) if wave else None,
            "boss_s": round(min(cast.boss.fight_s, 1e6)), "takes_boss": cast.takes_boss, "party": len(self.roles.alive())})


__all__ = ["RoomFight"]

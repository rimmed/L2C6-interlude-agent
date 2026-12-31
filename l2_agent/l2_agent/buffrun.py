"""
The main character's side of the buffers: between two monsters it runs over to them when its dances, songs or buffs
are about to end, takes them into the party for as long as they dance and sing (buffs on the target need no party),
and goes back to its hunt. It also comes to help a buffer that a monster attacks.

Hung into the hunt (``Hunter.between``) and run only out of a fight: nothing on the character, no live target, no loot.
It waits as the main character does (``Session.wait_until``), and those waits serve the buffers' windows.
"""

from __future__ import annotations

import logging
import random
import time

from l2_client import packets

from .buffsets import MYSTIC_CLASSES, Buff
from .knowledge import Point

log = logging.getLogger(__name__)

#: a dance or song with fewer seconds than this left (drawn anew after each run) is due ...
DUE_S = (15.0, 25.0)
#: ... a buff on the target with fewer than this
DUE_TARGET_S = 90.0
#: between two runs at least (a run that got nothing, e.g. no MP, is not tried again at once)
AGAIN_S = (40.0, 70.0)
#: the walk to the buffers ends this close to them
GATHER_ARRIVE = 350.0
#: seconds for the answers to the invitations, for the casting, for the party to break up
INVITE_S, CAST_S, LEAVE_S = 8.0, 40.0, 6.0
#: a buffer's call for help is answered while it is this fresh, from this close
HELP_FRESH_S, HELP_FROM = 20.0, 3000.0
#: a wanted effect that a run did not bring (a weapon a dance needs, a skill not learned): not due for so long
MISSED_S = 600.0


class BuffRun:
    """Runs over to the buffers when the buffs end, and to a buffer in trouble."""

    def __init__(self, character, pilot, rng: random.Random | None = None, escort=None):
        self.character = character
        #: hands the buffers adena and scrolls for their fares (``l2_agent.escort``), after a run and when they lack
        self.escort = escort
        self.session = character.session
        self.pilot = pilot
        self.rng = rng or random.Random()
        self._seen: dict[int, tuple[float, int]] = {}
        self._next_at = 0.0
        self._due_s = self.rng.uniform(*DUE_S)
        self._missed: dict[int, float] = {}
        self.runs = 0
        self.helped = 0

    # ------------------------------------------------------------------
    # When
    # ------------------------------------------------------------------

    def left(self, now: float) -> dict[int, float]:
        """Seconds left of each effect on the main character (AbnormalStatusUpdate gives them at the moment it came)."""
        out, seen = {}, {}
        for b in getattr(self.session.char, "buffs", []) or []:
            sid, duration = int(b.get("skill_id", 0)), int(b.get("duration", -1))
            at, was = self._seen.get(sid, (now, None))
            if was != duration:
                at = now
            seen[sid] = (at, duration)
            out[sid] = float("inf") if duration < 0 else duration - (now - at)
        self._seen = seen
        return out

    def wanted(self, now: float | None = None) -> list[Buff]:
        """What the ready buffers offer, less what they did not bring lately."""
        mystic = self.session.char.class_id in MYSTIC_CLASSES
        now = time.time() if now is None else now
        return [b for b in self.pilot.offered(mystic) if self._missed.get(b.skill_id, 0.0) <= now]

    def wanted_now(self, now: float) -> bool:
        """Whether :meth:`between` has something to do now (a play that runs on its own stops for it)."""
        return any(now - at <= HELP_FRESH_S for at, _, _ in self.pilot.calls) or self.due(now)

    def due(self, now: float) -> bool:
        if now < self._next_at or not self.pilot.ready_buffers():
            return False
        s = self.session
        if s.party is not None and not self._own_party() and s.party.leader_id != s.char.object_id:
            return False  # in a party of others, not its leader: no room to take the buffers in
        wanted = self.wanted(now)
        if not wanted:
            return False
        left = self.left(now)
        need = [b for b in wanted if left.get(b.skill_id, 0.0) < (self._due_s if b.party else DUE_TARGET_S)]
        return len(need) >= max(1, len(wanted) // 2)

    def _own_party(self) -> bool:
        party = self.session.party
        own = self.session.own_windows
        return party is not None and all((m.get("name") or "").lower() in own for m in party.members.values())

    # ------------------------------------------------------------------
    # The hook of the hunt
    # ------------------------------------------------------------------

    def between(self, now: float) -> None:
        """Out of a fight in the hunt: help a buffer, or fetch the buffs when due."""
        while self.pilot.calls:
            at, account, attackers = self.pilot.calls.popleft()
            if now - at <= HELP_FRESH_S:
                self.help(account, attackers)
                return
        if self.due(now):
            self.run()
        elif self.escort is not None:
            self.escort.supply()

    # ------------------------------------------------------------------
    # Doing it
    # ------------------------------------------------------------------

    def run(self) -> bool:
        """Go to the buffers, take the buffs, go on hunting; whether any buff came."""
        s, c, now = self.session, self.character, time.time()
        self._next_at = now + self.rng.uniform(*AGAIN_S)
        self._due_s = self.rng.uniform(*DUE_S)
        ready = self.pilot.ready_buffers()
        wanted = self.wanted(now)
        before = self.left(now)
        gather = self.pilot.gather_point(ready)
        if gather is None:
            return False
        started = time.time()
        log.info("Runs over to the buffers at %s for %d buff(s)", gather, len(wanted))
        if s.distance(gather.x, gather.y) > GATHER_ARRIVE and \
                not c.traveller.nav.move_to(gather, arrive=GATHER_ARRIVE, timeout=60.0,
                                            interrupt=lambda: bool(c.fighter.attackers())):
            log.info("Did not get to the buffers (%s)", "attacked" if c.fighter.attackers() else "no way")
            return False
        party_buffers = [w for w in ready if any(b.party for b in w.role.offer)]
        if party_buffers:
            names = [w.session.conn.character_name for w in party_buffers]
            for name in names:
                if not self._in_party(name):
                    s.send(packets.build_request_join_party(name, 0))
                    s.idle(self.rng.uniform(0.4, 1.2))
            s.wait_until(lambda: all(self._in_party(n) for n in names) or bool(c.fighter.attackers()), INVITE_S)
        self.pilot.request_buffs(s.char.object_id, wanted)
        s.wait_until(lambda: self.pilot.request_done() or bool(c.fighter.attackers()), CAST_S)
        self.pilot.end_request()
        if s.party is not None and self._own_party():
            s.wait_until(lambda: s.party is None, LEAVE_S)
            if s.party is not None and self._own_party():
                s.send(packets.build_withdraw_party())
        end = time.time()
        after = self.left(end)
        got = set(after) - set(before)
        renewed = {b.skill_id for b in wanted if b.skill_id in before and after.get(b.skill_id, 0.0)
                   > before[b.skill_id] - (end - now) + 5.0}
        # only what a buffer could not cast: an effect cast but not on the main character is no reason to stop asking
        missed = {b.skill_id for b in wanted if b.skill_id not in got and b.skill_id not in renewed
                  and self.pilot.failed.get(b.skill_id, 0.0) >= now}
        if not c.fighter.attackers():  # an attack cut it short: not the buffers' fault
            for sid in missed:
                self._missed[sid] = end + MISSED_S
        self.runs += 1
        log.info("Buffed: %d new, %d renewed, %d missed in %.0f s", len(got), len(renewed), len(missed), end - started)
        if self.escort is not None and not c.fighter.attackers():
            self.escort.supply()
        s.journal.write({"kind": "buff_run", "status": "ok" if got or renewed else "failed", "new": sorted(got),
                         "renewed": sorted(renewed), "missed": sorted(missed), "seconds": round(end - started, 1),
                         "buffers": [w.account for w in ready]})
        return bool(got or renewed)

    def _in_party(self, name: str) -> bool:
        party = self.session.party
        return party is not None and any((m.get("name") or "").lower() == name.lower() for m in party.members.values())

    def help(self, account: str, attackers: list) -> None:
        """A buffer is attacked: come over and fight what attacks it."""
        s, c = self.session, self.character
        window = next((w for w in self.pilot.windows if w.account == account and w.up), None)
        if window is None:
            return
        x, y, z = window.session.position
        if s.distance(x, y) > HELP_FROM:
            return
        self.helped += 1
        log.info("Comes to help %s against %s", account, attackers)

        def close() -> bool:
            entries = s.world.char.radar.entries
            return bool(c.fighter.attackers()) or any(
                oid in entries and s.distance(entries[oid]["x"], entries[oid]["y"]) < 500 for oid in attackers)

        c.traveller.nav.move_to(Point(int(x), int(y), int(z)), arrive=250, timeout=30.0, interrupt=close)
        entries = s.world.char.radar.entries
        near = [entries[oid] for oid in attackers if oid in entries]
        if not near:
            return
        # what attacks the buffer, not whatever else is about: choose it first, and only its kind
        m = near[0]
        if s.world.target_id != m["object_id"]:
            px, py, pz = s.position
            s.send(packets.build_action(m["object_id"], int(px), int(py), int(pz)))
            s.world.target_id = m["object_id"]
            s.idle(self.rng.uniform(0.3, 0.8))
        home = s.world.home  # the fight takes where it stands for its home: the hunt's stays
        result = c.fighter.fight(until=lambda: not c.fighter.attackers() and not any(
            oid in s.world.char.radar.entries for oid in attackers), timeout=60.0,
            monsters={e["npc_id"] for e in near if e.get("npc_id")} or None)
        s.world.home = home
        log.info("Helped %s: %s", account, result)

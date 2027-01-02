"""
:class:`~party_world.World` with the Dimensional Rift in it: who has the fragments travels to the waiting room, a party that
is there as a whole goes in when its leader leads for the Rift, and comes back after a while. No server, no fights.
"""

from tests.party_world import World

#: tier 1, and how long a trip takes here
TIER = {"tier": 1, "name": "Recruit", "need": 18, "levels": [30, 36]}
TRIP_S = 900.0
HEALER, TANK = 15, 4


class RiftWorld(World):
    """``fragments``: name -> how many it has; ``wish``: everybody's."""

    def __init__(self, folder, people, seed=1, fragments=None, wish=0.9, open_=True, **society):
        self.have = dict(fragments or {})
        self.wish, self.open = wish, open_
        self.trips: dict[str, dict] = {}
        self.inside: dict[str, tuple[float, str]] = {}  # leader -> since when, the id of its mode
        #: (when, who was there)
        self.done: list[tuple[float, list[str]]] = []
        self.shares: list[int | None] = []
        super().__init__(folder, people, seed, **society)

    def more(self, name):
        party = self.party_of(name) or []
        at = {"rift": "waiting", "room": "room"}.get(self.people[name]["at"], "")
        out = {"wish": self.wish, "have": self.have.get(name, 0), "open": self.open, "where": at, **TIER}
        if party:
            classes = [self.people[n]["class_id"] for n in party]
            out["strong"] = len(party) >= 5 and HEALER in classes and TANK in classes
        return {"rift": out | ({"trip": self.trips[name]} if name in self.trips else {})}

    def finish(self, name, c):
        if c["args"].get("rift"):
            self.people[name]["at"] = "rift"
        elif c["kind"] == "rift":
            self.people[name]["at"] = "town"
        else:
            super().finish(name, c)
            return
        self.event(name, "directive_done", id=c["id"], what=c["kind"], note="at")

    def command(self, name, c):
        if c["kind"] == "rift" and name not in self.gone:
            self.jobs.append((self.now + 30.0, name, c))
            return
        if c["kind"] == "invite":
            self.shares.append(c["args"].get("distribution"))
        super().command(name, c)

    def _statuses(self):
        for party in self.parties:
            self._rift(party)
        super()._statuses()

    def _rift(self, party):
        leader = party[0]
        mode = self.people[leader]["mode"]
        if leader in self.inside:
            since, mode_id = self.inside[leader]
            if self.now - since > TRIP_S:
                del self.inside[leader]
                self.done.append((self.now, list(party)))
                for n in party:
                    self.people[n]["at"] = "rift"
                    self.trips[n] = {"tier": 1, "phase": "over", "why": "done", "began": since}
                self.trips[leader]["mode"] = mode_id
            return
        ready = all(self.people[n]["at"] == "rift" and self.have.get(n, 0) >= TIER["need"]
                    and self.people[n]["mode"]["args"].get("rift") == 1 for n in party)
        if mode["kind"] != "lead" or not ready or self.trips.get(leader, {}).get("mode") == mode["id"]:
            return
        self.inside[leader] = self.now, mode["id"]
        for n in party:
            self.have[n] -= TIER["need"]
            self.people[n]["at"] = "room"
            self.trips[n] = {"tier": 1, "phase": "room", "why": "", "began": self.now}

    def story(self, *names) -> str:
        """The lines of the chat, for who looks on."""
        return "\n".join(f"{t - 1e6:6.0f} {who} [{channel}{'>' + to if to else ''}] {text}" for t, who, channel, to, text in self.said
                         if not names or who in names or to in names)


__all__ = ["RiftWorld"]

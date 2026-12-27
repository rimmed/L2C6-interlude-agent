"""What the simulated players share: the parties, the clans and the demand of the market."""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from ..society.party_wish import LOOKS_FROM, SAYS_YES_FROM
from .player import SimPlayer
from .rates import Rates

#: players this many levels apart do not hunt together
APART = 6
#: a new party is begun by who has looked in vain so long
STARTS_MIN = 4.0


@dataclass(eq=False)
class SimParty:
    """A party and until when it plays."""

    leader: SimPlayer
    until: float
    size: int
    members: list[SimPlayer] = field(default_factory=list)
    #: those who said yes and are on their way
    coming: int = 0
    greeted: set[frozenset] = field(default_factory=set)


@dataclass(eq=False)
class SimClan:
    """A clan: people who meet again."""

    leader: SimPlayer
    members: list[SimPlayer] = field(default_factory=list)


class SimWorld:
    """The clock, the players and what is between them."""

    def __init__(self, rates: Rates, rng: random.Random, npc_shots: bool = True):
        self.rates = rates
        self.rng = rng
        self.npc_shots = npc_shots
        self.now = 0.0
        self.players: list[SimPlayer] = []
        self.parties: list[SimParty] = []
        self.clans: list[SimClan] = []
        #: adena the players would pay other players for shots
        self.shots_wanted = 0.0
        self.shots_sold = 0.0

    # -- parties -----------------------------------------------------------------------------------------------------------

    def look_for_party(self, p: SimPlayer) -> None:
        """What the society does beside the character's steps: it looks for a party, answers one, or begins its own."""
        wish = p.wish.value(self.status(p), p.kind, self.now)
        if p.invited is not None:
            party, p.invited = p.invited, None
            party.coming -= 1
            if party in self.parties:  # it said yes; now it is done with what it was at
                self.join(p, party)
                return
        if wish < LOOKS_FROM:
            p.seeks = 0.0
            return
        p.seeks = p.seeks or self.now
        p.note("party_asked", 0.3 + p.persona.extraversion * 0.4)
        near = [q for q in self.parties if len(q.members) + q.coming < q.size and abs(q.leader.level - p.level) <= APART]
        if near:
            likes = p.lift("friends") * 40.0
            party = max(near, key=lambda q: self.rng.random() + likes * sum(m.name in p.friends or p.met[m.name] > 0
                                                                            for m in q.members))
            if self.rng.random() < self.rates.common["party_accept"]:
                self.join(p, party)
        elif self.now - p.seeks >= STARTS_MIN * 60.0 * (1.5 - 6.0 * p.lift("lead")):
            hours = self.rates.drawn(self.rates.of(p.level)["party_min"], self.rng) / 60.0
            size = max(2, min(9, round(self.rng.gauss(self.rates.common["party_size"], 1.5))))
            party = SimParty(p, self.now + 3600.0 * hours * (1.0 + 2.0 * p.lift("lead")), size)
            if self.invite(party):
                self.parties.append(party)
                self.join(p, party)

    def invite(self, party: SimParty) -> int:
        """The leader asks for the places left: friends first, those who look for a party, then anybody about."""
        p, places = party.leader, party.size - max(len(party.members), 1) - party.coming
        others = [q for q in self.players if q is not p and q.online and q.party is None and q.invited is None
                  and abs(q.level - p.level) <= APART]
        others.sort(key=lambda q: (-(p.met[q.name] if p.lift("friends") else 0), not q.seeks, self.rng.random()))
        asked = 0
        for q in others[:2 * places]:
            if party.coming >= places:
                break
            asked += 1
            if q.wish.value(self.status(q), q.kind, self.now) >= SAYS_YES_FROM \
                    and self.rng.random() < self.rates.common["party_accept"]:
                q.invited = party
                party.coming += 1
        p.note("party_asked", asked)
        return party.coming

    @staticmethod
    def status(p: SimPlayer) -> dict:
        return p.status(min(p.work / 20_000.0, 1.0), False)

    def join(self, p: SimPlayer, party: SimParty) -> None:
        p.party, p.seeks = party, 0.0
        party.members.append(p)
        for q in party.members:
            pair = frozenset((p.name, q.name))
            if q is p or pair in party.greeted:
                continue
            party.greeted.add(pair)
            for one, other in ((p, q), (q, p)):
                if one.met[other.name]:
                    one.note("met_again")
                one.met[other.name] += 1

    def leave(self, p: SimPlayer, early: bool = False) -> None:
        party, p.party = p.party, None
        party.members.remove(p)
        p.wish.parted(self.now)
        if early or party.leader is not p:
            if len(party.members) >= 2:
                return
        for q in list(party.members):
            q.party = None
            q.wish.parted(self.now)
        party.members.clear()
        if party in self.parties:
            self.parties.remove(party)

    # -- people ------------------------------------------------------------------------------------------------------------

    def talk(self, p: SimPlayer, hours: float, an_hour: float, others: list[SimPlayer] | None = None) -> None:
        """Conversations of ``hours``; who begins them hangs on the character and on what the player wants."""
        bold = p.persona.extraversion
        rate = an_hour * (0.4 + 1.2 * bold) * (1.0 + 4.0 * p.lift("talk")) * (0.6 + 1.3 * p.skills["talk"])
        said = self._count(rate * hours)
        if not said:
            return
        first = sum(self.rng.random() < 0.15 + 0.4 * bold + 2.0 * p.lift("talk") for _ in range(said))
        p.note("talked", said * self.rates.common["answered"])
        if first:
            p.note("spoke_first", first)
        for _ in range(said):
            if self.rng.random() < self.rates.guess.friend * (0.5 + p.persona.agreeableness):
                pool = [q for q in (others or self.players) if q is not p and q.online and q.name not in p.friends]
                if pool:
                    q = self.rng.choice(pool)
                    for one, other in ((p, q), (q, p)):
                        one.friends.add(other.name)
                        one.note("friend")

    def _count(self, mean: float) -> int:
        """How often something happens that happens ``mean`` times on the average."""
        return int(mean) + (self.rng.random() < mean - int(mean))

    def look_for_clan(self, p: SimPlayer, hours: float) -> None:
        """An hour of a player without a clan, or with one."""
        lift, lead = p.lift("clan"), p.lift("lead")
        if p.clan is not None:
            if sum(m.online for m in p.clan.members) >= 3:
                p.note("clan_hour", hours)
            return
        if p.level < 10:
            return
        founder = p.leaning.leadership + lead * 0.6 >= 0.65 and p.leaning.affinity >= 0.5 - lift
        if founder and p.level >= 20 and self.rng.random() < 0.3 * hours:
            p.clan = SimClan(p, [p])
            self.clans.append(p.clan)
            p.note("clan_founded")
            return
        wants = {"solo": 0.01, "open": 0.05, "seeker": 0.25}[p.leaning.kind] + 0.8 * lift
        open_ = [c for c in self.clans if len(c.members) < 40]
        if open_ and self.rng.random() < wants * hours:
            clan = max(open_, key=lambda c: self.rng.random() + sum(m.name in p.friends for m in c.members))
            clan.members.append(p)
            p.clan = clan
            p.note("clan_joined")
            clan.leader.note("clan_grew")

    # -- the market --------------------------------------------------------------------------------------------------------

    def hunted(self, hours: float) -> None:
        guess = self.rates.guess
        self.shots_wanted += hours * guess.shots_an_hour * guess.shots_share[0 if self.npc_shots else 1]

    def buy_work(self, p: SimPlayer, hours: float) -> float:
        """What the players buy of a crafter's work in a stay of ``hours``."""
        if p.work <= 0.0 or self.rng.random() > self.rates.common["shots_sell"] * (0.7 + p.skills["trade"]):
            return 0.0
        sold = min(p.work, self.shots_wanted, 27_000.0 * max(hours / 0.25, 1.0) * self.rng.uniform(0.3, 1.0))
        self.shots_wanted -= sold
        self.shots_sold += sold
        p.work -= sold
        return sold

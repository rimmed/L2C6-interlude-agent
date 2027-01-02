"""
:class:`~party_world.World` with raid bosses in it: each agent thinks of them as the real one does (``RaidDesk`` with a
session of nothing but a level, a place and a party window), a scout finds the boss or not, and a party that fights it wins
when the forecast says so. The real bosses, no server.
"""

from types import SimpleNamespace

from l2_agent.persona import Mood, Persona
from l2_agent.raid.book import boss, bosses
from l2_agent.raid.desk import RaidDesk
from l2_agent.raid.memory import RaidMemory
from party_world import LONG, World

FIGHT_S = 700.0
LONG.update(scout=150.0)
MAIL = {"id": 352, "name": "Scale Mail", "worth": 60000}
GLUDIN = (-80826, 149775, -3043)


class RaidWorld(World):
    """``dead``: the ids of the bosses that do not stand there; ``wish``: everybody's, ``None``: each its own."""

    def __init__(self, folder, people, seed=1, dead=(), wish=None, **society):
        self.desks, self.trips, self.wish = {}, {}, wish
        self.up = {i: i not in dead for i in bosses()}
        self.fights: dict[str, tuple[int, float]] = {}  # leader -> boss, since when
        #: (when, boss, how it ended, who was there)
        self.raids: list[tuple[float, str, str, list[str]]] = []
        #: who would wear a Scale Mail; who holds the one that fell
        self.lacks, self.holds = set(), {}
        self.scouted: list[tuple[str, int, str]] = []
        super().__init__(folder, people, seed, **society)

    def desk(self, name) -> RaidDesk:
        if name not in self.desks:
            p = self.people[name]
            persona = Persona.draw(name)
            char = SimpleNamespace(level=p["level"], class_id=p["class_id"], max_hp=0, max_mp=0, radar=SimpleNamespace(entries={}))
            session = SimpleNamespace(char=char, party=None, position=GLUDIN, knowledge=SimpleNamespace(
                item=lambda i: {"name": "Scale Mail", "type": "Armor"}), world=None, npcs={})
            clock = lambda: self.now
            self.desks[name] = RaidDesk(session, persona, Mood(persona, clock=clock, started=self.now), RaidMemory(clock=clock),
                                        SimpleNamespace(value=lambda item: 1000.0), clock=clock)
        return self.desks[name]

    def more(self, name):
        party, desk = self.party_of(name) or [], self.desk(name)
        desk.session.party = SimpleNamespace(members={n: self.people[n] for n in party if n != name}) if party else None
        raids = desk.status()
        if raids and self.wish is not None:
            raids["wish"] = self.wish
        for b in raids.get("bosses", ()) if name in self.lacks else ():
            b["own"] = [MAIL]
        if name in self.holds and raids:
            raids["spoils"] = [{**MAIL, "wears": name in self.lacks}]
        return {"raids": raids, **({"raid": self.trips[name]} if name in self.trips else {})}

    def finish(self, name, c):
        raid = c["args"].get("raid")
        if not raid:
            super().finish(name, c)
            return
        self.people[name]["at"] = boss(raid).name
        note = "at"
        if c["kind"] == "scout":
            party, state = self.party_of(name) or [name], "alive" if self.up[raid] else "gone"
            others = [n for n, p in self.people.items() if p["at"] == boss(raid).name and n not in party and n not in self.gone]
            note = state + (f": {', '.join(others)}" if others and self.up[raid] else "")
            self.desk(name).memory.saw(raid, state)
            self.scouted.append((name, raid, note))
        self.event(name, "directive_done", id=c["id"], what=c["kind"], note=note)

    def command(self, name, c):
        if c["kind"] == "raid_news" and name not in self.gone:
            a = c["args"]
            self.desk(name).heard(a["raid"], a["state"], a["who"])
            return
        super().command(name, c)

    def _statuses(self):
        for party in self.parties:
            self._raid(party)
        super()._statuses()

    def _raid(self, party):
        leader, mode = party[0], self.people[party[0]]["mode"]
        raid = mode["args"].get("raid") if mode["kind"] == "lead" else None
        if not raid or self.people[leader]["at"] != boss(raid).name or self.trips.get(leader, {}).get("mode") == mode["id"]:
            self.fights.pop(leader, None)
            return
        since = self.fights.setdefault(leader, (raid, self.now))[1]
        here = [n for n in party if self.people[n]["at"] == boss(raid).name and self.people[n]["mode"]["args"].get("raid") == raid]
        if self.now - since < (FIGHT_S if self.up[raid] else 30.0):
            return
        fits = self.desk(leader).party().get(raid)
        why = "absent" if not self.up[raid] else "killed" if fits is not None and fits.fits and len(here) == len(party) else "beaten"
        if why == "killed":
            self.holds = {next((n for n in here if n not in self.lacks), leader): 1}
            self.up[raid] = False
        for n in here:
            self.trips[n] = {"boss": raid, "phase": "over", "why": why, "began": since, "mode": self.people[n]["mode"]["id"]}
            self.desk(n).memory.saw(raid, {"absent": "gone", "killed": "killed"}.get(why, "alive"))
            if why in ("killed", "beaten"):
                self.desk(n).memory.went(raid, why, fits.strain, len(party), 0, 0.0 if why == "killed" else 0.4)
        self.raids.append((self.now, boss(raid).name, why, list(here)))

    def story(self, *names) -> str:
        """The lines of the chat, for who looks on."""
        return "\n".join(f"{t - 1e6:6.0f} {who} [{channel}{'>' + to if to else ''}] {text}" for t, who, channel, to, text in self.said
                         if not names or who in names or to in names)


__all__ = ["RaidWorld"]

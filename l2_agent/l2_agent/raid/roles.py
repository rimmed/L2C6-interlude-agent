"""
Who does what before a raid boss: the main tank holds the boss, the others kill the guards one after the other and then the
boss, the healer with more MP looks after the tank and the other after the rest. Everybody works it out by itself from what the
party window and the eyes tell, so all come to the same without a word.
"""

from __future__ import annotations

from ..approach import SPELL_CLASSES, STALLED_FAR
from ..roles import heals, role_of

#: the tank is healed from this share of its HP down: the boss hits it all the time
TANK_BELOW = 0.85
#: anybody below this comes before the tank, unless the tank is as low
DYING = 0.35


class RaidRoles:
    """The parts of the party in the fight of :class:`.play.RaidPlay`."""

    def __init__(self, raid):
        self.raid = raid

    def everyone(self) -> dict[int, dict]:
        """The party with the character itself: class, level, HP and MP as shares, how they are called in the party window."""
        char = self.raid.session.char
        me = {"class_id": getattr(char, "class_id", 0), "level": getattr(char, "level", 0), "cur_hp": char.cur_hp,
              "max_hp": char.max_hp, "cur_mp": char.cur_mp, "max_mp": char.max_mp, "name": getattr(char, "name", "")}
        return {char.object_id: me, **self.raid.play.members()}

    def alive(self) -> dict[int, dict]:
        return {o: m for o, m in self.everyone().items() if not m.get("max_hp") or m.get("cur_hp", 1) > 0}

    def role(self, oid: int, member: dict) -> str:
        play = self.raid.play
        if oid == play.session.char.object_id:
            return play.role
        return "healer" if heals(member) else role_of(member.get("class_id") or 0)

    def tanks(self) -> list[int]:
        """The living tanks, the one who holds the boss first."""
        found = [(-(m.get("level") or 0), o) for o, m in self.alive().items() if self.role(o, m) == "tank"]
        return [o for _, o in sorted(found)]

    def healers(self) -> list[int]:
        return sorted(o for o, m in self.alive().items() if self.role(o, m) == "healer")

    def main_tank(self) -> int:
        """Who holds the boss: the highest tank, without one the highest of those who fight hand to hand. 0: nobody can."""
        if tanks := self.tanks():
            return tanks[0]
        found = [(-(m.get("level") or 0), o) for o, m in self.alive().items()
                 if self.role(o, m) in ("dps", "spoiler") and m.get("class_id") not in SPELL_CLASSES]
        return min(found)[1] if found else 0

    def target(self, boss: int, guards: dict[int, dict], strangers: dict[int, dict] | None = None) -> int:
        """
        Whom the character hits: ``guards`` are the living ones, id -> what the radar knows, ``strangers`` the other monsters
        that joined in. What is on a healer first, then the strangers (they die fast; in the trial of 2026-12-31 nobody hit
        them, and six did a third of the damage), then the one the others hit.
        """
        me, strangers = self.raid.session.char.object_id, strangers or {}
        guards = {**guards, **strangers}
        if me == self.main_tank() or not guards:
            return boss
        if self.rooted():  # what is beside it, whoever hits that
            by = {o: self.raid.session.distance(e["x"], e["y"]) for o, e in guards.items()}
            near = min(by, key=by.get)
            return near if by[near] <= STALLED_FAR else boss
        seen, healers = self.raid.play.fight.seen, self.healers()
        at = self.raid.session.char.radar.entries.get(boss) or {}

        def rank(oid: int) -> tuple:
            e = guards[oid]
            hitters = [o for o in seen.hit.get(oid, {}) if o != self.main_tank()]
            most = e.get("max_hp") or 0
            far = (e["x"] - at.get("x", e["x"])) ** 2 + (e["y"] - at.get("y", e["y"])) ** 2
            on_healer = seen.on_us.get(oid, (0, 0.0))[0] in healers
            return not on_healer, oid not in strangers, -len(hitters), e.get("cur_hp", most) / most if most else 1.0, round(far / 1e4), oid

        return min(guards, key=rank)

    def rooted(self) -> bool:
        approach = self.raid.play.fighter.approach
        return approach.melee and approach.rooted()

    def patients(self, alive: list[dict], below: float) -> list[dict]:
        """Whom a healer heals now, the most urgent first: ``alive`` as :meth:`..mind.healer.HealerPlay.people` gives them."""
        me, tank, healers = self.raid.session.char.object_id, self.main_tank(), self.healers()
        # the one with more MP, by quarters: in the trial of 2026-12-31 the first did all the work, the second stood by
        members = self.everyone()
        share = lambda o: members[o].get("cur_mp", 0) / members[o]["max_mp"] if members[o].get("max_mp") else 1.0
        keeps_tank = not healers or min(healers, key=lambda o: (-round(share(o) * 4), o)) == me
        need = [p for p in alive if p["hp"] < (TANK_BELOW if p["id"] == tank and keeps_tank else below)]

        def rank(p: dict) -> tuple:
            if p["hp"] < DYING:
                return 0, p["id"] != tank, p["hp"]
            return 1, (p["id"] != tank) == keeps_tank, p["hp"]

        return sorted(need, key=rank)

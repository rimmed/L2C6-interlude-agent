"""
A support class fighting alone (:class:`SupportAlone`). The combat model was not trained on healers, buffers and orc
shamans: they hit with the staff and died with four fifths of their MP left. Alone they get the rule of the casters
(``CombatPolicy.caster_classes``: no staff while an attack spell can be cast), a second attacker is put to sleep, and
they heal themselves.
With a mate beside them all of it is off: there they heal and buff.
"""

from __future__ import annotations

from l2_client import packets
from l2_client.tools.data import skill_data

from .roles import SUPPORTS, mp_cost
from .tactics.view import puts_to_sleep

#: a sleep that takes longer to cast is no help with two monsters on the caster (the healers' Sleep: 10 s)
SLEEP_CAST_MS = 5000.0
#: a sleep reaches so far; the same monster is put to sleep again after so long at the earliest (it holds for 30 s)
SLEEP_RANGE, SLEEP_AGAIN_S = 600.0, 25.0
#: a mate this close fights beside it
MATES_NEAR = 2000.0
#: below this share of HP it heals itself in a fight: Battle Heal (2 s) before Heal (5 s)
HEAL_BELOW, HEALS = 0.55, (1015, 1011)
#: what puts the only enemy out of the fight is not the model's to cast: a Shillien Oracle rooted its monster, sent it to
#: sleep twice and walked off while it got its HP back (2026-12-27: four fights of three minutes, no kill)
HOLDS = frozenset({"Sleep", "Root", "Fear", "Confuse"})


class SupportAlone:
    """What a :class:`.combat.Fighter` does otherwise while its character is a support without a party."""

    def __init__(self, session, approach):
        self.session = session
        self.approach = approach
        self.on = False
        #: monster -> when it was put to sleep; the target before that, to go back to
        self._slept: dict[int, float] = {}
        self._back = 0
        self._casters: tuple[frozenset, frozenset] | None = None
        #: the skills the model may not cast in any case
        self._excluded: frozenset[int] = frozenset()

    def update(self) -> bool:
        """Turn the casters' rule on or off as the character stands now; whether it is on."""
        s = self.session
        class_id, party = getattr(s.char, "class_id", 0), getattr(s, "party", None)
        on = class_id in SUPPORTS and (party is None or not any(self._near(m) for m in party.members.values()))
        if on != self.on:
            cfg = s.executor.cfg
            if on:
                self._casters = s.encoder.caster_classes, cfg.caster_classes
                s.encoder.caster_classes = self._casters[0] | {class_id}
                cfg.caster_classes = self._casters[1] | {class_id}
                self._excluded = s.encoder.excluded_skills
                s.encoder.excluded_skills = self._excluded | self._holds()
            else:
                s.encoder.caster_classes, cfg.caster_classes = self._casters
                s.encoder.excluded_skills = self._excluded
                self._slept.clear()
                self._back = 0
            self.approach.casts = self.on = on
        return on

    def _near(self, member: dict) -> bool:
        """A mate close enough to fight beside it; one whose place is not known counts as near."""
        pos = member.get("pos")
        return pos is None or self.session.distance(pos[0], pos[1]) <= MATES_NEAR

    def sleeps(self, attackers: list[dict], now: float) -> bool:
        """
        Two or more on it: the nearest one that is not its target is put to sleep; ``True`` when it was cast. The next
        call takes the first target again.
        """
        if not self.on:
            return False
        s, world = self.session, self.session.world
        if self._back:
            back, self._back = self._back, 0
            if back in world.char.radar.entries and world.target_id != back:
                self._select(back)
        awake = [m for m in attackers if now - self._slept.get(m["object_id"], -1e9) > SLEEP_AGAIN_S]
        far = lambda m: s.distance(m["x"], m["y"])  # noqa: E731
        on_me = {m["object_id"] for m in attackers}
        target = world.target_id if world.target_id in on_me else min(awake, key=far, default={"object_id": 0})["object_id"]
        others = [m for m in awake if m["object_id"] != target and far(m) <= SLEEP_RANGE]
        skill = self._skill(now) if target and others else 0
        if not skill:
            return False
        mob = min(others, key=far)["object_id"]
        self._select(mob)
        s.send(packets.build_use_skill(skill))
        s.encoder.note_skill_used(skill, now)
        self._slept = {m: t for m, t in self._slept.items() if now - t < SLEEP_AGAIN_S} | {mob: now}
        self._back = target
        s.journal.write({"kind": "sleep", "status": "note", "skill": skill, "target": mob, "foes": len(attackers)})
        return True

    def heals(self, now: float) -> bool:
        """Heal itself when it runs low; ``True`` when it was cast. The next :meth:`sleeps` takes the monster again."""
        s, char = self.session, self.session.char
        if not self.on or char.cur_hp >= HEAL_BELOW * max(char.max_hp, 1):
            return False
        levels = {int(sk.get("id", sk.get("skill_id"))): int(sk.get("level", 1)) for sk in char.skills}
        skill = next((h for h in HEALS if h in levels and s.encoder._cooldown_until.get(h, 0.0) <= now
                      and char.cur_mp >= mp_cost(h, levels[h])), 0)
        if not skill:
            return False
        target = s.world.target_id
        self._select(char.object_id)
        s.send(packets.build_use_skill(skill))
        s.encoder.note_skill_used(skill, now)
        self._back = target if target != char.object_id else 0
        s.journal.write({"kind": "heal", "status": "note", "skill": skill, "hp": int(char.cur_hp), "mp": int(char.cur_mp)})
        return True

    def _holds(self) -> frozenset[int]:
        skill_data.load_skill_data()
        known = (int(sk.get("id", sk.get("skill_id"))) for sk in self.session.char.skills)
        return frozenset(k for k in known if (attrs := skill_data.skill_attrs(k)) is not None and HOLDS & attrs.effects)

    def _select(self, mob: int) -> None:
        self.session.send(packets.build_action(mob, *self.session.position))
        self.session.world.target_id = mob

    def _skill(self, now: float) -> int:
        s = self.session
        for sk in s.char.skills:
            skill, level = int(sk.get("id", sk.get("skill_id"))), int(sk.get("level", 1))
            info = skill_data.get_skill_info(skill, level) if puts_to_sleep(skill) else None
            if info is not None and info.target == "single" and info.hit_time_ms <= SLEEP_CAST_MS \
                    and s.encoder._cooldown_until.get(skill, 0.0) <= now and s.char.cur_mp >= mp_cost(skill, level):
                return skill
        return 0

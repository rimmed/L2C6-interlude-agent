"""
Learning skills at a trainer, as a player does at a new level: the class's skill tree (``l2jc6_skill_trees``) tells
which skills it may learn now and for how much SP, the trainer table (``l2jc6_trainers``) which NPCs teach the class;
the trainer's AcquireSkillList is the live list, and each skill is asked for (RequestAcquireSkillInfo) and learned
(RequestAcquireSkill) while the SP last: what the class fights with first, then the heals, the passives and the rest.
"""

from __future__ import annotations

import logging
import time

from l2_client import packets
from l2_client.policy import CombatPolicy
from l2_client.tools.data import skill_data

from .dialog import Talker
from .journal import REFUSED, recorded
from .roles import SUPPORTS
from .session import Session
from .travel import JOURNEY, Traveller

log = logging.getLogger(__name__)

#: system messages instead of a list: no skill left at this level (607 names the level of the next)
NOTHING_TO_LEARN = (607, 750)
#: in what order skills are learned: what the class fights with, the heals (a support's come first), the passives, the rest
FIGHTS, HEALS, PASSIVES, OTHERS = range(4)
#: the classes whose servitor fights: Warlock, Elemental and Phantom Summoner, the third classes
SUMMONERS = frozenset((14, 28, 41, 96, 104, 111))
SPOIL, SWEEPER = 254, 42
#: a trip to the trainer is worth it for so many skills to fight with or so many of any kind, or for all there are
TRIP_FIGHTS, TRIP_SKILLS = 2, 3
#: from one visit to the next trip
TRIP_EVERY_S = 1800.0
#: so often it is thought about while a quest goes on
THINK_EVERY_S = 30.0


def use_of(skill_id: int, class_id: int, equipment: tuple[str, str, bool] | None = None) -> int:
    """
    What a skill is for: :data:`FIGHTS`, :data:`HEALS`, :data:`PASSIVES` or :data:`OTHERS`; an attack the weapon in hand
    does not do is among the last. 2026-12-29 23 of 25 mystics of level 14-18 still had the Wind Strike of level 7: the
    trainer's list begins with the passives, and the SP were gone before it came to the spells.
    """
    if skill_data.is_passive(skill_id):
        return PASSIVES
    info = skill_data.get_skill_info(skill_id, 1)
    category = info.category if info is not None else "other"
    if skill_id in (SPOIL, SWEEPER) or category == "summon" and class_id in SUMMONERS:
        return FIGHTS
    if category == "attack" and not skill_data.burns_mana_only(skill_id):
        return FIGHTS if equipment is None or skill_data.usable_with(skill_id, *equipment) else OTHERS
    if category == "heal" and skill_data.skill_attrs(skill_id).effects != {"DispelBySlot"}:  # a cure is no heal
        return FIGHTS if class_id in SUPPORTS else HEALS
    return OTHERS


class SkillTrainer:
    """Finds the class's trainer and learns the skills that are due."""

    def __init__(self, session: Session, traveller: Traveller, talker: Talker):
        self.session = session
        self.traveller = traveller
        self.talker = talker
        #: NPCs of the trainer table whose dialog has no skill list (e.g. the traders of the Dwarven Village)
        self._no_list: set[int] = set()
        #: SP that are not for skills, e.g. a leader's for its clan's next level
        self.kept_sp = lambda: 0
        #: those of the wanted spellbooks it could buy: the SP for their spells are kept until it has them
        self.sold = lambda books: ()
        #: when it was at a trainer last
        self._learned_at = -1e9

    def known(self) -> dict[int, int]:
        """Skill id -> level the character has."""
        return {int(s["id"]): int(s["level"]) for s in self.session.char.skills}

    def spare_sp(self) -> int:
        """The SP the character may spend on skills."""
        return max(int(getattr(self.session.char, "sp", 0) or 0) - int(self.kept_sp()), 0)

    def due(self) -> list[tuple[int, int, int]]:
        """(skill id, level, sp) the character can learn from a trainer now, by the skill tree and its SP."""
        return self._plan()[0]

    def _use(self, skill_id: int) -> int:
        char = self.session.char
        return use_of(skill_id, char.class_id, CombatPolicy._equipment_of(char))

    def _plan(self) -> tuple[list[tuple[int, int, int]], int]:
        """
        What to learn now, in this order, and how many skills to fight with have to wait for SP or a book. The SP for
        those are kept: nothing of less use is learned with them.
        """
        known, sp = self.known(), self.spare_sp()
        out, waiting, waits = [], 0, set()
        for row in sorted(self._learnable(), key=lambda r: (self._use(int(r["skill_id"])), r["skill_level"], r["skill_id"])):
            skill, level, cost = int(row["skill_id"]), int(row["skill_level"]), int(row["sp"])
            if skill in waits or known.get(skill, 0) + 1 != level:
                continue
            if cost <= sp and self._has_items(row["items"]):
                out.append((skill, level, cost))
                known[skill] = level  # the next level may follow in the same visit
                sp -= cost
                continue
            waits.add(skill)
            if self._use(skill) == FIGHTS and self._may_have(row["items"]):
                waiting += 1
                sp = max(sp - cost, 0)
        return out, waiting

    def _may_have(self, items) -> bool:
        """What learning the skill consumes is in the bag or can be bought."""
        lacks = [int(i["item_id"]) for i in (items if items is not None else [])
                 if self.session.item_count(int(i["item_id"])) < int(i["count"])]
        return not lacks or set(lacks) <= set(self.sold(lacks))

    def calls(self, now: float | None = None) -> bool:
        """
        Whether the SP are worth a trip to the trainer, wherever it is: for several skills at once or the last ones of
        its level, not for each one, and not soon after the last visit.
        """
        now = time.time() if now is None else now
        if now - self._learned_at < TRIP_EVERY_S:
            return False
        due, waiting = self._plan()
        fights = sum(self._use(skill) == FIGHTS for skill, _, _ in due)
        return bool(due) and (fights >= TRIP_FIGHTS or len(due) >= TRIP_SKILLS or not waiting and len(due) == self._left())

    def _left(self) -> int:
        """How many skill levels there are to learn at its level, those whose book it has not left out."""
        known = self.known()
        return sum(int(r["skill_level"]) > known.get(int(r["skill_id"]), 0) and self._has_items(r["items"])
                   for r in self._learnable())

    def called(self):
        """
        For a long piece of work that begins now: whether the trainer has come to be worth a trip meanwhile. If it was
        already, the character chose the work over it.
        """
        if self.calls():
            return lambda: False
        looked, answer = time.time(), False

        def ask() -> bool:
            nonlocal looked, answer
            if not answer and time.time() - looked >= THINK_EVERY_S:
                looked, answer = time.time(), self.calls() and self.trainer(anywhere=True) is not None
            return answer

        return ask

    def _learnable(self) -> list[dict]:
        """The rows of the class's skill tree a trainer teaches at the character's level."""
        s = self.session
        return [r for r in s.knowledge.skill_tree(s.char.class_id)
                if r["learned_by_npc"] and r["get_level"] <= s.char.level]

    def _has_items(self, items) -> bool:
        """The character carries what learning the skill consumes (e.g. its spellbook)."""
        return all(self.session.item_count(int(i["item_id"])) >= int(i["count"]) for i in (items if items is not None else []))

    def books_wanted(self) -> list[int]:
        """
        Items (spellbooks) the skills of the character's level need and it does not carry: a player buys them
        before visiting the trainer. Those of the spells it fights with come first.
        """
        s = self.session
        known = self.known()
        out = []
        for row in sorted(self._learnable(), key=lambda r: self._use(int(r["skill_id"]))):
            if known.get(int(row["skill_id"]), 0) < int(row["skill_level"]):
                out += [int(i["item_id"]) for i in (row["items"] if row["items"] is not None else [])
                        if s.item_count(int(i["item_id"])) < int(i["count"])]
        return list(dict.fromkeys(out))

    def book_to_fight(self) -> bool:
        """A spell it fights with waits for nothing but its book."""
        known, sp = self.known(), self.spare_sp()
        return any(known.get(int(r["skill_id"]), 0) + 1 == int(r["skill_level"]) and r["sp"] <= sp
                   and not self._has_items(r["items"]) and self._use(int(r["skill_id"])) == FIGHTS for r in self._learnable())

    def trainer(self, anywhere: bool = False) -> int | None:
        """The nearest NPC that teaches the character's class: in the area, or ``anywhere`` it can get to."""
        s, k = self.session, self.session.knowledge
        ids = [int(r["npc_id"]) for r in k.trainers()
               if s.char.class_id in set(r["class_ids"]) and int(r["npc_id"]) not in self._no_list]
        x, y, _ = s.position
        best, here = None, self.traveller.here
        for npc_id in ids:
            spawn = k.nearest_spawn(npc_id, x, y, None if anywhere else here)
            if spawn is not None and (best is None or spawn.distance(x, y) < best[1]):
                best = (npc_id, spawn.distance(x, y), spawn)
        if anywhere and best and best[1] > JOURNEY and self.traveller.fare(best[2]) is None:
            return None  # no way there, or none it can pay
        return best[0] if best else None

    def _go(self, npc_id: int) -> None:
        """Over the gatekeepers to a trainer in another part of the world: :meth:`Traveller.visit` looks around the area."""
        s = self.session
        spawn = s.knowledge.nearest_spawn(npc_id, *s.position[:2])
        if spawn is not None and spawn.distance(*s.position[:2]) > JOURNEY:
            self.traveller.reach(spawn, arrive=900)

    @recorded("learn", lambda self: {"due": self.due(), "sp": int(getattr(self.session.char, "sp", 0) or 0)})
    def learn(self) -> list[tuple[int, int]]:
        """Visit the trainer and learn every skill its list offers and the SP pay for; the (id, level) learned."""
        s = self.session
        link, self._learned_at = None, time.time()
        for _ in range(3):
            npc_id = self.trainer() or self.trainer(anywhere=True)
            if npc_id is None:
                log.warning("No trainer of class %d in the area", s.char.class_id)
                s.journal.hint(REFUSED, "no trainer in the area")
                return []
            self._go(npc_id)
            dialog = self.traveller.visit(npc_id)
            link = self.talker.choose(dialog, r"_SkillList$")
            if link is not None:
                break
            if dialog is None:
                return []  # not reached: that says nothing about the trainer
            log.info("%s offers no skill list, trying another trainer", s.knowledge.npc_name(npc_id))
            self._no_list.add(npc_id)
        if link is None:
            return []
        learned: list[tuple[int, int]] = []
        for _ in range(20):
            asked = time.time()
            self.talker.follow(link, expect=lambda: (s.skill_list or {}).get("received", 0) >= asked
                               or (s.dialog is not None and s.dialog.received >= asked)
                               or any(at >= asked and msg in NOTHING_TO_LEARN for at, msg in s.system_messages))
            offer = [sk for sk in (s.skill_list or {}).get("skills", []) if (s.skill_list or {}).get("received", 0) >= asked]
            offered = {(sk["id"], sk["level"]): sk for sk in offer}
            skill = next((offered[row[:2]] for row in self.due() if row[:2] in offered), None)
            if skill is None:
                s.journal.hint(REFUSED, f"{len(offer)} on the trainer's list, none with the SP and books at hand")
                break
            before = self.known().get(skill["id"], 0)
            s.send(packets.build_request_acquire_skill_info(skill["id"], skill["level"]))
            s.idle(0.3)
            s.send(packets.build_request_acquire_skill(skill["id"], skill["level"]))
            if not s.wait_until(lambda: self.known().get(skill["id"], 0) > before, 4.0):
                log.warning("Learning %s %d failed", skill["id"], skill["level"])
                break
            learned.append((skill["id"], skill["level"]))
            log.info("Learned skill %d level %d for %d SP", skill["id"], skill["level"], skill["sp"])
        if learned:
            s.encoder.bind_character(s.char)  # the combat model's skill panel
        return learned

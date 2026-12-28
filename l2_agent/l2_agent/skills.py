"""
Learning skills at a trainer, as a player does at a new level: the class's skill tree (``l2jc6_skill_trees``) tells
which skills it may learn now and for how much SP, the trainer table (``l2jc6_trainers``) which NPCs teach the class;
the trainer's AcquireSkillList is the live list, and each skill is asked for (RequestAcquireSkillInfo) and learned
(RequestAcquireSkill) while the SP last.
"""

from __future__ import annotations

import logging
import time

from l2_client import packets

from .dialog import Talker
from .journal import REFUSED, recorded
from .session import Session
from .travel import Traveller

log = logging.getLogger(__name__)

#: system messages instead of a list: no skill left at this level (607 names the level of the next)
NOTHING_TO_LEARN = (607, 750)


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

    def known(self) -> dict[int, int]:
        """Skill id -> level the character has."""
        return {int(s["id"]): int(s["level"]) for s in self.session.char.skills}

    def spare_sp(self) -> int:
        """The SP the character may spend on skills."""
        return max(int(getattr(self.session.char, "sp", 0) or 0) - int(self.kept_sp()), 0)

    def due(self) -> list[tuple[int, int, int]]:
        """(skill id, level, sp) the character can learn from a trainer now, by the skill tree and its SP."""
        known, sp = self.known(), self.spare_sp()
        out = []
        for row in sorted(self._learnable(), key=lambda r: (r["skill_id"], r["skill_level"])):
            if known.get(int(row["skill_id"]), 0) + 1 == int(row["skill_level"]) and row["sp"] <= sp \
                    and self._has_items(row["items"]):
                out.append((int(row["skill_id"]), int(row["skill_level"]), int(row["sp"])))
                known[int(row["skill_id"])] = int(row["skill_level"])  # the next level may follow in the same visit
        return out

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
        before visiting the trainer.
        """
        s = self.session
        known = self.known()
        out = []
        for row in self._learnable():
            if known.get(int(row["skill_id"]), 0) < int(row["skill_level"]):
                out += [int(i["item_id"]) for i in (row["items"] if row["items"] is not None else [])
                        if s.item_count(int(i["item_id"])) < int(i["count"])]
        return sorted(set(out))

    def _needs(self, skill_id: int, level: int):
        s = self.session
        rows = [r for r in s.knowledge.skill_tree(s.char.class_id)
                if r["skill_id"] == skill_id and r["skill_level"] == level]
        return rows[0]["items"] if rows else []

    def trainer(self) -> int | None:
        """The nearest NPC in the area that teaches the character's class."""
        s, k = self.session, self.session.knowledge
        ids = [int(r["npc_id"]) for r in k.trainers()
               if s.char.class_id in set(r["class_ids"]) and int(r["npc_id"]) not in self._no_list]
        x, y, _ = s.position
        best, here = None, self.traveller.here
        for npc_id in ids:
            spawn = k.nearest_spawn(npc_id, x, y, here)
            if spawn is not None and (best is None or spawn.distance(x, y) < best[1]):
                best = (npc_id, spawn.distance(x, y))
        return best[0] if best else None

    @recorded("learn", lambda self: {"due": self.due(), "sp": int(getattr(self.session.char, "sp", 0) or 0)})
    def learn(self) -> list[tuple[int, int]]:
        """Visit the trainer and learn every skill its list offers and the SP pay for; the (id, level) learned."""
        s = self.session
        link = None
        for _ in range(3):
            npc_id = self.trainer()
            if npc_id is None:
                log.warning("No trainer of class %d in the area", s.char.class_id)
                s.journal.hint(REFUSED, "no trainer in the area")
                return []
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
            sp = self.spare_sp()
            affordable = [sk for sk in offer if sk["sp"] <= sp and self._has_items(self._needs(sk["id"], sk["level"]))]
            if not affordable:
                s.journal.hint(REFUSED, f"{len(offer)} on the trainer's list, none with the SP and books at hand")
                break
            skill = affordable[0]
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

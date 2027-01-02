"""
What a pet is to its player beside its use: it gets a name, its first levels are told, its fall spoils the mood and its loss more so,
and who asks about it gets an answer. The talkative say more, the unstable suffer more.
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable

from ..persona import Mood, Persona
from .control import PetControl
from .memory import PetMemory
from .names import pet_name
from .quests import BUGLES, FLUTES, WOLF_COLLAR

log = logging.getLogger(__name__)

#: who is less talkative leaves it without a name; a name that was taken is tried so often, later again
NAMES_FROM, NAME_TRIES, NAME_LATER_S = 0.35, 4, 600.0
#: a level worth a word, and how likely the most talkative says it to the party
TELLS_EVERY, TELLS = 5, 0.8
#: a fall is a part of a death of one's own, a loss for good is more than that
FELL, LOST = 0.4, 1.5
#: the bag comes in pieces after a login, and a trade takes a moment: a collar is gone when it has been away for so long
GONE_S = 90.0
WORDS = {
    "named": ("знайомтесь, це {name})", "назвав свого {name}", "{kind} тепер {name}"),
    "grew": ("мій {kind} вже {level} лвл", "о, {kind} взяв {level}", "{level} лвл у мого, росте)"),
    "fell": ("мій {kind} ліг, секунду", "ех, {kind} впав, зараз підніму", "секунду, підніму свого"),
}
KINDS = {WOLF_COLLAR: "вовк", **dict.fromkeys(FLUTES, "дракончик"), **dict.fromkeys(BUGLES.values(), "страйдер")}


class PetLife:
    """The pets of one player. ``say``: a line to the party, ``None`` when there is nobody to hear it."""

    def __init__(self, control: PetControl, persona: Persona, mood: Mood | None = None, memory: PetMemory | None = None,
                 say: Callable[[], Callable[[str], None] | None] = lambda: None, rng: random.Random | None = None):
        self.control = control
        self.session = control.session
        self.persona = persona
        self.mood = mood
        self.memory = memory or PetMemory()
        self.say = say
        self.rng = rng or random.Random()
        self._dead: int | None = None
        self._away: dict[str, float] = {}
        self._looked_at = self._name_at = 0.0
        self._tries = 0

    # -- what happens ------------------------------------------------------------------------------------------------

    def tick(self, now: float, calm: bool) -> bool:
        """``True``: it was at it (it gave a name)."""
        pet = self.control.pet
        if pet is not None:
            self._falls(pet)
        if now - self._looked_at >= 5.0:
            self._looked_at = now
            self._count(now)
        return calm and pet is not None and not pet.get("dead") and self._names(pet, now)

    def _falls(self, pet: dict) -> None:
        if not pet.get("dead"):
            self._dead = None
        elif self._dead != pet["object_id"]:
            self._dead = pet["object_id"]
            entry = self.memory.own.get(str(self._collar()))
            if entry is not None and entry.get("dead"):
                return  # it has lain there since the last session
            if entry is not None:
                entry["fallen"] += 1
                entry["dead"] = True
            self._grieve(FELL)
            self._tell("fell")

    def _count(self, now: float) -> None:
        """Who came, who grew, who is gone."""
        memory, here = self.memory, {}
        for item, kind in self.control.own():
            here[str(item["object_id"])] = (item, kind)
        if not here and not self.session.char.items:
            return  # the bag has not come yet
        for collar, (item, kind) in here.items():
            level = max(int(item.get("enchant") or 0), kind.first_level)
            before = memory.own.get(collar, {}).get("level", level)
            memory.meet(int(collar), kind.item, level, now)
            self._away.pop(collar, None)
            if level // TELLS_EVERY > before // TELLS_EVERY:
                self._tell("grew", level=level, kind=KINDS.get(kind.item))
        pet = self.control.pet
        if pet is not None and not pet.get("dead") and (entry := memory.own.get(str(self._collar()))) is not None:
            entry.pop("dead", None)
            if pet.get("name"):
                entry["name"] = pet["name"]
        for collar in [c for c in memory.own if c not in here]:
            if now - self._away.setdefault(collar, now) < GONE_S:
                continue
            del self._away[collar]
            entry = memory.part(int(collar))
            if not entry.get("dead"):
                continue  # sold, or a strider now
            log.info("Its %s is gone for good, level %s", KINDS.get(entry["kind"], "pet"), entry["level"])
            self.session.journal.write({"kind": "pet_lost", "status": "note", "item": entry["kind"], "level": entry["level"]})
            self._grieve(LOST)

    def _grieve(self, share: float) -> None:
        if self.mood is not None:
            self.mood.grieves(share)

    # -- its name ----------------------------------------------------------------------------------------------------

    def _names(self, pet: dict, now: float) -> bool:
        if pet.get("name") or self.persona.extraversion < NAMES_FROM or now < self._name_at or not self.control.obeys:
            return False
        name = pet_name(self.rng, 0.3 + 0.5 * self.persona.conscientiousness, self._tries)
        if self.control.name(name):
            self._tries = 0
            log.info("Its pet is called %s", name)
            self.session.journal.write({"kind": "pet_named", "status": "ok", "pet": name})
            self._tell("named", name=name)
            return True
        self._tries += 1
        if self._tries >= NAME_TRIES:
            self._tries, self._name_at = 0, now + NAME_LATER_S
        return True

    # -- the talk ----------------------------------------------------------------------------------------------------

    def _tell(self, what: str, **words) -> None:
        say = self.say()
        if say is None or self.rng.random() >= TELLS * self.persona.extraversion:
            return
        kind = self.control.kind
        say(self.rng.choice(WORDS[what]).format(**{"kind": KINDS.get(kind.item if kind else 0, "пет"), **words}))

    def _collar(self) -> int | None:
        """The one the pet that is out was called by, as far as one can tell: two of a kind are told apart by the level."""
        kind, pet = self.control.kind, self.control.pet
        if kind is None or pet is None:
            return None
        same = [i for i, k in self.control.own() if k == kind]
        best = min(same, key=lambda i: abs(int(i.get("enchant") or 0) - pet.get("level", 0)), default=None)
        return best["object_id"] if best else None

    def brief(self) -> dict | None:
        """For who asks: the one that is out, else the oldest. ``kind``, ``level``, ``name`` and for how many days."""
        control, entry = self.control, None
        if control.kind is not None:
            item, level, name = control.kind.item, control.pet.get("level", 1), control.pet.get("name") or ""
            entry = self.memory.own.get(str(self._collar()))
        else:
            entry = max(self.memory.own.values(), key=lambda e: e["level"], default=None)
            if entry is None:
                return None
            item, level, name = entry["kind"], entry["level"], entry.get("name", "")
        days = int((time.time() - entry["since"]) // 86400) if entry else 0
        return {"kind": KINDS.get(item, "пет"), "level": level, "name": name, "days": days}


__all__ = ["KINDS", "PetLife"]

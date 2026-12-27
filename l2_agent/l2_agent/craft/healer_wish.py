"""
Whether a crafter raises a healer of its own: a second character on an account of its own that gives it the mana the
work takes (Recharge, from level 30 on). The player plays it as any other character; nobody hands it a level.
"""

from __future__ import annotations

import json
import random
from dataclasses import replace
from pathlib import Path

from ..config import CharacterConfig, State
from ..knowledge import Point
from ..nicks import nick
from ..regions import RACES
from ..session import SessionConfig
from .mana import RECHARGE

#: the mystic to begin with -> the first class that learns Recharge
HEALERS = {25: 29, 38: 42}
#: the level Recharge is learned at
RECHARGE_LEVEL = 30
#: raised, it is so many levels behind the crafter; it is played again when it falls back farther than the second
#: number. Over the last level it would need its second class, which it does not go for yet
BEHIND, TOO_FAR, LAST_LEVEL = 4, 8, 39
#: hours spent sitting for MP over the work from which on a player thinks of a healer: the keenest on money and the least
WAITED_H = (1.0, 4.0)
#: who cares less than this for money or for a long plan never does
ECONOMY_LEAST, PATIENCE_LEAST = 0.5, 0.4
#: how many of its sessions a player gives to the healer while it grows: the least and the keenest
SHARE = (0.35, 0.65)


class HealerWish:
    """The wish of the player behind the crafter ``main`` for a healer beside it."""

    def __init__(self, main: SessionConfig, persona, state_dir: Path, rng: random.Random | None = None):
        self.main = main
        self.persona = persona
        self.state_dir = state_dir
        self.rng = rng or random.Random()
        self.account = f"{main.account}h"

    def due(self) -> bool:
        """It has a healer already, or has sat for MP long enough to want one."""
        if self._state_path(self.account).exists():
            return True
        keen, patience = float(self.persona.economy), float(self.persona.conscientiousness)
        if keen < ECONOMY_LEAST or patience < PATIENCE_LEAST:
            return False
        waited = State.load(self._state_path(self.main.account)).mana_waited / 3600.0
        return waited >= WAITED_H[1] - (WAITED_H[1] - WAITED_H[0]) * self._keen()

    def grown(self) -> bool:
        """It can recharge the crafter as that one is now."""
        raised = State.load(self._state_path(self.account)).raised
        return raised > 0 and raised >= min(self._level() - TOO_FAR, LAST_LEVEL)

    def plays_healer(self) -> bool:
        """The healer this session, not the crafter?"""
        return self.due() and not self.grown() and self.rng.random() < SHARE[0] + (SHARE[1] - SHARE[0]) * self._keen()

    def login(self) -> SessionConfig:
        """The healer's account; its character is made at the first login."""
        base = self._base()
        create = dict(name=nick(self.account), race=RACES[base], female=self._drawn("female") < 0.6, class_id=base,
                      hair_style=1, hair_color=1, face=0)
        return replace(self.main, account=self.account, password=f"{self.account}pw", char_slot=0, create=create)

    def cfg(self, main: CharacterConfig) -> CharacterConfig:
        """
        It plays by its own judgement, not by the mind's directives, until it can recharge; its first class is set.
        """
        path = self._state_path(self.account)
        state = State.load(path)
        if state.profession != HEALERS[self._base()]:
            state.profession = HEALERS[self._base()]
            state.save(path)
        level = min(max(self._level() - BEHIND, RECHARGE_LEVEL), LAST_LEVEL)
        return replace(main, mind=False, goal_level=level, goal_skill=RECHARGE)

    def meeting(self) -> Point | None:
        """Where the crafter left the game: the healer goes there before it is only a window beside it."""
        spot = self._status().get("position")
        return Point(*(int(v) for v in spot)) if spot else None

    def _base(self) -> int:
        return sorted(HEALERS)[self._drawn("race") < 0.5]

    def _drawn(self, what: str) -> float:
        """Always the same for this healer."""
        return random.Random(f"healer/{what}/{self.account}").random()

    def _keen(self) -> float:
        return min(max((float(self.persona.economy) - ECONOMY_LEAST) / (1.0 - ECONOMY_LEAST), 0.0), 1.0)

    def _level(self) -> int:
        """The crafter's."""
        return int(self._status().get("level") or 0)

    def _status(self) -> dict:
        try:
            return json.loads((self.state_dir / "status" / f"{self.main.account}.json").read_text())
        except (OSError, ValueError):
            return {}

    def _state_path(self, account: str) -> Path:
        return self.state_dir / f"state_{account}.json"

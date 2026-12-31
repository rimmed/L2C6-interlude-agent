"""
A second character a crafter's player raises for the crafter's sake, on an account of its own. The player plays it as
any other character; nobody hands it a level. Which one and when: :mod:`.healer_wish`, :mod:`.smith_wish`.
"""

from __future__ import annotations

import json
import random
from dataclasses import replace
from pathlib import Path

from ..config import CharacterConfig, State
from ..newcomer import Newcomer
from ..session import SessionConfig


class TwinkWish:
    """The wish of the player behind the crafter ``main`` for one more character."""

    #: added to the crafter's account
    SUFFIX = ""
    #: who cares less than this for money or for a long plan never wants it
    ECONOMY_LEAST, PATIENCE_LEAST = 0.5, 0.4
    #: how many of its sessions a player gives to it: the least and the keenest
    SHARE = (0.35, 0.65)

    def __init__(self, main: SessionConfig, persona, state_dir: Path, rng: random.Random | None = None):
        self.main = main
        self.persona = persona
        self.state_dir = state_dir
        self.rng = rng or random.Random()
        self.account = f"{main.account}{self.SUFFIX}"
        self._newcomer: Newcomer | None = None

    # -- what each kind decides ------------------------------------------------------------------------------------------

    def profession(self) -> int:
        """The first class it goes for."""
        raise NotImplementedError

    def reason(self) -> bool:
        """The crafter has had enough of doing without."""
        raise NotImplementedError

    def plays(self) -> bool:
        """Whether this session is its, not the crafter's."""
        raise NotImplementedError

    # -- what they share -------------------------------------------------------------------------------------------------

    def due(self) -> bool:
        """It is there already, or the player has a reason and the character for it."""
        if self._state_path(self.account).exists():
            return True
        if float(self.persona.economy) < self.ECONOMY_LEAST or float(self.persona.conscientiousness) < self.PATIENCE_LEAST:
            return False
        return self.reason()

    def login(self) -> SessionConfig:
        """Its account; the player makes it and the character at the first login. The class is what the crafter needs."""
        if self._state_path(self.account).exists() and not Newcomer.known(self.account, self.state_dir):
            # raised before players made their accounts by themselves
            return replace(self.main, account=self.account, password=f"{self.account}pw", char_slot=0, create=None,
                           newcomer=None)
        if self._newcomer is None:
            self._newcomer = Newcomer(self.account, self.persona, self.state_dir, self.profession())
        return self._newcomer.join(self.main)

    def cfg(self, main: CharacterConfig) -> CharacterConfig:
        """How it plays; its first class is set."""
        path = self._state_path(self.account)
        state = State.load(path)
        if state.profession != self.profession():
            state.profession = self.profession()
            state.save(path)
        return main

    def _its_turn(self) -> bool:
        return self.rng.random() < self.SHARE[0] + (self.SHARE[1] - self.SHARE[0]) * self._keen()

    def _drawn(self, what: str) -> float:
        """Always the same for this character."""
        return random.Random(f"healer/{what}/{self.account}").random()

    def _keen(self) -> float:
        return min(max((float(self.persona.economy) - self.ECONOMY_LEAST) / (1.0 - self.ECONOMY_LEAST), 0.0), 1.0)

    def _enough(self, bounds: tuple[float, float]) -> float:
        """Between ``bounds``, the first for the keenest."""
        return bounds[1] - (bounds[1] - bounds[0]) * self._keen()

    def _status(self, account: str) -> dict:
        try:
            return json.loads((self.state_dir / "status" / f"{account}.json").read_text())
        except (OSError, ValueError):
            return {}

    def _state_path(self, account: str) -> Path:
        return self.state_dir / f"state_{account}.json"

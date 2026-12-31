"""
Takes an agent through its first login: it thinks up a login and a password (the server makes the account at the first
login with them), looks at the classes the server offers, chooses its character by its persona and finds a name nobody
has. The connection asks (:class:`l2_client.connection.CharacterMaker`), the newcomer answers. From the second login on
it only gives the login and the password.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Callable, Mapping
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING

from l2_client.connection import LoginRefused, LoginTicket

from ..profession import PROFESSIONS
from ..regions import RACES
from .account import AccountBook
from .choice import CharacterChoice
from .looks import Looks
from .names import NameMaker
from .taste import CharacterTaste

if TYPE_CHECKING:
    from ..persona import Persona
    from ..session import SessionConfig

log = logging.getLogger(__name__)

#: logins it tries at the port of the agents; at that of the people five wrong passwords shut out the whole address
LOGINS, LOGINS_AS_HUMAN = 6, 2
#: names it tries for one character
NAMES = 12
#: LoginFail: the password is wrong, which for a login just thought up means that it is somebody else's
WRONG_PASSWORD = 2
#: CharCreateFail
NAME_TAKEN, NAME_TOO_LONG, NAME_BAD = 2, 3, 4


class Newcomer:
    """The account ``name`` of an agent (its number in our files, not its login) and the character on it."""

    def __init__(self, name: str, persona: Persona, state_dir: Path, wanted: Mapping[int, float] | None = None):
        """``wanted``: the first classes that will do, each with its weight (a player that needs a healer); else any."""
        self.name = name
        self.persona = persona
        self.rng = random.Random(f"newcomer/{name}")  # a crash before the character is there changes no choice
        self.book = AccountBook(self.folder(state_dir), name)
        self.names = NameMaker(name, self.rng)
        self.taste = CharacterTaste(persona)
        self.choice: CharacterChoice | None = None
        self._wanted = wanted

    @staticmethod
    def folder(state_dir: Path) -> Path:
        return state_dir / "accounts"

    @classmethod
    def known(cls, name: str, state_dir: Path) -> bool:
        """It has an account of its own making."""
        return (cls.folder(state_dir) / f"{name}.json").exists()

    def join(self, cfg: SessionConfig) -> SessionConfig:
        """The session of this account. The account is in the book from now on."""
        log.debug("%s", self.book.account)
        return replace(cfg, account=self.name, password="", char_slot=0, create=None, newcomer=self)

    @property
    def profession(self) -> int:
        """The first class it made the character for, 0: there is no character yet."""
        return int((self.book.account.character or {}).get("profession") or 0)

    # -- the account -----------------------------------------------------------------------------------------------------

    def log_in(self, enter: Callable[[str, str], LoginTicket], as_human: bool = False) -> LoginTicket:
        """``enter(login, password)`` until the server takes a login; ``as_human``: through the port of the people."""
        left = LOGINS_AS_HUMAN if as_human else LOGINS
        while True:
            account = self.book.account
            left -= 1
            try:
                ticket = enter(account.login, account.password)
            except LoginRefused as e:
                if e.reason != WRONG_PASSWORD or account.confirmed or not left:
                    raise
                log.info("The login '%s' is somebody else's: another", account.login)
                self.book.think_up()
                continue
            if not account.confirmed:
                log.info("%s has the account '%s'", self.name, account.login)
                account.confirmed = True
                self.book.save()
            return ticket

    # -- the character: what the connection asks (CharacterMaker) ----------------------------------------------------------

    def look(self, templates: list[dict]) -> dict:
        offered = {t["class_id"] for t in templates}
        wanted = PROFESSIONS[self.rng.choices(list(self._wanted), list(self._wanted.values()))[0]] if self._wanted \
            else self.taste.choose(self.rng, offered)
        race = RACES[wanted.base]
        looks = Looks.choose(race, float(getattr(self.persona, "openness", 0.5)), self.rng)
        self.choice = CharacterChoice(name=self.names.first(), race=race, class_id=wanted.base, **asdict(looks),
                                      profession=wanted.class_id,
                                      reason="needed" if self._wanted else self.taste.reason(wanted.class_id))
        return self.choice.packet()

    def refused(self, reason: int) -> dict | None:
        if reason not in (NAME_TAKEN, NAME_TOO_LONG, NAME_BAD) or len(self.names.tried) >= NAMES:
            return None
        before = self.choice.name
        self.choice.name = self.names.after_taken() if reason == NAME_TAKEN else self.names.after_refused()
        log.info("The name '%s' is %s: '%s'", before, "taken" if reason == NAME_TAKEN else "not allowed", self.choice.name)
        return self.choice.packet()

    def created(self) -> None:
        self.book.account.character = asdict(self.choice)
        self.book.save()
        c = self.choice
        log.info("%s made '%s': %s to be, %s, hair %d/%d, face %d (%s)", self.name, c.name,
                 PROFESSIONS[c.profession].name, "female" if c.female else "male", c.hair_style, c.hair_color, c.face,
                 c.reason)

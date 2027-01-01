"""The login and password an agent has thought up, and the character it made with them: a record per account."""

from __future__ import annotations

import random
import secrets
import string
from dataclasses import asdict, dataclass, fields

from ..nicks import nick
from ..store import Record

#: what the login packet has room for
LOGIN_MOST, PASSWORD_MOST = 14, 16
PASSWORD_LEAST = 10


@dataclass
class Account:
    """An account on the login server."""

    login: str
    password: str
    #: the server let it in with them: from then on a refusal is no reason to think up others
    confirmed: bool = False
    #: the character made on it (``CharacterChoice``), ``None``: none yet
    character: dict | None = None

    def __repr__(self) -> str:
        return f"Account({self.login!r})"  # never the password: this gets into logs


class AccountBook:
    """
    Keeps the account of ``name``. It is written down before
    the first login: an agent that crashes in between comes back to its own account and leaves no orphan.
    """

    def __init__(self, record: Record, name: str, rng: random.Random | None = None):
        self.name = name
        self.record = record
        self.rng = rng or random.Random()
        self._account: Account | None = None

    @property
    def account(self) -> Account:
        """As it was written down, thought up at the first use."""
        if self._account is None:
            kept = self.record.load()
            if kept is not None:
                known = {f.name for f in fields(Account)}
                self._account = Account(**{k: v for k, v in kept.items() if k in known})
            else:
                self.think_up()
        return self._account

    def think_up(self) -> Account:
        """A new login (the last one is somebody else's) and password."""
        self._account = Account(self._login(), self._password())
        self.save()
        return self._account

    def save(self) -> None:
        self.record.commit(asdict(self._account))

    def _login(self) -> str:
        """A nickname with a number behind it, as people take them; not the name of the character."""
        number = str(self.rng.choice((self.rng.randint(10, 99), self.rng.randint(1975, 2012), self.rng.randint(100, 9999))))
        word = nick(f"login/{self.name}/{self.rng.random()}").lower().rstrip(string.digits)
        return word[:LOGIN_MOST - len(number)] + number

    @staticmethod
    def _password() -> str:
        signs = string.ascii_letters + string.digits
        size = PASSWORD_LEAST + secrets.randbelow(PASSWORD_MOST - PASSWORD_LEAST + 1)
        return "".join(secrets.choice(signs) for _ in range(size))

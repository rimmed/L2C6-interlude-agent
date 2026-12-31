"""The login and password an agent has thought up, and the character it made with them: one file per account."""

from __future__ import annotations

import json
import os
import random
import secrets
import string
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from ..nicks import nick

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
    Keeps the account of ``name`` in ``<folder>/<name>.json``, which only its owner may read. It is written down before
    the first login: an agent that crashes in between comes back to its own account and leaves no orphan.
    """

    def __init__(self, folder: Path, name: str, rng: random.Random | None = None):
        self.name = name
        self.path = folder / f"{name}.json"
        self.rng = rng or random.Random()
        self._account: Account | None = None

    @property
    def account(self) -> Account:
        """Read from the file, thought up at the first use."""
        if self._account is None:
            if self.path.exists():
                known = {f.name for f in fields(Account)}
                kept = json.loads(self.path.read_text(encoding="utf-8"))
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
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.unlink(missing_ok=True)
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            json.dump(asdict(self._account), f, indent=1)
        tmp.replace(self.path)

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

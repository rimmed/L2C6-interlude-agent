"""The login and password an agent has thought up, and the character it made with them: one file per account."""

from __future__ import annotations

import json
import os
import random
import re
import secrets
import string
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from ..nicks import nick

#: what the login packet has room for
LOGIN_MOST, PASSWORD_MOST = 14, 16
PASSWORD_LEAST = 10
#: letters of an agent's name in the login of one that has no number
NAME_KEPT = 6


def index_of(name: str) -> str:
    """
    Which agent an account belongs to, as its login and so the server's database say it: ``a401`` for ``aden401``, ``a401_2``
    for the second character of that one. Players never see a login. An agent without a number has its name there.
    """
    m = re.fullmatch(r"(?:.*[^\d_])?(\d{1,5})(_\d{1,2})?", name)
    if m is not None:
        return f"a{m[1]}{m[2] or ''}"
    return re.sub(r"[^a-z0-9]", "", name.lower())[:NAME_KEPT] or "agent"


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
        """The mark of the agent, then a nickname with a number behind it, as people take them; not the character's name."""
        mark, number = index_of(self.name) + "_", str(self.rng.randint(10, 99))
        word = nick(f"login/{self.name}/{self.rng.random()}").lower().rstrip(string.digits)
        return mark + word[:LOGIN_MOST - len(mark) - len(number)] + number

    @staticmethod
    def _password() -> str:
        signs = string.ascii_letters + string.digits
        size = PASSWORD_LEAST + secrets.randbelow(PASSWORD_MOST - PASSWORD_LEAST + 1)
        return "".join(secrets.choice(signs) for _ in range(size))

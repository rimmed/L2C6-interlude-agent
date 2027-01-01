"""Numbers for names: of the agents and their characters, and of all players and clans anybody met. Kept in memory."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from .database import ROWS, Transaction
from .tablemap import PIECES, Clan, Person, Who

OTHERS = {Person: ("person", "person_id"), Clan: ("known_clan", "clan_id")}


class Unknown(LookupError):
    """A piece of a character nobody has said whose it is."""


class NameBook:
    """What is learned in a transaction counts only once it is committed: :meth:`learned` / :meth:`forget`."""

    def __init__(self, now: Callable):
        self.now = now
        self._agents: dict[str, int] = {}
        #: account -> (agent, account, character)
        self._characters: dict[str, Who] = {}
        self._names: dict[type, dict[str, int]] = {Person: {}, Clan: {}}
        self._new: list[tuple[dict, str]] = []

    def learned(self) -> None:
        self._new.clear()

    def forget(self) -> None:
        """The transaction was rolled back, and the numbers with it."""
        for book, key in self._new:
            book.pop(key, None)
        self._new.clear()

    def _learn(self, book: dict, key: str, number):
        book[key] = number
        self._new.append((book, key))
        return number

    # -- its own -----------------------------------------------------------------------------------------------------------

    def find(self, t: Transaction, kind: str, key: str) -> Who | None:
        """Whose the piece is; ``None``: nobody's yet."""
        if PIECES[kind].of == "agent":
            agent = self._find_agent(t, key)
            return Who(agent) if agent else None
        return self._find_character(t, key)

    def owner(self, t: Transaction, kind: str, key: str, agent: str) -> Who:
        """The same, made when there is none. ``agent``: the player who owns the character ``key``."""
        return Who(self.agent(t, key)) if PIECES[kind].of == "agent" else self.character(t, key, agent)

    def _find_agent(self, t: Transaction, code: str) -> int | None:
        known = self._agents.get(code)
        if known is None:
            row = t.row("SELECT agent_id FROM agent WHERE code = %s", [code])
            if row:
                known = self._learn(self._agents, code, row["agent_id"])
        return known

    def agent(self, t: Transaction, code: str) -> int:
        known = self._find_agent(t, code)
        return known if known is not None else self._learn(
            self._agents, code, t.insert("agent", {"code": code, "created_at": self.now()}))

    def _find_character(self, t: Transaction, account: str) -> Who | None:
        known = self._characters.get(account)
        if known is None:
            row = t.row("SELECT a.agent_id, a.account_id, c.character_id FROM account a JOIN game_character c "
                        "USING (account_id) WHERE a.key_name = %s ORDER BY c.character_id LIMIT 1", [account])
            if row:
                known = self._learn(self._characters, account, Who(row["agent_id"], row["account_id"], row["character_id"]))
        return known

    def character(self, t: Transaction, account: str, agent: str) -> Who:
        known = self._find_character(t, account)
        if known is not None:
            return known
        if not agent:
            raise Unknown(f"whose character is {account}?")
        owner = self.agent(t, agent)
        first = t.row("SELECT 1 AS one FROM account WHERE agent_id = %s LIMIT 1", [owner]) is None
        number = t.insert("account", {"agent_id": owner, "key_name": account, "created_at": self.now()})
        character = t.insert("game_character", {"account_id": number, "kind": "first" if first else "other"})
        return self._learn(self._characters, account, Who(owner, number, character))

    # -- everybody ---------------------------------------------------------------------------------------------------------

    def numbers(self, t: Transaction, names: Iterable[Person | Clan]) -> None:
        """Look up those not known yet, and enter who is new."""
        for of, (table, number) in OTHERS.items():
            book = self._names[of]
            wanted = sorted({n for n in names if type(n) is of and n not in book})
            for at in range(0, len(wanted), ROWS):
                part = [str(n) for n in wanted[at:at + ROWS]]
                marks = ", ".join(["%s"] * len(part))
                sql = f"SELECT {number} AS number, name FROM {table} WHERE name IN ({marks})"
                found = {r["name"]: r["number"] for r in t.rows(sql, part)}
                missing = [n for n in part if n not in found]
                if missing:
                    found.update(zip(missing, t.insert_numbered(table, ("name",), [(n,) for n in missing])))
                for n in part:
                    self._learn(book, n, found[n])

    def number(self, value):
        """A name as its number, anything else as it is."""
        return self._names[type(value)][value] if type(value) in OTHERS else value

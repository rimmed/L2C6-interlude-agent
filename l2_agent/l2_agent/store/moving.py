"""
The memory of the agents from the JSON files into the tables and back again, and whether it is the same in both. By hand,
while the agents concerned do not play:

    python -m l2_agent.store look   [--state DIR] [--prefix aden]       reads the files alone, without a database
    python -m l2_agent.store import [--state DIR] [--prefix aden]       files -> tables, then compares
    python -m l2_agent.store compare [--state DIR] [--prefix aden]
    python -m l2_agent.store export --state DIR [--prefix aden]         tables -> files

The files are only read by the first three. An agent that is in the database already is left out unless ``--again``: what it
has lived through since would be lost.
"""

from __future__ import annotations

import json
import logging
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .database import Database
from .files import FileStore
from .tablekinds import OF_CHARACTER
from .tablemap import PIECES, TABLES, Who
from .vault import PasswordVault
from .writequeue import WriteQueue

log = logging.getLogger(__name__)

#: kept under the player's name for its first character
OWN = ("clan", "commissions", "offline", "orders", "stowed", "stockroom")
#: agents written between two looks at the database
PART = 20


@dataclass
class Player:
    """Whose files are whose. ``home``: the account of its first character."""

    name: str
    home: str
    accounts: list[str] = field(default_factory=list)


@dataclass
class Done:
    """What came of it: kind -> how many."""

    pieces: Counter = field(default_factory=Counter)
    damaged: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    different: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    missing: list[str] = field(default_factory=list)
    left_out: list[str] = field(default_factory=list)

    def lines(self) -> Iterator[str]:
        yield f"{sum(self.pieces.values())} pieces: " + ", ".join(f"{k} {n}" for k, n in sorted(self.pieces.items()))
        for what, names in (("damaged", self.damaged), ("refused", self.refused), ("missing in the tables", self.missing),
                            ("in the database already, left out", self.left_out)):
            if names:
                yield f"{what}: {len(names)}: {', '.join(names[:20])}"
        for kind, names in sorted(self.different.items()):
            yield f"different: {kind} {len(names)}: {', '.join(names[:5])}"

    @property
    def good(self) -> bool:
        return not (self.damaged or self.refused or self.missing or self.different)


def players(root: Path, prefix: str = "") -> list[Player]:
    """Those whose first account begins with ``prefix``, by what the characters tell of themselves and the rosters."""
    agent_of: dict[str, str] = {}
    homes: dict[str, str] = {}
    pilots: dict[str, str] = {}
    for path in sorted((root / "status").glob("*.json")):
        told = _read(path) or {}
        if told.get("agent"):
            agent_of[path.stem] = told["agent"]
        elif told.get("pilot"):
            pilots[path.stem] = told["pilot"]
    for path in sorted((root / "mind").glob("*/status.json")):  # the folder is the home
        told = _read(path) or {}
        if told.get("agent"):
            homes[told["agent"]] = path.parent.name
            agent_of.setdefault(path.parent.name, told["agent"])
            if told.get("account"):
                agent_of.setdefault(told["account"], told["agent"])
    for path in sorted((root / "roster").glob("*.json")):
        kept = _read(path) or {}
        for member in kept.get("members") or ():
            agent_of[member["account"]] = path.stem
    for account, pilot in pilots.items():
        if pilot in agent_of:
            agent_of.setdefault(account, agent_of[pilot])
    for path in sorted((root / "accounts").glob("*.json")):  # it thought up a login and has not played yet
        agent_of.setdefault(path.stem, path.stem)
    out: dict[str, Player] = {}
    for account, agent in sorted(agent_of.items()):
        out.setdefault(agent, Player(agent, homes.get(agent, account))).accounts.append(account)
    for p in out.values():
        p.accounts = sorted({p.home, *p.accounts}, key=lambda a: (a != p.home, a))
    return [p for p in out.values() if p.home.startswith(prefix)]


def _read(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def pieces(store: FileStore, player: Player, done: Done) -> Iterator[tuple[str, str, Any]]:
    """(kind, key, data) of all it keeps; the first character comes first."""
    for account in player.accounts:
        for kind in sorted(OF_CHARACTER, key=lambda k: (k != "state", k)):
            paths = [store.path(kind, account)]
            if account == player.home and kind in OWN and player.name != account:
                paths.append(store.path(kind, player.name))
            there = [p for p in paths if p.exists()]
            if there:
                yield from _piece(store, kind, account, max(there, key=lambda p: p.stat().st_mtime_ns), done)
    for kind in PIECES:
        path = store.path(kind, player.name)
        if kind not in OF_CHARACTER and path.exists():
            yield from _piece(store, kind, player.name, path, done)


def _piece(store: FileStore, kind: str, key: str, path: Path, done: Done) -> Iterator[tuple[str, str, Any]]:
    data = _read(path)
    if data is None:
        done.damaged.append(f"{kind} of {key}")
    else:
        done.pieces[kind] += 1
        yield kind, key, data


class Mover:
    """``vault``: for the passwords; the files have them plain."""

    def __init__(self, root: Path, database: Database | None, vault: PasswordVault | None = None, spool=None):
        self.files = FileStore(root)
        self.root = Path(root)
        self.database = database
        self.vault = vault
        self.spool = spool

    # -- files alone ---------------------------------------------------------------------------------------------------------

    def look(self, prefix: str = "") -> Done:
        """Whether each file can be turned into rows."""
        done = Done()
        for p in players(self.root, prefix):
            for kind, key, data in pieces(self.files, p, done):
                try:
                    rows(kind, data if kind != "account" else {**data, "password": ["00", 1]})
                except Exception as exc:  # noqa: BLE001 - told, not stopped by
                    done.refused.append(f"{kind} of {key} ({type(exc).__name__}: {exc})")
        return done

    # -- into the tables -----------------------------------------------------------------------------------------------------

    def bring(self, prefix: str = "", again: bool = False) -> Done:
        done, queue = Done(), WriteQueue(self.database, self.spool)
        there = self._there()
        for n, p in enumerate(players(self.root, prefix)):
            if p.name in there and not again:
                done.left_out.append(p.name)
                continue
            written = set()
            for kind, key, data in pieces(self.files, p, done):
                written.add((kind, key))
                queue.save(kind, key, p.name, self._hide(kind, key, data))
            if p.name in there:  # an offline store it has come back from since the last time
                for kind, key in _may_go(p) - written:
                    queue.save(kind, key, p.name, None)
            if n % PART == PART - 1:
                self._flush(queue)
        self._flush(queue)
        done.refused += [f"{d['kind']} of {d['key']}" for path in sorted((self.spool.folder / "refused").glob("*.json"))
                         if (d := _read(path))]
        return done

    @staticmethod
    def _flush(queue: WriteQueue) -> None:
        if not queue.flush():
            raise RuntimeError("the database is away: begin again with --again")

    def _there(self) -> set[str]:
        with self.database.transaction() as t:
            return {r["code"] for r in t.rows("SELECT code FROM agent")}

    def _hide(self, kind: str, key: str, data: Any) -> Any:
        if kind != "account":
            return data
        secret, version = self.vault.encrypt(data["password"], key)
        return {**data, "password": [secret.hex(), version]}

    def _show(self, kind: str, key: str, data: Any) -> Any:
        if kind != "account" or data is None:
            return data
        secret, version = data["password"]
        return {**data, "password": self.vault.decrypt(bytes.fromhex(secret), version, key)}

    # -- the same? -----------------------------------------------------------------------------------------------------------

    def compare(self, prefix: str = "", skip: set[str] | frozenset = frozenset()) -> Done:
        """Every file with what the tables give back, both as rows: what a class leaves out or fills in does not count."""
        done, queue = Done(), WriteQueue(self.database, self.spool)
        for p in players(self.root, prefix):
            if p.name in skip:
                continue
            found = set()
            for kind, key, data in pieces(self.files, p, done):
                found.add((kind, key))
                try:
                    mine = self._rows(kind, data)
                except Exception as exc:  # noqa: BLE001 - told, not stopped by
                    done.refused.append(f"{kind} of {key} ({type(exc).__name__})")
                    continue
                got = self._show(kind, key, queue.load(kind, key))
                if got is None:
                    if any(mine.values()):
                        done.missing.append(f"{kind} of {key}")
                    continue
                theirs = self._rows(kind, json.loads(json.dumps(got)))
                if kind in ("clan", "clan_heard"):  # one opinion of a clan for the player, whoever heard of it
                    for of in (mine, theirs):
                        of.pop("clan_opinion", None)
                for table in sorted(set(mine) | set(theirs)):
                    if _plain(table, mine.get(table, {})) != _plain(table, theirs.get(table, {})):
                        done.different[f"{kind} ({table})"].append(key)
            for kind, key in sorted(_may_go(p) - found):
                if queue.load(kind, key) is not None:
                    done.different[f"{kind} (only in the tables)"].append(key)
        return done

    @staticmethod
    def _rows(kind: str, data: Any) -> dict[str, dict]:
        if kind != "account":
            return rows(kind, data)
        # compared plain, and nowhere printed
        return rows(kind, {**data, "password": [data["password"].encode().hex(), 1]})

    # -- back into files -----------------------------------------------------------------------------------------------------

    def give(self, prefix: str = "") -> Done:
        """All there is, under the names the files always had."""
        done, queue = Done(), WriteQueue(self.database, self.spool)
        with self.database.transaction() as t:
            found = t.rows("SELECT g.code, a.key_name, c.kind FROM agent g JOIN account a USING (agent_id) "
                           "JOIN game_character c USING (account_id) ORDER BY g.code, c.kind <> 'first', a.key_name")
        of: dict[str, Player] = {}
        for r in found:
            of.setdefault(r["code"], Player(r["code"], r["key_name"])).accounts.append(r["key_name"])
        for p in of.values():
            if not p.home.startswith(prefix):
                continue
            for kind in PIECES:
                for key in p.accounts if kind in OF_CHARACTER else (p.name,):
                    data = self._show(kind, key, queue.load(kind, key))
                    if data is None:
                        continue
                    done.pieces[kind] += 1
                    for name in {p.name if key == p.home and kind in OWN else key, *([key] if kind == "stockroom" else [])}:
                        self.files.save(kind, name, data)
        return done


def _may_go(player: Player) -> set[tuple[str, str]]:
    """The pieces that may be there today and gone tomorrow."""
    return {(kind, key) for kind, piece in PIECES.items() if all(TABLES[t].way in ("own", "bag") for t in piece.tables)
            for key in (player.accounts if kind in OF_CHARACTER else (player.name,))}


def rows(kind: str, data: Any) -> dict[str, dict]:
    """The rows a piece would make, whoever it belongs to."""
    accounts: dict[str, int] = {}
    who = Who(1, 1, 1)
    if PIECES[kind].others:
        return PIECES[kind].to_rows(data, who, lambda account: accounts.setdefault(account, hash(account))).tables
    return PIECES[kind].to_rows(data, who).tables


def _plain(table: str, of: dict) -> Any:
    """What the order of the rows, the last digit of a number and how JSON was written do not change."""
    if TABLES[table].way == "bag":
        return sorted((_columns(c) for c in of.values()), key=repr)
    return {key: _columns(c) for key, c in of.items()}


def _columns(columns: dict) -> list:
    return sorted((c, _value(v)) for c, v in columns.items() if v not in (None, False, 0, "", "{}", "[]", "null"))


def _value(v: Any) -> Any:
    if isinstance(v, str) and v[:1] in "[{":
        try:
            return repr(_sorted(json.loads(v)))
        except ValueError:
            return v
    return _sorted(v)


def _sorted(v: Any) -> Any:
    if isinstance(v, dict):
        return sorted((k, _sorted(x)) for k, x in v.items())
    if isinstance(v, list):
        return [_sorted(x) for x in v]
    return float(f"{v:.6g}") if isinstance(v, (int, float)) and not isinstance(v, bool) else v

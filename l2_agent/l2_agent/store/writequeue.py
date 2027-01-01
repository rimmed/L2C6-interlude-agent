"""
Everything that is written to the agents' tables goes through here, once a second and all in one transaction. Of a piece
that was saved five times in that second only the last is written, and of that only the rows that differ from what is in
the tables already.

One thread does it all, so no two writers of this service ever wait for each other. When the database is away the pieces
wait, in memory and in the :class:`~.spool.Spool`.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict
from concurrent.futures import Future
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from .base import StoreUnavailable
from .database import Database, Transaction, may_repeat, name
from .history import History, Told
from .namebook import NameBook, Unknown
from .spool import BAD, Spool
from .tablemap import OTHERS_OF, PIECES, TABLES, Rows, Who

log = logging.getLogger(__name__)

EVERY_S = 1.0
#: the database is asked again so long after it was found away
AWAY_S = 5.0
#: pieces in one transaction
BATCH = 300


@dataclass
class Waiting:
    """A piece to be written. ``data`` is ``None`` when it is to be removed."""

    agent: str
    data: Any
    commits: list[Future] = field(default_factory=list)
    spooled: bool = False


@dataclass
class Known:
    """What of a piece is in the tables: table -> key -> the hash of the row, or its columns (``merge``)."""

    rows: dict[str, dict] = field(default_factory=dict)
    #: table -> hash -> the numbers of such rows (``bag``)
    bags: dict[str, dict[int, list[int]]] = field(default_factory=dict)


def digest(columns: dict) -> int:
    """Python gives -1 and -2 the same hash, so -1 goes under another name."""
    return hash(tuple((c, "minus one" if v == -1 else v) for c, v in columns.items()))


class Batch:
    """The changes of several pieces, gathered so that each table is written in few statements."""

    def __init__(self, t: Transaction, names: NameBook):
        self.t = t
        self.names = names
        #: (table, columns) -> rows with their keys
        self.upserts: dict[tuple, list[tuple]] = defaultdict(list)
        self.updates: list[tuple[str, tuple, dict]] = []
        self.merges: list[tuple[str, tuple, dict, dict | None]] = []
        self.deletes: dict[str, list[tuple]] = defaultdict(list)
        self.inserts: dict[tuple, list[tuple[int, tuple, dict, dict]]] = defaultdict(list)
        self.numbers: dict[str, list[tuple]] = defaultdict(list)

    def add(self, kind: str, rows: Rows, known: Known) -> Known:
        """What has to be done for a piece; what will be in the tables then."""
        after = Known()
        for table in PIECES[kind].tables:
            spec, new, old = TABLES[table], rows.tables.get(table, {}), known.rows.get(table, {})
            if spec.way == "bag":
                after.bags[table] = self._bag(table, spec, new, known.bags.get(table, {}))
                continue
            if spec.way == "merge":
                for key, columns in new.items():
                    if old.get(key) != columns:
                        self.merges.append((table, key, columns, old.get(key)))
                after.rows[table] = {**old, **new}
                continue
            now = {key: digest(columns) for key, columns in new.items()}
            for key, columns in new.items():
                if old.get(key) != now[key]:
                    if spec.way == "there":
                        self.updates.append((table, key, columns))
                    else:
                        self.upserts[table, tuple(columns)].append((*key, *columns.values()))
            if spec.way == "own":
                self.deletes[table] += [key for key in old if key not in now]
            after.rows[table] = now
        return after

    def _bag(self, table: str, spec, new: dict, old: dict[int, list[int]]) -> dict[int, list[int]]:
        after: dict[int, list[int]] = {}
        left = {h: list(numbers) for h, numbers in old.items()}
        for (owner, _), columns in new.items():
            h = digest(columns)
            if left.get(h):
                after.setdefault(h, []).append(left[h].pop(0))
            else:
                self.inserts[table, tuple(columns)].append((h, (owner, *columns.values()), after, columns))
        if not spec.keeps:
            self.numbers[table] += [(n,) for numbers in left.values() for n in numbers]
        return after

    def write(self) -> None:
        t, number = self.t, self.names.number
        everything = [v for rows in self.upserts.values() for row in rows for v in row]
        everything += [v for _, key, columns in self.updates for v in (*key, *columns.values())]
        everything += [v for _, key, columns, _ in self.merges for v in (*key, *columns.values())]
        everything += [v for rows in self.inserts.values() for _, row, _, _ in rows for v in row]
        everything += [v for keys in self.deletes.values() for key in keys for v in key]
        self.names.numbers(t, [v for v in everything if type(v) in OTHERS_OF])
        for table, key, columns in self.updates:
            self._update(table, key, {c: number(v) for c, v in columns.items()})
        for (table, columns), rows in self.upserts.items():
            t.insert_all(table, (*TABLES[table].key, *columns), [tuple(map(number, row)) for row in rows], update=columns)
        for table, key, columns, before in self.merges:
            self._merge(table, key, columns, before)
        for table, keys in self.deletes.items():
            if keys:
                t.delete(table, TABLES[table].key, [tuple(map(number, key)) for key in keys])
        for table, numbers in self.numbers.items():
            if numbers:
                t.delete(table, (TABLES[table].number,), numbers)
        for (table, columns), rows in self.inserts.items():
            given = t.insert_numbered(table, (*TABLES[table].key, *columns), [tuple(map(number, r[1])) for r in rows])
            for (h, _, after, _), n in zip(rows, given):
                after.setdefault(h, []).append(n)

    def _update(self, table: str, key: tuple, columns: dict, sets: dict[str, str] | None = None) -> None:
        text = ", ".join((sets or {}).get(c) or f"{name(c)} = %s" for c in columns)
        where = " AND ".join(f"{name(k)} = %s" for k in TABLES[table].key)
        self.t.execute(f"UPDATE {name(table)} SET {text} WHERE {where}", [*columns.values(), *map(self.names.number, key)])

    def _merge(self, table: str, key: tuple, columns: dict, before: dict | None) -> None:
        """Only what this piece changed, and the feeling as a change of it: the other process has its say as well."""
        spec, number = TABLES[table], self.names.number
        delta = spec.delta
        add = f"{name(delta)} = ROUND(GREATEST(-1, LEAST(1, {name(delta)} + %s)), 3)"
        if before is not None:
            changed = {c: number(v) for c, v in columns.items() if before.get(c) != v}
            if delta in changed:
                changed[delta] = columns[delta] - before[delta]
            self._update(table, key, changed, {delta: add})
            return
        # new to this piece, perhaps not to the other: what it knows nothing of stays as it is
        told = {c: number(v) for c, v in columns.items() if c != delta and v not in (None, 0, "", "[]", "{}")}
        names = (*spec.key, *columns)
        tail = ", ".join([add, *(f"{name(c)} = VALUES({name(c)})" for c in told)])
        self.t.execute(f"INSERT INTO {name(table)} ({', '.join(map(name, names))}) VALUES "
                       f"({', '.join(['%s'] * len(names))}) ON DUPLICATE KEY UPDATE {tail}",
                       [*map(number, key), *map(number, columns.values()), columns[delta]])


class WriteQueue:
    """``start`` the thread, or call :meth:`flush` by hand (tests)."""

    def __init__(self, database: Database, spool: Spool, names: NameBook | None = None, host: str = ""):
        self.database = database
        self.spool = spool
        self.names = names or NameBook(lambda: datetime.now(UTC))
        self.history = History(self.names, host)
        self.known: dict[tuple[str, str], Known] = {}
        self.waiting: dict[tuple[str, str], Waiting] = {}
        #: what happened, in the order it was told
        self.told: list[Told] = []
        self._put_by = bool(spool.history())
        self.counts = {"history": 0, "saves": 0, "written": 0, "flushes": 0, "refused": 0, "seconds": 0.0, "slowest": 0.0}
        self._lock = threading.Lock()
        #: one at a time at the tables
        self._at_work = threading.RLock()
        self._wake = threading.Event()
        self._stop = False
        self._away_until = 0.0
        self._thread: threading.Thread | None = None
        for kind, key, agent, data in spool.left():
            self.waiting[kind, key] = Waiting(agent, data, spooled=True)
        if self.waiting:
            log.info("%d pieces are left from before", len(self.waiting))

    # -- what is asked of it -------------------------------------------------------------------------------------------------

    def save(self, kind: str, key: str, agent: str, data: Any) -> None:
        self._put(kind, key, agent, data)

    def commit(self, kind: str, key: str, agent: str, data: Any) -> Future:
        """Done when it is in the tables, or on the disk while the database is away."""
        done: Future = Future()
        self._put(kind, key, agent, data, done)
        self._wake.set()
        return done

    def _put(self, kind: str, key: str, agent: str, data: Any, done: Future | None = None) -> None:
        if kind not in PIECES:
            raise ValueError(f"no such piece: {kind!r}")
        if data is None and any(TABLES[t].way not in ("own", "bag") for t in PIECES[kind].tables):
            raise ValueError(f"{kind} cannot be removed")
        with self._lock:
            before = self.waiting.get((kind, key))
            self.waiting[kind, key] = Waiting(agent, data, [*(before.commits if before else []), *([done] if done else [])])
            self.counts["saves"] += 1

    def append(self, account: str, agent: str, rows: list) -> None:
        """What happened to a character."""
        with self._lock:
            self.told.append((account, agent, rows))

    def load(self, kind: str, key: str) -> Any | None:
        """The piece as it was saved last; :class:`StoreUnavailable` when the database is away."""
        with self._at_work:
            with self._lock:
                behind = bool(self.waiting)
            if behind and not self.flush():
                raise StoreUnavailable("the database is away")
            with self.database.transaction() as t:
                who = self.names.find(t, kind, key)
                data = PIECES[kind].from_rows(t, who) if who else None
                if data is not None:
                    self.known[kind, key] = self._read(t, kind, who, data)
            self.names.learned()
        return data

    # -- writing -------------------------------------------------------------------------------------------------------------

    def _rows(self, t: Transaction, kind: str, who: Who, agent: str, data: Any) -> Rows:
        piece = PIECES[kind]
        if data is None:
            return Rows()
        if piece.others:
            return piece.to_rows(data, who, lambda account: self.names.character(t, account, agent).character)
        return piece.to_rows(data, who)

    def _read(self, t: Transaction, kind: str, who: Who, data: Any) -> Known:
        """What is in the tables of a piece just read."""
        known = Known()
        code = t.row("SELECT code FROM agent WHERE agent_id = %s", [who.agent])["code"]
        for table, rows in self._rows(t, kind, who, code, data).tables.items():
            spec = TABLES[table]
            if spec.way != "bag":
                known.rows[table] = dict(rows) if spec.way == "merge" else {k: digest(c) for k, c in rows.items()}
                continue
            bag = known.bags.setdefault(table, {})
            numbers = self._numbers(t, table, spec, next(iter(rows))[0]) if not spec.keeps else None
            for columns in rows.values():
                bag.setdefault(digest(columns), []).append(
                    numbers[columns["item_id"] if table == "price_seen" else 0].pop(0) if numbers is not None else 0)
        return known

    @staticmethod
    def _numbers(t: Transaction, table: str, spec, owner: int) -> dict[int, list[int]]:
        """The numbers of a bag in the order its rows were read in; the prices are read by item."""
        item = "item_id" if table == "price_seen" else "0"
        order = "left_at IS NULL, left_at" if table == "clan_membership" else "seen_at"
        out = defaultdict(list)
        for r in t.rows(f"SELECT {name(spec.number)} AS n, {item} AS item FROM {name(table)} "
                        f"WHERE {name(spec.key[0])} = %s ORDER BY {order}, n", [owner]):
            out[r["item"]].append(r["n"])
        return out

    def _write(self, t: Transaction, part: dict[tuple[str, str], Waiting]) -> dict[tuple[str, str], Known]:
        batch, after = Batch(t, self.names), {}
        for (kind, key), w in part.items():
            who = self.names.owner(t, kind, key, w.agent)
            known = self.known.get((kind, key))
            if known is None:
                there = PIECES[kind].from_rows(t, who)
                known = self._read(t, kind, who, there) if there is not None else Known()
            after[kind, key] = batch.add(kind, self._rows(t, kind, who, w.agent, w.data), known)
        batch.write()
        return after

    def flush(self) -> bool:
        """Write all that waits; whether the database took it (or said why not)."""
        with self._at_work:
            with self._lock:
                todo, self.waiting = self.waiting, {}
                told, self.told = self.told, []
            if not (todo or told or self._put_by):
                return True
            started = time.perf_counter()
            items = list(todo.items())
            for at in range(0, len(items), BATCH):
                try:
                    self._batch(dict(items[at:at + BATCH]))
                except StoreUnavailable as exc:
                    self._away(dict(items[at:]), exc, told)
                    return False
            try:
                self._tell(told)
            except StoreUnavailable as exc:
                self._away({}, exc, told)
                return False
            self._away_until = 0.0
            took = time.perf_counter() - started
            self.counts["flushes"] += 1
            self.counts["seconds"] += took
            self.counts["slowest"] = max(self.counts["slowest"], took)
            return True

    def _tell(self, told: list[Told]) -> None:
        """First what was put by, file by file, then ``told``, from which goes what is written."""
        for path in self.spool.history() if self._put_by else ():
            self._happened(self.spool.read(path))
            path.unlink(missing_ok=True)
        self._put_by = False
        while told:
            self._happened(told[:BATCH])
            del told[:BATCH]

    def _happened(self, told: list[Told]) -> None:
        for _ in range(3):
            try:
                with self.database.transaction() as t:
                    done = self.history.write(t, told)
            except StoreUnavailable:
                self.names.forget()
                self.history.forget()
                raise
            except Exception as exc:  # noqa: BLE001 - one bad row must not keep the others out
                self.names.forget()
                self.history.forget()
                if may_repeat(exc):
                    continue
                if len(told) > 1:
                    for one in told:
                        self._happened([one])
                    return
                log.error("The history of %s was refused: %s", told[0][0] if told else "", type(exc).__name__)
                self.counts["refused"] += 1
                self.spool.put_by(told, BAD)
                return
            self.names.learned()
            self.counts["history"] += done
            return
        raise StoreUnavailable("other writers hold the tables")

    def _batch(self, part: dict[tuple[str, str], Waiting]) -> None:
        for _ in range(3):
            try:
                with self.database.transaction() as t:
                    after = self._write(t, part)
            except StoreUnavailable:
                self.names.forget()
                raise
            except Exception as exc:  # noqa: BLE001 - one bad piece must not keep the others out
                self.names.forget()
                if may_repeat(exc):
                    continue
                if len(part) > 1:
                    for record, w in part.items():
                        self._batch({record: w})
                    return
                self._refuse(part, exc)
                return
            self.names.learned()
            self.known.update(after)
            self.counts["written"] += len(part)
            for (kind, key), w in part.items():
                self.spool.done(kind, key)
                for done in w.commits:
                    done.set_result(None)
            return
        raise StoreUnavailable("other writers hold the tables")

    def _refuse(self, part: dict, exc: Exception) -> None:
        ((kind, key), w), = part.items()
        # not the text of the error: it may quote the data
        log.error("%s of %s was refused: %s %s", kind, key, type(exc).__name__, exc if isinstance(exc, Unknown) else
                  exc.args[0] if exc.args and isinstance(exc.args[0], int) else "", exc_info=log.isEnabledFor(logging.DEBUG))
        self.counts["refused"] += 1
        self.known.pop((kind, key), None)
        self.spool.refuse(kind, key, w.agent, w.data)
        for done in w.commits:
            done.set_exception(ValueError(f"{kind} of {key} was refused: {type(exc).__name__}"))

    def _away(self, part: dict[tuple[str, str], Waiting], exc: Exception, told: list[Told] = ()) -> None:
        if told:
            try:
                self.spool.put_by(told)
                self._put_by = True
            except OSError as broken:
                log.error("The spool takes nothing: %s", broken)
        if not self._away_until:
            log.warning("%s: %d pieces wait", exc, len(part))
        self._away_until = time.monotonic() + AWAY_S
        for (kind, key), w in part.items():
            if not w.spooled:
                try:
                    self.spool.keep(kind, key, w.agent, w.data)
                    w.spooled = True
                except OSError as broken:
                    log.error("The spool takes nothing: %s", broken)
                    continue
            for done in w.commits:
                done.set_result(None)
            w.commits = []
        with self._lock:
            for record, w in part.items():
                newer = self.waiting.get(record)
                if newer is None:
                    self.waiting[record] = w
                else:
                    newer.commits = [*w.commits, *newer.commits]

    # -- the thread ----------------------------------------------------------------------------------------------------------

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="writer", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop:
            self._wake.wait(EVERY_S)
            self._wake.clear()
            if self._stop:
                return
            if time.monotonic() < self._away_until:
                with self._lock:
                    urgent = {r: w for r, w in self.waiting.items() if w.commits}
                    for r in urgent:
                        del self.waiting[r]
                if urgent:  # nobody waits for the database
                    self._away(urgent, StoreUnavailable("the database is away"))
                continue
            try:
                self.flush()
            except Exception:  # noqa: BLE001 - without this thread nothing is ever written
                log.exception("Writing failed")

    def stop(self) -> None:
        """Write what waits; what cannot be written is in the spool."""
        self._stop = True
        self._wake.set()
        if self._thread is not None:
            self._thread.join(30.0)
        self.flush()

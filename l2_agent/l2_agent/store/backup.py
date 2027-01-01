"""
A copy of the agents' memory on another disk, every night, and the way back. It is made by the code and not by
``mariadb-dump``, which the machine of the agents does not have; the file is SQL, a statement on each line.

Of what the tables hold only the events are left out: they are forgotten after two weeks anyway. The passwords in it are
encrypted: the key file is not in the copy and has to be kept elsewhere.
"""

from __future__ import annotations

import gzip
import json
import logging
import os
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from .database import Database, name

log = logging.getLogger(__name__)

FOLDER = Path.home() / "backup" / "aden-agents"
#: kept: the last days, and the first copy of each of the last weeks
DAYS, WEEKS = 7, 4
#: not copied. Who plays where is true only for the moment
LEFT_OUT = ("event", "agent_lease")
VERSIONS = "schema_version"
#: rows in one statement, and read at once
ROWS = 500
LAST = "-- complete "


class BackupError(RuntimeError):
    """There is no copy, or it cannot be used."""


class Backup:
    """``database``: of a user who may read all (to make one), or may write all (to restore one)."""

    def __init__(self, database: Database, folder: Path = FOLDER, clock: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self.database = database
        self.folder = Path(folder)
        self.clock = clock

    def path(self, day: date) -> Path:
        return self.folder / f"aden-{day:%Y-%m-%d}.sql.gz"

    def files(self) -> dict[date, Path]:
        """The whole ones, by their day."""
        return {datetime.strptime(p.name, "aden-%Y-%m-%d.sql.gz").date(): p for p in sorted(self.folder.glob("aden-*.sql.gz"))}

    # -- making one ----------------------------------------------------------------------------------------------------------

    def make(self) -> tuple[Path, dict[str, int]]:
        """All tables as they are at one moment, while the agents play on; the rows of each."""
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = self.path(self.clock().date())
        new, rows = path.with_suffix(".tmp"), {}
        new.unlink(missing_ok=True)
        with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as raw, \
                gzip.open(raw, "wt", compresslevel=6, encoding="utf-8", newline="\n") as out, self.database.transaction() as t:
            t.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            t.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
            out.write(f"-- aden_agents, {self.clock():%Y-%m-%d %H:%M:%S} UTC\n")
            for table in self._tables(t):
                if table not in LEFT_OUT:
                    rows[table] = self._copy(t, table, out)
            out.write(LAST + json.dumps(rows) + "\n")
            out.flush()
        with open(new, "rb") as f:
            os.fsync(f.fileno())
        if self.check(new) != rows:
            raise BackupError("the copy does not read back as it was written")
        new.replace(path)
        return path, rows

    @staticmethod
    def _tables(t) -> list[str]:
        return [r["t"] for r in t.rows("SELECT table_name AS t FROM information_schema.tables WHERE table_schema = DATABASE() "
                                       "AND table_type = 'BASE TABLE' ORDER BY table_name")]

    @staticmethod
    def _copy(t, table: str, out) -> int:
        count, head = 0, ""
        for part in t.stream(f"SELECT * FROM {name(table)}", ROWS):
            head = head or f"INSERT INTO {name(table)} ({', '.join(map(name, part[0]))}) VALUES "
            out.write(head + ",".join(f"({','.join(_literal(t, v) for v in row.values())})" for row in part) + ";\n")
            count += len(part)
        return count

    # -- looking after them --------------------------------------------------------------------------------------------------

    def check(self, path: Path) -> dict[str, int]:
        """Reads it to its end; the rows of each table as it says itself."""
        last = ""
        try:
            with gzip.open(path, "rt", encoding="utf-8", newline="\n") as f:
                for line in f:
                    last = line
        except (OSError, EOFError, ValueError) as exc:
            raise BackupError(f"{path.name} is damaged: {exc}") from exc
        if not last.startswith(LAST):
            raise BackupError(f"{path.name} has no end")
        return json.loads(last[len(LAST):])

    def tidy(self, days: int = DAYS, weeks: int = WEEKS) -> list[Path]:
        """Deletes what is neither of the last ``days`` copies nor the first of one of the last ``weeks`` weeks."""
        files = self.files()
        keep, first = set(sorted(files)[-days:]), {}
        for day in sorted(files):
            first.setdefault(day - timedelta(days=day.weekday()), day)
        keep |= {first[week] for week in sorted(first)[-weeks:]}
        old = [path for day, path in files.items() if day not in keep]
        for path in old:
            path.unlink()
        return old

    # -- the way back --------------------------------------------------------------------------------------------------------

    def restore(self, path: Path) -> dict[str, int]:
        """Into tables made by the same SQL files and still empty. All of it or nothing."""
        rows = self.check(path)
        with self.database.transaction() as t:
            there = set(self._tables(t))
            if missing := sorted(set(rows) - there):
                raise BackupError(f"no such tables here: {', '.join(missing)}; first: python -m l2_agent.store migrate")
            if full := [x for x in sorted(there - {VERSIONS}) if t.row(f"SELECT 1 AS one FROM {name(x)} LIMIT 1")]:
                raise BackupError(f"not empty: {', '.join(full)}")
            mine = {(r["version"], r["checksum"]) for r in t.rows(f"SELECT version, checksum FROM {VERSIONS}")}
            t.execute("SET FOREIGN_KEY_CHECKS = 0")
            try:
                with gzip.open(path, "rt", encoding="utf-8", newline="\n") as f:
                    for line in f:
                        if line.startswith(f"INSERT INTO {name(VERSIONS)} "):
                            self._same_tables(t, line, mine)
                        elif line.startswith("INSERT INTO "):
                            t.execute(line[:-2])
            finally:
                t.execute("SET FOREIGN_KEY_CHECKS = 1")
            got = {x: t.row(f"SELECT COUNT(*) AS n FROM {name(x)}")["n"] for x in rows if x != VERSIONS}
            if got != {x: n for x, n in rows.items() if x != VERSIONS}:
                raise BackupError("not all rows came back")
        return got

    @staticmethod
    def _same_tables(t, line: str, mine: set) -> None:
        t.execute("CREATE TEMPORARY TABLE version_then LIKE schema_version")
        t.execute(line[:-2].replace(name(VERSIONS), name("version_then"), 1))
        then = {(r["version"], r["checksum"]) for r in t.rows("SELECT version, checksum FROM version_then")}
        t.execute("DROP TEMPORARY TABLE version_then")
        if then != mine:
            raise BackupError("the copy is of other tables: take the code of its day, restore, then migrate")


def _literal(t, value) -> str:
    if isinstance(value, (bytes, bytearray)):
        return f"X'{value.hex()}'"
    return t.connection.literal(value)

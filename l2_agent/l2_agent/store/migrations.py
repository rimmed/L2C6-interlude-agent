"""
The numbered SQL files of ``sql/``, each applied once: ``001_agents.sql``, ``002_...``. A file that was applied is never
changed again, a change of the tables is a new file.

MariaDB cannot take a CREATE or ALTER back. So the statements of a file are counted as they are done, and after an error
the next run goes on with the one that failed.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path

from .database import Database, name

log = logging.getLogger(__name__)

FOLDER = Path(__file__).parent / "sql"
LOCK = "aden_agents.migrations"
VERSIONS = """CREATE TABLE IF NOT EXISTS schema_version (
  version    SMALLINT UNSIGNED NOT NULL,
  name       VARCHAR(128) NOT NULL,
  checksum   CHAR(64) NOT NULL,
  statements SMALLINT UNSIGNED NOT NULL COMMENT 'how many of it are done',
  applied_at DATETIME(3) NULL COMMENT 'NULL: it broke off',
  PRIMARY KEY (version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"""
#: never shown to who only reads
SECRET = {"account": {"password_enc", "key_version"}}


class MigrationError(RuntimeError):
    """The files and the database do not fit together."""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    text: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()

    @property
    def statements(self) -> list[str]:
        """A statement ends with a semicolon at the end of a line; lines that begin with ``--`` are remarks."""
        lines = [line for line in self.text.splitlines() if not line.lstrip().startswith("--")]
        out, now = [], []
        for line in lines:
            now.append(line)
            if line.rstrip().endswith(";"):
                out.append("\n".join(now).strip().rstrip(";"))
                now = []
        if "".join(now).strip():
            raise MigrationError(f"{self.name}: the last statement has no end")
        return out


class Migrations:
    """Brings a schema up to the files. The user of ``database`` must be allowed to change tables."""

    def __init__(self, database: Database, folder: Path = FOLDER):
        self.database = database
        self.files = [Migration(int(p.name.split("_")[0]), p.stem, p.read_text(encoding="utf-8"))
                      for p in sorted(folder.glob("[0-9]*.sql"))]
        if [m.version for m in self.files] != list(range(1, len(self.files) + 1)):
            raise MigrationError("the numbers of the SQL files have a gap or come twice")

    def version(self) -> int:
        """Up to which file the schema is, 0: empty."""
        with self.database.transaction() as t:
            if not t.rows("SHOW TABLES LIKE 'schema_version'"):
                return 0
            return t.row("SELECT COALESCE(MAX(version), 0) AS v FROM schema_version WHERE applied_at IS NOT NULL")["v"]

    def apply(self) -> list[str]:
        """Apply what is missing; the names of those files."""
        done = []
        with self.database.transaction() as t:
            if t.row("SELECT GET_LOCK(%s, 10) AS got", [LOCK])["got"] != 1:
                raise MigrationError("somebody else is changing the tables")
            try:
                t.execute(VERSIONS)
                there = {r["version"]: r for r in t.rows("SELECT * FROM schema_version")}
                if there and max(there) > len(self.files):
                    raise MigrationError(f"the schema is at {max(there)}, newer than this code ({len(self.files)})")
                for m in self.files:
                    if self._apply(t, m, there.get(m.version)):
                        done.append(m.name)
            finally:
                t.rows("SELECT RELEASE_LOCK(%s)", [LOCK])
        return done

    @staticmethod
    def _apply(t, m: Migration, before: dict | None) -> bool:
        if before is not None and before["applied_at"] is not None:
            if before["checksum"] != m.checksum:
                raise MigrationError(f"{m.name} was changed after it had been applied: write a new file instead")
            return False
        if before is None:
            t.insert("schema_version", {"version": m.version, "name": m.name, "checksum": m.checksum, "statements": 0})
        first = before["statements"] if before else 0
        for i, statement in enumerate(m.statements):
            if i < first:
                continue
            t.execute(statement)
            t.execute("UPDATE schema_version SET statements = %s WHERE version = %s", [i + 1, m.version])
            t.connection.commit()
        t.execute("UPDATE schema_version SET applied_at = UTC_TIMESTAMP(3), checksum = %s WHERE version = %s",
                  [m.checksum, m.version])
        t.connection.commit()
        log.info("%s applied", m.name)
        return True

    def let_read(self, user: str, host: str) -> int:
        """Give ``user`` the tables to read, without the passwords; how many tables."""
        with self.database.transaction() as t:
            columns: dict[str, list[str]] = {}
            for r in t.rows("SELECT table_name AS t, column_name AS c FROM information_schema.columns "
                            "WHERE table_schema = DATABASE() ORDER BY table_name, ordinal_position"):
                columns.setdefault(r["t"], []).append(r["c"])
            for table, names in columns.items():
                shown = [c for c in names if c not in SECRET.get(table, ())]
                what = "SELECT" if len(shown) == len(names) else f"SELECT ({', '.join(map(name, shown))})"
                t.execute(f"GRANT {what} ON {name(table)} TO %s@%s", [user, host])
        return len(columns)

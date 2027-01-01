"""
Forgetting: the tables of what happened are cut into days (partitions). Once a day new days are made ahead and those
older than :data:`KEEP_DAYS` are dropped, which takes no longer for a million rows than for one.

It changes tables, so it runs as ``aden_admin`` and not as the store service does: ``python -m l2_agent.store keep``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from .database import Database, Transaction, name

log = logging.getLogger(__name__)

KEEP_DAYS = 14
#: days made ahead: so long the keeper may fail before the rows of several days gather in one
AHEAD = 7
FUTURE = "p_future"
TABLES = ("event", "chat_line", "price_seen", "demand_seen")


@dataclass
class Kept:
    """What one round did: table -> days."""

    made: dict[str, list[date]] = field(default_factory=dict)
    dropped: dict[str, list[date]] = field(default_factory=dict)


class Keeper:
    """``keep_days``: whole days beside today."""

    def __init__(self, database: Database, keep_days: int = KEEP_DAYS, ahead: int = AHEAD,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC)):
        if keep_days < 1 or ahead < 1:
            raise ValueError("a day at least")
        self.database = database
        self.keep_days = keep_days
        self.ahead = ahead
        self.clock = clock

    def round(self) -> Kept:
        today, done = self.clock().date(), Kept()
        for table in TABLES:
            with self.database.transaction() as t:
                days = self._days(t, table)
                done.made[table] = self._make(t, table, days, today)
                done.dropped[table] = self._drop(t, table, days, today)
        return done

    @staticmethod
    def _days(t: Transaction, table: str) -> set[date]:
        rows = t.rows("SELECT partition_name AS p FROM information_schema.partitions "
                      "WHERE table_schema = DATABASE() AND table_name = %s AND partition_name IS NOT NULL", [table])
        if FUTURE not in {r["p"] for r in rows}:
            raise RuntimeError(f"{table} is not cut into days")
        return {datetime.strptime(r["p"], "p%Y%m%d").date() for r in rows if r["p"] != FUTURE}

    def _make(self, t: Transaction, table: str, days: set[date], today: date) -> list[date]:
        """Those after the last one there is; the rows that came meanwhile move from ``p_future`` into their day."""
        first = max(days) + timedelta(days=1) if days else today
        last = today + timedelta(days=self.ahead)
        new = [first + timedelta(days=i) for i in range((last - first).days + 1)]
        if new:
            parts = [f"PARTITION p{d:%Y%m%d} VALUES LESS THAN ('{d + timedelta(days=1):%Y-%m-%d}')" for d in new]
            parts.append(f"PARTITION {FUTURE} VALUES LESS THAN (MAXVALUE)")
            t.execute(f"ALTER TABLE {name(table)} REORGANIZE PARTITION {FUTURE} INTO ({', '.join(parts)})")
        return new

    def _drop(self, t: Transaction, table: str, days: set[date], today: date) -> list[date]:
        old = sorted(d for d in days if d < today - timedelta(days=self.keep_days))
        if old:
            t.execute(f"ALTER TABLE {name(table)} DROP PARTITION {', '.join(f'p{d:%Y%m%d}' for d in old)}")
            log.info("%s: %s to %s forgotten", table, old[0], old[-1])
        return old

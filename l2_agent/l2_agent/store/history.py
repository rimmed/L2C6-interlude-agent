"""
What happened, into the tables that only grow: ``event``, ``deal``, ``milestone`` and ``play_session``. The rows come from
:class:`~.eventlog.EventLog` of the agents and are never read back by them.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from .database import Transaction
from .namebook import NameBook
from .tablemap import Clan, Person, Who, dump, when

#: (the account, the player it belongs to, the rows)
Told = tuple[str, str, list]

EVENT = ("at", "agent_id", "character_id", "session_id", "source", "kind", "status", "reason", "seconds", "level", "person_id",
         "clan_id", "data")
DEAL = ("at", "character_id", "side", "item_id", "count", "price", "person_id", "channel", "town")
MILESTONE = ("at", "character_id", "kind", "person_id", "clan_id", "value", "data")
COLUMNS = {"event": EVENT, "deal": DEAL, "milestone": MILESTONE}
#: the longest text of a column
LONGEST = {"source": 16, "kind": 48, "status": 16, "reason": 255, "side": 8, "channel": 16, "town": 96}
STATE = ("level", "exp", "adena")


class History:
    """``host``: the machine the agents of this service play on. One thread uses it, as it does the :class:`NameBook`."""

    def __init__(self, names: NameBook, host: str = ""):
        self.names = names
        self.host = host
        #: character -> its session under way, ``None``: none
        self._open: dict[int, int | None] = {}

    def forget(self) -> None:
        """The transaction was rolled back."""
        self._open.clear()

    def write(self, t: Transaction, told: Iterable[Told]) -> int:
        """All of it in few statements; the number of rows."""
        rows: dict[str, list[dict]] = defaultdict(list)
        done = 0
        for account, agent, lines in told:
            who = self.names.character(t, account, agent)
            for table, columns in lines:
                done += 1
                if table == "session":
                    self._session(t, who.character, columns)
                elif table in COLUMNS:
                    row = self._row(t, table, who, columns)
                    if table != "milestone" or not self._known(t, row, rows["milestone"]):
                        rows[table].append(row)
                else:
                    raise ValueError(f"no such history: {table!r}")
        self.names.numbers(t, [v for of in rows.values() for row in of for v in row.values() if type(v) in (Person, Clan)])
        for table, of in rows.items():
            t.insert_all(table, COLUMNS[table], [[self.names.number(row.get(c)) for c in COLUMNS[table]] for row in of])
        return done

    def _row(self, t: Transaction, table: str, who: Who, columns: dict[str, Any]) -> dict[str, Any]:
        row = {c: str(v)[:LONGEST[c]] if c in LONGEST and v is not None else v for c, v in columns.items()
               if c not in ("person", "clan", "data")}
        row.update(at=when(columns["at"]), character_id=who.character, data=dump(columns.get("data") or None),
                   person_id=Person(columns["person"]) if columns.get("person") else None,
                   clan_id=Clan(columns["clan"]) if columns.get("clan") else None)
        if table == "event":
            row.update(agent_id=who.agent, session_id=self._session_of(t, who.character))
        return row

    def _known(self, t: Transaction, row: dict, waiting: list[dict]) -> bool:
        """A character hears of its clan at each login: only another clan is a milestone."""
        if row["kind"] != "clan_joined":
            return False
        mine = [r for r in waiting if r["character_id"] == row["character_id"] and r["kind"].startswith("clan_")]
        if mine:
            return mine[-1]["kind"] == "clan_joined" and mine[-1]["clan_id"] == row["clan_id"]
        last = t.row("SELECT m.kind, c.name FROM milestone m LEFT JOIN known_clan c USING (clan_id) WHERE m.character_id = %s "
                     "AND m.kind IN ('clan_joined', 'clan_left') ORDER BY m.at DESC, m.milestone_id DESC LIMIT 1",
                     [row["character_id"]])
        return bool(last) and last["kind"] == "clan_joined" and last["name"] == row["clan_id"]

    # -- the sessions ------------------------------------------------------------------------------------------------------

    def _session_of(self, t: Transaction, character: int) -> int | None:
        """One without an ``end_reason`` is under way; its ``ended_at`` is when it was heard of last."""
        if character not in self._open:
            row = t.row("SELECT session_id FROM play_session WHERE character_id = %s AND end_reason IS NULL "
                        "ORDER BY started_at DESC LIMIT 1", [character])
            self._open[character] = row["session_id"] if row else None
        return self._open[character]

    def _session(self, t: Transaction, character: int, columns: dict[str, Any]) -> None:
        at, state, number = when(columns["at"]), columns["state"], self._session_of(t, character)
        if state == "start" and number is not None:  # nobody told how the last one ended
            t.execute("UPDATE play_session SET end_reason = 'lost' WHERE session_id = %s", [number])
            number = None
        if number is None:
            if state == "stop":
                return
            number = self._open[character] = t.insert("play_session", {"character_id": character, "host": self.host,
                                                                        "started_at": at})
        sets, values = ["ended_at = %s"], [at]
        for c in STATE:
            if columns.get(c) is not None:
                sets += [f"{c}_from = COALESCE({c}_from, %s)", f"{c}_to = %s"]
                values += [columns[c]] * 2
        if state == "stop":
            sets.append("end_reason = 'stop'")
            self._open[character] = None
        t.execute(f"UPDATE play_session SET {', '.join(sets)} WHERE session_id = %s", [*values, number])

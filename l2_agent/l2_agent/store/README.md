# store: what the agents remember, and their logs

Two kinds of data, kept in two ways.

**Memory**: pieces of data that are read and written whole (persona, aims, opinions of others, prices, accounts). The
classes of the play get a `Record` (`load`, `save`, `commit`, `remove`, `version`) and know neither a file nor a table.

| Class | What it is |
|---|---|
| `Store` (`base.py`) | the interface: pieces of data by kind and key |
| `FileStore` (`files.py`) | one JSON file each below `<STATE_DIR>`; `FILES` names them all |
| `AgentStore`, `CharacterStore` (`agent_store.py`) | what one player, and one character of it, keeps: a `Record` for each thing |

`save` may come back before the data are safe (a store behind a service will gather them), `commit` may not. Damaged data
raise `ValueError` or `OSError`, a store that cannot be reached `StoreUnavailable`. A test that needs other folders gives
them to the `FileStore`: `FileStore(market=tmp)`.

**Raw logs**: JSON lines that are only appended (`journal/`, `market/*.jsonl`, `signs/*.jsonl`, `mind/*/events.jsonl`,
`mind/*/commands.jsonl`) and the output of the processes (`logs/*.log`).

| Class | What it is |
|---|---|
| `RawJournal` (`rawjournal.py`) | appends lines; `lines(since, until)` and `tail(size)` read over the days |
| `Follower` (`rawjournal.py`) | reads what is new, also when the file was put away in between |
| `LogKeeper` (`logkeeper.py`) | after midnight: live file to `old/<day>/`, compressed there, deleted after 7 days |

The supervisor of a long run starts the keeper at its beginning and after every midnight. By hand, at any time:

    python -m l2_agent.store tidy [--state DIR] [--keep DAYS]

Nothing an agent must know may be kept in a raw log alone: after a week it is gone. What lies in the warehouse was read
from the market log until 2027-01-01 and has a record of its own now (`market/stowed/`).

## The database

The schema `aden_agents` beside the game server's in MariaDB. **No agent uses it yet.** Of what follows an agent may
import only `client.py` (`tests/test_imports.py`).

| Class | What it is |
|---|---|
| `Migrations` (`migrations.py`) | applies the numbered files of `sql/`, each once; an applied file is never changed again |
| `Database`, `Transaction` (`database.py`) | the pool of connections; `StoreUnavailable` when the server is away |
| `PasswordVault` (`vault.py`) | encrypts the accounts' passwords; the key is in a file, not in the database |
| `Keeper` (`keeper.py`) | `event`, `chat_line`, `price_seen`, `demand_seen` are cut into days: makes new ones, drops those older than 14 |


Between the agents and the tables stands one service on each machine with agents:

    agent -> StoreClient -> socket -> StoreServer -> WriteQueue -> Database -> MariaDB

| Class | What it is |
|---|---|
| `StoreClient` (`client.py`) | a `Store`: saves go out by a thread, loads wait until the service answers |
| `StoreServer` (`server.py`) | answers the agents, JSON lines; encrypts the passwords |
| `WriteQueue` (`writequeue.py`) | once a second writes the rows that changed, of all agents in one transaction |
| `PIECES`, `TABLES` (`tablemap.py`) | which piece of the memory goes into which tables, and back |
| `NameBook` (`namebook.py`) | the numbers of agents, characters, players and clans |
| `Spool` (`spool.py`) | pieces on the disk while the database is away; `refused/` has those it would not take |
| `LeaseDesk` (`lease.py`) | nobody plays an agent twice |

Who adds a field to a class that is saved gives it a column: `_rest` in `tablemap.py` logs an error for a field without one,
and `tests/store_samples.py` fails until the sample has it.

While the database or the service is away the agents play on and their changes wait. Only who has to read its memory (at a
login) waits. An opinion of a player or a clan is written as a change, since an agent and its talk both move it.

Measured 2027-01-01 with `l2_agent.testing.store_load` and a local MariaDB, 2000 made-up agents, 96 saves a second: the
service took 22 % of a core and 644 MB, the database 5 % of a core; a save was answered in 0.5 ms (median).

    python -m l2_agent.store migrate --report 'aden_report@192.168.1.%'
    python -m l2_agent.store keep      # once a day
    python -m l2_agent.store serve     # as aden_store
    python -m l2_agent.store key       # once; then copy ~/.config/aden-db/passwords.key elsewhere

The first two read `~/.config/aden-db/admin.cnf`. `tests/test_store_db.py` starts a MariaDB of its own where one is
installed (`mariadbd`) and is skipped elsewhere.

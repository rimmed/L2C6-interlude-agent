# store: what the agents remember, and their logs

Two kinds of data, kept in two ways.

**Memory**: pieces of data that are read and written whole (persona, aims, opinions of others, prices, accounts). The
classes of the play get a `Record` (`load`, `save`, `commit`, `remove`, `version`) and know neither a file nor a table.

| Class | What it is |
|---|---|
| `Store` (`base.py`) | the interface: pieces of data by kind and key |
| `FileStore` (`files.py`) | one JSON file each below `<STATE_DIR>`; `FILES` names them all |
| `open_store` (`opened.py`) | which of the two a process uses: the files, or with `L2_STORE` the service |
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

`Journal`, `MarketLog`, `SignsLog` and `MindPort` write through an `EventLog` (`eventlog.py`): every line to the raw log, and
with a store that has a `history` (the service) the chosen ones to the database too:

| Table | What goes in | Kept |
|---|---|---|
| `event` | deaths, quests, parties, clans, stores, crafts, raids, Seven Signs, and every failed action with its reason; the same failure once in ten minutes, with `times` | 14 days |
| `deal` | each thing bought or sold: `store`, `trade`, `offline`, `npc`. No price: it was part of an exchange | for ever |
| `milestone` | level, class, death and who did it, clan, raid boss | for ever |
| `play_session` | begin, end, level, experience and adena at both; told every five minutes, `lost`: nobody told how it ended | for ever |

Not in it: each hunt, walk and target. `python -m l2_agent.testing.history_count` tells how many rows real logs make: on
2027-01-01, for a day of play, about 290 events, 34 deals (without those with merchants, which the logs did not name yet), 19
milestones and 250 updates of a session.

Nothing an agent must know may be kept in a raw log alone: after a week it is gone. What lies in the warehouse was read
from the market log until 2027-01-01 and has a record of its own now (`market/stowed/`).

## The database

The schema `aden_agents` beside the game server's in MariaDB. An agent and the society use it when `L2_STORE` names the
service of their machine (`unix:///home/agent/.cache/l2store/store.sock`), else the files. Of what follows an agent may
import only `client.py` and `eventlog.py` (`tests/test_imports.py`).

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
| `History` (`history.py`) | writes what the `EventLog` chose; nobody reads it back for the play |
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

### From the files into the database and back

While the agents concerned do not play:

    python -m l2_agent.store look    [--state DIR] [--prefix aden]   can each file be turned into rows? no database needed
    python -m l2_agent.store import  [--state DIR] [--prefix aden]   files -> tables, then compares both
    python -m l2_agent.store compare [--state DIR] [--prefix aden]   right after an import; later the agents have lived on
    python -m l2_agent.store export  --state DIR   [--prefix aden]   tables -> files: the way back

`import` changes no file and leaves out who is in the database already (`--again`: overwrites, what the agent lived there is
lost). Then the service runs and the agents start with `L2_STORE`. Who starts without it plays on with the old files.

What stays in files whatever is set: the raw logs, and what the agent and its mind tell each other (`mind/<account>/status.json`,
`commands.jsonl`). `l2_agent.fleet` and `l2_agent.monitor` read `status/` and see only agents with files.

### Every day, and when the database is lost

    python -m l2_agent.store nightly                keep + backup, for a timer (`systemd/`)
    python -m l2_agent.store backup [--to DIR]      ~/backup/aden-agents/aden-<day>.sql.gz
    python -m l2_agent.store restore FILE           into the empty tables of `migrate`, all of it or nothing

Kept are the copies of the last 7 days and the first of each of the last 4 weeks. Each is read back before it counts. Left
out are the `event` rows. The folder has to be on another disk than the database, and `passwords.key` is not in the copy:
without that file the passwords of the accounts are lost.

`systemd/` has the units of a user: the service (`aden-store.service`) and the timer of the night. Copy them to
`~/.config/systemd/user/`, set the folder of the code in them, then `systemctl --user enable --now aden-store.service
aden-store-nightly.timer`; `loginctl enable-linger` keeps them without a login.

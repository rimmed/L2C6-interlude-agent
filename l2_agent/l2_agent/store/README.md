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

Next: a `Store` behind a service that keeps the memory in MariaDB.

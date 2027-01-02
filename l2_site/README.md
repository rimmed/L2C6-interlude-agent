# l2_site: the site that shows the servers and the characters

Read only, for the home network, without a password. Three pages so far:

- **Сервери**: the ports of the login and the game servers, the databases, the live data, how many agents run, curves of who was online.
- **Онлайн**: everybody online (agents, people, offline stores apart) with filters, order and pages.
- **Персонаж**: gear, bag, quest things, warehouse, quests with the step and what is missing, skills, place, clan and rank, store, friends,
  and for an agent its player: what it does, character, session, history.

The line on top finds characters by name, title, account, agent code, id or the id of a thing they own, and clans.

## Where the data comes from

| Source | What | How fresh |
|---|---|---|
| `MonitorServer` of the game server (`config/Custom/WorldMap.ini`, off by default) | who is online, place, HP, MP, fight, title, clan, party, store; on request one character's stats, effects, party, inventory, store | a second |
| the game's database | all the rest of the game | things and quests at once; place, HP, level every 15 minutes or later |
| `aden_agents` | whose character it is, what the agent does | a minute |

Set `WorldMapShowGMs = True` there, or the GMs are not seen. Without the exporter the site works from the database and says so. Without the agents' database every agent looks like a player.

## Classes

`Config` -> `Site`, which holds for each server a `World` (`ServerFeed`, `GameDb`, `AgentDb`, `Names`, `Cache`). On them stand `CharacterCard`,
`Search`, `StatusBoard` (looks every 15 s), `Sampler` (one point a minute in a SQLite file) and the addresses in `api.py`. The pages are in `web/`.

## Setting it up

    python3 -m venv .venv && .venv/bin/pip install '.[crests]'
    # names and pictures of the game: from the datapack and a client; the pictures belong to the game and never go into git
    python -m l2_site.build_reference --datapack <dist/game/data> --client <client/system> --icons icons.tar.gz --out data
    cd web && npm ci && npm run build          # needs Node; the result (web/dist) can be built elsewhere and copied

1. `deploy/grants.sql`: the database user. It may read the tables of the site and nothing else: no password, no key, no address.
2. `~/.config/l2-site/db.cnf`, chmod 600: `[client]` with `host`, `user`, `password`.
3. `deploy/site.example.toml` -> `site.toml`; `deploy/l2-site.service` -> systemd.

`python -m l2_site --config site.toml` starts it on port 8080.

## Tests

    python -m unittest          # starts a MariaDB of its own; skipped where there is none
    python -m tests.demo        # the pages over made-up characters, needs data/

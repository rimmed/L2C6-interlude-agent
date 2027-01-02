# l2_site: the site that shows the servers and the characters

Read only, for the home network, without a password. The pages:

- **Сервери**: the ports of the login and the game servers, the databases, the live data, how many agents run, curves of who was online.
- **Онлайн**: everybody online (agents, people, offline stores apart) with filters, order and pages.
- **Персонаж**: gear, bag, quest things, warehouse, quests with the step and what is missing, skills, place, clan and rank, store, friends,
  and for an agent its player: what it does, character, session, history.
- **Агент**: the player behind the characters: aims and the goal with how far it is, what it lacks and what it tried, character, all its characters,
  sessions, people and clans it likes or not, talks (private ones too, 14 days), its journal, trade.
- **Карта**: everybody online on the relief, coloured by group, filters by name, group, clan and party; the way of one character in the last hour; where
  agents died in the last day.
- **Клани**: all clans, and for each its units with everybody's rank and place, wars, ally, skills, castle, hall, warehouse.
- **Паті**: who plays with whom, where, HP and MP, who leads, how the loot is shared. Only from the live data: a party is never in the database.
- **Ринок**: what stands on the lists of all open stores; for one kind of thing who sells, buys and owns it and what agents paid for it in two weeks.
- **Світ**: raid bosses, Seven Signs, castles, sieges and clan halls, the Olympiad, cursed swords.
- **Події**: what happens to all agents, by kind: deaths, levels, classes, raids, clans, enchanting, deals, craft, parties, stores.
- **Увага**: who is stuck (half an hour in a place without experience), dies often, fails at the same thing again and again, whose process fell or is silent.

The line on top finds characters by name, title, account, agent code, id or the id of a thing they own; clans, kinds of things, quests (who is on them, at which step)
and places (who is near). Every filter is in the address, so a link keeps it.

## Where the data comes from

| Source | What | How fresh |
|---|---|---|
| `MonitorServer` of the game server (`config/Custom/WorldMap.ini`, off by default) | who is online, place, HP, MP, fight, title, clan, party, store; on request one character's stats, effects, party, inventory, store | a second |
| the game's database | all the rest of the game | things and quests at once; place, HP, level every 15 minutes or later |
| `aden_agents` | whose character it is, what the agent does, plans, remembers and says | a minute |

Set `WorldMapShowGMs = True` there, or the GMs are not seen. Without the exporter the site works from the database and says so. Without the agents' database every agent looks like a player.

## Classes

`Config` -> `Site`, which holds for each server a `World` (`ServerFeed`, `GameDb`, `AgentDb`, `Names`, `Cache`). On them stand `CharacterCard`,
`Search`, `Players` (`PlayerDb`, `Watch`: looks once a minute who does not move), `Clans`, `Parties`, `Market`, `Realm` (they ask through `RealmDb`), `Atlas` (the map; a point of everybody's way every 10 s, in memory), `StatusBoard` (looks every 15 s), `Sampler` (one point a minute in a SQLite file) and the addresses in `api.py`. The pages are in `web/`.

## Setting it up

    python3 -m venv .venv && .venv/bin/pip install '.[crests]'
    # names and pictures of the game: from the datapack and a client; the pictures belong to the game and never go into git
    python -m l2_site.build_reference --datapack <dist/game/data> --client <client/system> --icons icons.tar.gz --out data
    # after an update that reads more of the datapack, without the client: the quests and places are kept from the old file
    python -m l2_site.build_reference --datapack <dist/game/data> --onto data/reference.json.gz --out data
    cd web && npm ci && npm run build          # needs Node; the result (web/dist) can be built elsewhere and copied

The relief of the map: `python -m l2_actor.worldmap_tiles` in `l2_agent/` makes it from the geodata (134 MB); its folder goes to `data/tiles`. Without it the map
shows only the names of places.

1. `deploy/grants.sql`: the database user. Run it again after an update that reads more tables; until then those parts are said to be missing. It may read the tables of the site and nothing else: no password, no key, no address.
2. `~/.config/l2-site/db.cnf`, chmod 600: `[client]` with `host`, `user`, `password`.
3. `deploy/site.example.toml` -> `site.toml`; `deploy/l2-site.service` -> systemd.

`python -m l2_site --config site.toml` starts it on port 8080.

## Tests

    python -m unittest          # starts a MariaDB of its own; skipped where there is none
    python -m tests.demo        # the pages over made-up characters, needs data/

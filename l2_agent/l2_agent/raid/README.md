# Raid bosses

A party goes to one raid boss, fights it and takes the drop. Off unless a command names the boss (its npc id), for every
member of the party:

```
$M do '{"kind":"lead","args":{"raid":25001}}' --why "..."                             # the leader, best the tank
$M do '{"kind":"party_play","args":{"leader":"Name","raid":25001}}' --why "..."       # each of the others
```

| File | What it does |
|---|---|
| `book.py` | bosses, guards, their numbers, places, drops. The knowledge service holds them (`kbservice/bosses.json`, written by `python -m geo.raids` from the server's SQL and datapack); an agent keeps only those it asked for |
| `forecast.py` | can this party take it: time, damage to the tank against heals, MP and potions |
| `prize.py` | what the drop is worth to one character (its gear, its prices, the party's level) |
| `memory.py` | what a player knows of the bosses (seen alive, killed, gone, by itself or as told) and its trips; a lost fight makes it careful, a won one bolder |
| `judge.py` | whether a party can take a boss in the eyes of one player (forecast, its experience, how much it dares), and the role it lacks |
| `wish.py`, `choice.py` | how much a player feels like a raid (persona, aims, mood, never the class) and which bosses tempt it: drop, road, risk, whether it is likely to be there |
| `road.py`, `scout.py` | the meeting place before a boss, the quietest lookout; who goes ahead to see whether it stands there (directive `scout`) |
| `desk.py` | all of that in the agent's status (`raids`), and what it notices as it plays. On with `--raids` / `L2_RAIDS=1` |
| `permit.py` | leave to fight one boss; without it raid monsters are no targets anywhere |
| `roles.py` | main tank on the boss, the others on the guards one by one, who heals whom |
| `play.py` | the steps: go, ready, fight, retreat, regroup, loot |

The members agree by what they see and by lines in the party chat («відходимо», the leader's «відбій»), nothing else. The
journal gets `raid` (each step, at the end time, deaths, tries) and `raid_forecast`. `python -m l2_agent.testing.raid_table`
prints the bosses of some levels with the forecast. The forecast is formulas set
right by one measured trip (2026-12-31); for other bosses and levels it is an estimate.

What the lost trial of 2026-12-31 (Zombie Lord Crowl, all nine dead) taught:

- Other monsters around the boss that attack on sight count in the forecast (each is back after 30 s), and the party kills
  those that join in before the guards.
- A raid boss is faster than we are and follows without end (`AggroDistanceCheck` is off for raids). On a retreat the tank
  keeps it for up to 30 s, the others run and read a Scroll of Escape where nothing hits them. Without scrolls they run.
- The party goes back while the tank is whole when the healers' MP will end long before the boss does, and tries again only
  when the boss had less than half of its HP left.
- Archers switch off the stances that eat MP, and keep their MP for the shots.

## Parties for a boss

With `--raids` the agents gather by themselves, in the chat alone (`society/raid_outing.py`, its lines in `society/raid_talk.py`):
a wish, a boss drawn from those that tempt, "збираю паті на рб Kutus 21-31, треба танк і хіл", a friend or a member who goes to see
whether it stands there and waits by it, "всі готові?", the trip, goodbye. They set out when the one who gathers thinks that
the party as it is can take the boss. What falls goes by what was said before: who asked for a
piece ("якщо впаде Scale Mail, я б забрав") gets it from who holds it, as a gift or for a part of its price, by the holder's
character, in the trade window (`society/raid_share.py`). An empty or taken place: another boss, or "відбій". `tests/raid_world.py` plays whole
evenings of it without a server. New tables: `store/sql/003_raids.sql`. The knowledge service has a new question (`way_to`):
restart it with the agents.

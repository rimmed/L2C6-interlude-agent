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


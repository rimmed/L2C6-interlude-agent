# The Seven Signs

The Seven Signs as a player plays them: a side, the Seal Stones, the necropolises and catacombs, Ancient Adena and the
Mammon NPCs (the plan "Сім печатей для агентів"). The Festival of Darkness is a later stage.

| file | class | what |
|---|---|---|
| `catalog.py` | `SignsCatalog` | constants (cabals, seals, periods, items, NPC ids), the 14 dungeons read from the datapack: area, levels, gatekeepers, the pool / shaft / tunnel of the dive |
| `cycle.py` | `SignsCycle` | the period, the winner, the seal owners and the character's own side, from system messages and priest pages; `opens(kind)` says whether a gatekeeper lets it in. `checkpoints/agent/signs/<account>.json` |
| `priest.py` | `SignsPriest` | the talks: join, contribute (all or by the form), exchange stones, reward, AA for adena at the Black Marketeer, the priest's teleport |
| `dungeon.py` | `Dungeons` | choose a dungeon, dive to the entrance gatekeeper, get in, get out (Scroll of Escape, else the exit gatekeeper and the dive back) |
| `mammon.py` | `MammonSeeker`, `MammonShop` | where the Merchant / Blacksmith of Mammon may stand, looking for them, buying an armor enchant |
| `desk.py` | `SignsDesk` | all of it for one character: the side from the persona, the options and steps of the utility AI, quest 385 |
| `journal.py` | `SignsLog` | `checkpoints/agent/signs/<agent>.jsonl`: joins, contributions, dives, refusals, Mammon found, purchases |

## The way down

The geodata has no way from the surface to the gatekeeper's hall: it is under water. The pool `<Name> Smooth Entrance`
lies over a shaft about 2300 deep, a tunnel at its bottom comes out in the hall. A swimming character is moved without
geodata checks, at most 700 units sideways a click (any depth), never straight down. The dive (`Dungeons._legs`) is:
into the pool, one slanting click down the shaft to the tunnel's mouth, legs of 560 along the tunnel, a step up onto the
hall's floor. About 3600 units, some 72 s at the swim speed of 50: longer than the breath of most (48-90 s), so the last
seconds cost about 1% HP each. Checked offline for all 14 dungeons: every point of the way is in a water zone, the
floor at the end reaches the gatekeeper over the geodata.

## The steps

The utility AI (`character.py`) gets `("signs", what)` from level 20 on (`CharacterConfig.signs`):

| step | when |
|---|---|
| `look` | the period not known or older than 6 h |
| `join` | recruiting or competition, not joined, first class; Dawn wanted but no 50 000 adena (+10 000) and no certificate: Dusk |
| `contribute` | competition, joined, stones in the bag |
| `hunt` | competition or validation, joined, a dungeon of the level open; quest 385 taken at the exit gatekeeper |
| `exchange`, `reward` | validation, the own side won |
| `mammon` | validation, the own side won and holds Avarice (or it is not known), AA and Blank Scrolls for an enchant of the grade |
| `aa` | more Ancient Adena than kept for the Merchant (6000 when it buys there) |

Before any other step the character gets out of a dungeon (`SignsDesk.surface`). The side: Dawn with the probability
0.5 + 0.3 (status - .5) + 0.2 (conscientiousness - .5) - 0.3 (pvp - .5) - 0.2 (risk - .5), drawn once per account;
the seal by economy (Avarice), progress + exploration (Gnosis), pvp + status (Strife). Over 2000 personas about half
each (`tests/test_signs.py`).

The mind: `{"kind":"signs","args":{"step":"join","cabal":"dawn","seal":1}}`, `step` one of the above.

## Tests

* `python -m unittest tests.test_signs`: forms, priest pages, gates, sides.
* `python -m l2_agent.testing.signs_test prepare | competition | validation | reset`: three characters on the live
  server; the periods by the GM commands `//ssq_info`, `//ssq_period`, `//ssq_winner`, `//ssq_seal`
  (`AdminSevenSigns.java`, needs the server rebuilt). Results in `checkpoints/agent/signs/test.csv`.

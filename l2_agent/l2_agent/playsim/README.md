# A small world without a server

Runs a few hundred simulated players through some weeks in seconds, to see what traits, aims and their weights do to
behaviour before real agents spend hours on it.

    python -m l2_agent.playsim                                          # 300 players, 14 days, without aims and with them
    python -m l2_agent.playsim --persona economy=0.9 extraversion=0.2   # all with this character
    python -m l2_agent.playsim --kind dwarf --no-npc-shots              # dwarves, merchants without graded shots
    python -m l2_agent.playsim --session 10 --players 250               # all in the game at once, as in a long run
    python -m l2_agent.playsim --pets --players 2000                    # who gets which pet, and when

**Real:** `Persona`, `Mood`, the scores of the steps (`l2_agent.likes`, the same functions as in the character),
`PartyWish`, `ClanLeaning`, `PlayerPlan`. **Measured** (`rates.json`, runs of 2026-12-26/27): what an hour of hunting
brings, alone and in a party, deaths, how long things take, how often stores sell. **Guessed** (`rates.Guesses`): resale,
crafting for customers, talks, friends, raising a dwarf. **Missing:** fights, ways, packets, real prices, and that one
player's day changes another's beyond parties, clans and the demand for shots.

| Part | What it is |
|---|---|
| `player.SimPlayer` | the persona, mood and plan of the agent with a simple body |
| `world.SimWorld` | parties, clans, talk, the demand for shots |
| `activity.Activity` | what can be done, how much it is liked, what comes of it |
| `simulation.Simulation` | evenings, sessions, one step after another |
| `report.SimReport` | time by aim, contentment, goals, and whether the aim can be told from the behaviour alone |

Contentment is reckoned with the same weights the aims steer by, so it shows that the aims work as meant, not that a
person would be happier. Compared with run200c (`--session 10`, without aims) the players are less in parties than the
agents were: 35-40 % of the time, not 55-63 %.

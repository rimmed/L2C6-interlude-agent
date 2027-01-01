# The characters of one player

A player raises a second character because it lacks something, not because a flag says so. The chain:

```
need  ->  remedy  ->  choice  ->  roster  ->  who is played this session
```

| module | what |
|---|---|
| `need.py`, `sense.py` | what a player can lack (gear, shots, materials, healing, buffs, mana, recipes, a role in its party, novelty) and how it notices it in the game, as hours lost of ten |
| `book.py` | what each need cost of late, what was done about it and how often that helped (`needs/<agent>.json`); old experience fades |
| `remedy.py` | what can be done: buy, order, swap, gather, find a party, ask for buffs ... or one more character (`crafter`, `gatherer`, `healer`, `tank`, `fresh`), and `RemedyChoice`, which weighs them |
| `roster.py` | the characters the player has (`roster/<agent>.json`): what for, to which level, raised, given up; the accounts are `<first>_2`, `<first>_3` ... |
| `session_choice.py` | whom it plays now, who stands in a second window beside |
| `helper.py` | the raised healer in the second window: heals in the fight, buffs, gives mana |
| `supply.py` | carries goods and adena between the player's characters |

## When does it raise another character?

All of these must hold (`RemedyChoice.character`, `makes`):

1. The need was felt in `LASTING` (3) sessions running. One bad evening is no reason.
2. What it could do about the need with the character it has was tried (`TRIED`). As long as the market is alive that helps,
   and the need goes away.
3. `horizon / 10 * loss * help * steadiness - best other remedy - cost of raising >= 1 h`.
   The horizon is 20 to 180 hours by conscientiousness and economy, the cost grows with every character it has.
4. It gets round to it (`ACTS`, one session in four; not when it only comes back after a crash), and is raising no other one.
5. Neither the main character nor one it has already is of that trade. A crafter is raised to the level that makes the grade
   the main one wears (`SMITH_LEVEL`: D from 20, C from 36), which costs more the higher it is.

Company costs who has little teamplay and social; so a loner rather raises its own healer than it looks for a party.
The player's aims (`--aims`) make the kind they want weigh half as much again. No quotas, no ties to race or class.

It is there for every agent with one login; not for one that is to reach a goal level or its second class, nor for one that
is given its windows (`--buffer`).

## Try the numbers

`python -m l2_agent.playsim --needs 40` puts 300 players through 40 sessions in a live market, an empty one, one without
parties and one that the crafters bring to life. The decisions are the agent's own classes. What the players
lose is as measured in the night to 2027-01-01 (400 agents, levels 30-37; `MEASURED` in `playsim/needs.py`); how often a
remedy helps is a guess, so it shows who is moved by what, not how many there will be. Costs are estimates.

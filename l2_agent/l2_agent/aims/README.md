# What the player wants of the game

An agent plays as a person does: it wants something of the game (a good evening, company, trade, to be somebody), sets
itself a goal for the next days and goes one of the ways that lead there. When a way brings nothing it tries another;
when goals are missed again and again it wants something else. A dwarf that crafts is one of the ways, not an aim.

**Off by default.** `--aims` (agent, long run) or `L2_AIMS=1` turns it on. It has not run against the live server yet
(2026-12-27): it was tuned with the small world in `l2_agent/playsim`.

    persona + skills -> aims (weeks) -> goal (days) -> ways -> a lift for the steps that belong to them
                          ^                                        |
                          +---- contentment <---- events of the game

| Part | What it is |
|---|---|
| `aim.Aim`, `AIMS`, `Aims` | ten things to want, drawn from the persona's traits and motives (no new ones); a player has one to three. `contest` (PvP) is closed until there is PvP |
| `skills` | what the player is good at (trade, craft, talk, team, fight); it grows with practice |
| `goal.Goal`, `GOALS` | an aim as a number to reach within some hours of play |
| `way.Way`, `WAYS` | how to get there: which aims it serves, who can go it, which steps it lifts |
| `contentment.Contentment` | how content the player is with each aim, and what an hour on each way brought |
| `plan.PlayerPlan` | the facade: `lift(step)`, `begin`, `note`, `played`, `brief`; the file `<state>/aims/<agent>.json`, one for all characters of the player |
| `watch.PlanWatch` | tells the plan what happens in the real game: a ticker of the session and the market's log |

## Where it acts

- `Character._weighed`: a step's score plus `plan.lift(step)`, at most 0.25 either way; what must be done stays first.
- `PartyWish` and `ClanLeaning`: the lifts of `party`, `clan` and `lead`, through the status field `aims`.
- the offline store at the end of a session, and one line for the language model ("What you want of the game now").

## Not yet

Ways whose steps the character cannot take: `help`, `talk` in a town, `resell` and `gather` as such, `craft_service`, a
dwarf beside another character (`twink`), playing with friends first (`friends`). They only move the steps that exist.

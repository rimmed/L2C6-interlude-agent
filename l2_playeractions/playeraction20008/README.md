# playeraction20008: a Bishop and a Paladin at Tanor Canyon, 2026-12-28

A live player as the healer with one agent, a Paladin that leads. No LLM: the agent plays and talks by rules, the combat model
picks the actions of a fight. Party logs are numbered from `20001` (solo logs `1xxxx`). Times are UTC.

* **Session of the live player** (`accounting0.log` of the game server): Aldwena logged in 12:39:50, logged out 13:34:37
  (54.8 min), no relogs. The agent Gardric stood in Giran since 11:29:47 and logged out 13:35:05
* **The party: 12:40:06 to the end; the hunt 12:45:24-13:32:07 (46.7 min)**
* **Place:** Tanor Canyon, Dion. Nightmare Lord, Keeper and Guide (47, 45, 43), Tanor Silenos (40-50). The ground falls from
  z -2700 to -3450
* **Characters:**
  * Aldwena - Bishop (class 16), level 48, 49 during the game, **the live player**
  * Gardric - Paladin (class 5), level 49, agent (leads the party)
* **Counts of the party (server log):** 148 kills, all by Gardric, 190 an hour. By ten minutes: 36, 37, 27, 32, 16 (the last
  6.7 min). Shaman 42, Keeper 32, Lord 16, Guide 16, Chieftain 14, Tanor Silenos / Scout / Grunt / Warrior 7 each
* **Deaths:** Gardric 13:32:07, Aldwena 13:32:46, both back in a town on their own

## Files

* `../playeraction20008.log` - the server's PlayerActionLogger lines of both characters from the login to the logout of Aldwena
  (2-3 s more at each end), unchanged. In front of them the 53 login lines of Gardric (gear, skills) of 11:29:47
* `agents/` - the agent's side: `Gardric.events.jsonl`, `Gardric.commands.jsonl`, `Gardric.tuning.json`

## How the two played

* **The tank:** 177 931 damage (all but 43 of the party's), by the sword; Aggression 92, Shield Stun 29. Damage taken 75 259. HP 81 %
  on average, under half 4 % of the time
* **The healer:** Greater Heal 67, Heal 37, Group Heal 12, Restore Life 6, Curse: Weakness 61, Dryad Root 22, buffs. The heals (its own included) were cast with
  the tank at 68 % HP on average. 20 Mana Potions. Its MP by ten minutes: 63, 69, 30, 21, 13 %
* **Without a blow for 3 s or more:** 21 min of the 46.7, in 44 stretches

## Why the leader stood

The pauses over 10 s, by what kept it from the monsters in sight (worked out afterwards from the log, the agent did not write it down):

| Until 13:19, field 2500 round 59200 162600 | Pauses | Seconds |
| --- | --- | --- |
| the monsters stood past the edge of the given field | 19 | 647 |
| more aggressive monsters around them than a party of two takes | 3 | 99 |

The field was set too narrow by whoever prepared the game. At 13:20:45 it became 3500 round 61500 162300. After that: 235 s at 13:24:07 on a
hillside (monsters 400-650 lower counted as another floor), 34 s at 13:29:15 (the same and too many aggressive ones), 31 s at 13:23:09 with little HP.
At 13:19:43 81 s with no monster within 2500.

The kills a minute were 3.3 before the change and 2.8 after, with the 235 s in the second part: too short to compare.

## The death at 13:32:07

At 13:31:24 the tank, at 74 % HP, pulled a Shaman that stood by its Chieftain and two more; the healer had 4 % MP. A Nightmare Lord, two Keepers and a
Guide stood at the same spot. The damage taken in ten seconds went from 600 to 950, 530 and 1470 at the end. The healer ran, and once no living
member was within 3000 the agent asked for the town at once: 26 s after its death.

## Interventions

| Time | What |
| --- | --- |
| 12:39:59 | command `invite` by a helper outside the agent |
| 12:44:18 | after "веди": commands `hold` and `go_to`, by the gatekeepers of Giran and Dion |
| 12:45:24 | command `lead`, 59200 162600, radius 2500 |
| 13:20:45 | command `lead`, 61500 162300, radius 3500 |
| 13:32:34 | command `hold` in Dion, after the death |
| 13:35:05 | command `log_out` |

## For training: do not learn these

* **To 12:45:24:** the meeting, buffs and the ride
* **The pauses of the leader** in the table above, and 13:24:07-13:28:02
* **From 13:31:24:** the pull into two groups with an empty healer, and what came after

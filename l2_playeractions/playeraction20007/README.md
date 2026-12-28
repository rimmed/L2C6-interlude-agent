# playeraction20007: a healer and a summoner at the Ivory Tower, 2026-12-27

A live player as the healer (recharges, heals, buffs) with one agent, a Phantom Summoner with its servitor: the first party
log of a summoner agent. The field is the one of `20006`. No LLM: the agent plays and talks by rules, the combat model
picks the actions of a fight. Party logs are numbered from `20001` (solo logs `1xxxx`). Times are UTC.

* **Session of the live player** (`accounting0.log` of the game server): Nerissha logged in 18:40:02, logged out 19:43:46
  (63.7 min), no relogs. The agent Umbrael logged in one second later and logged out 19:43:58 (gone 19:44:14)
* **The party: 18:45:13-19:43:46 (58.5 min)**, hunting from 18:45:53
* **Place:** the field south of the Ivory Tower, from the bridge at 85310 23000 -3512; Formor (45), Formor Elder (46),
  Tarlk Bugbear (47). The given field was a circle of 2500 round 87500 26500; most of the game is east of it, near
  92500 21500. A crater lies in the middle, its floor 1600 lower
* **Characters:**
  * Nerissha - Shillien Elder (class 43), level 48, **the live player**
  * Umbrael - Phantom Summoner (class 41), 48, 49 from 18:49:53, agent (leads the party, there is no tank)
  * Soulless (npc 14577, level 50) - the servitor of Umbrael
* **Counts of the party (server log):** kills 239, all by Umbrael and its servitor, 245 an hour (Formor 97, Formor Elder 91,
  Tarlk Bugbear 48, Enchanted Monstereye 3). No deaths. By ten minutes: 54, 43, 25, 39, 43, 35 (the last 8.5 min)

## Files

* `../playeraction20007.log` - the server's PlayerActionLogger lines of both characters from the login to the logout of
  Nerissha (2 s more at each end), unchanged. The login lines (gear, skills) of both are in it
* `agents/` - the agent's side of this session: `Umbrael.events.jsonl`, `Umbrael.commands.jsonl`, `Umbrael.tuning.json` (as
  from 19:00:26 on; before that `healer_mp` had its default)

## How the two played

* **The summoner:** Twister 314, Shadow Spark 138, Aura Burn 32, Curse Chaos 11, Wind Shackle 7, Slow 5. MP 90 % on average,
  never below 55 %. HP never below 65 %, damage taken 13 535. Median time between two kills 11.8 s
* **The servitor:** 48 045 of 616 726 damage (8 %). It was out at 226 of the 239 kills, ordered to attack at 60 of them, and
  hit at 52. 140 Servitor Cures and 35 Servitor Magic Shields were cast on it
* **The healer:** Recharge 112 (at 89 % MP of the summoner on average, 65 of them at 90 % or more), Heal 27 (at 85 % HP),
  Dryad Root 21, buffs. Its own MP by ten minutes: 64, 33, 36, 27, 14, 17 %; 20 Mana Potions and 3 Magic Haste Potions drunk.
  Damage taken 487
* **The summoner without a fight for 15 s or more:** 15.3 min in 27 stretches after 18:45:53. The two long ones are explained
  below, the rest are walks to the next monster and waits for the respawn

## Interventions

| Time | What |
| --- | --- |
| 18:45:07 | a helper outside the agent gives the command `invite`; the party stands at 18:45:13 |
| 18:45:53 | after "веди": command `lead`, 87500 26500, radius 2500 |
| 19:00:26 | tuning `healer_mp` 0 and a new `lead`: "не чекай." at 18:59:16 was read as "чекай" |
| 19:09:24 | command `go_to` 88760 23928: out of the crater |
| 19:12:26 | command `lead`, 88000 26600, radius 2000 |
| 19:43:58 | command `log_out` |

Fixed after the game, not in this log: `f6add23b` ("не чекай"), `6cfadc9c` (no step to where there is no way back, a given
field stays where it is), `f244a39d` (no cures without a cause), `ca2748b5` (the servitor is ordered during a cast too).

Open:

* **19:17:06-19:17:37:** the summoner beats a Formor with its weapon, 25 blows, no spell: "no clear line" at a monster it
  stands at. The geodata has a clear line there
* **19:24:12:** the servitor is gone 39 min 0 s after it came, at full HP; the skill data says 60 min. The next one comes at
  19:26:54: the agent calls it in a calm moment only, and one pull followed the other

## For training: do not learn these

* **To 18:45:53:** gets ready, buffs
* **18:58:38-19:01:20:** waits for the MP of the healer, walks back to the field
* **19:07:38-19:12:57:** the crater
* **19:17:06-19:17:37:** the blows with the weapon
* **The servitor all along:** it stands idle in most fights, and its cures cure nothing

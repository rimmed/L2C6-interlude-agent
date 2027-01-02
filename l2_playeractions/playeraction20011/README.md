# playeraction20011: an Elven Elder and an Elemental Summoner in the Enchanted Valley, 2027-01-01

A live player as the Elven Elder with one agent, an Elemental Summoner with its servitor (Merrow the Unicorn). No LLM: the agent plays and
talks by rules, the combat model picks the actions of a fight. Party logs are numbered from `20001` (solo logs `1xxxx`). Times are UTC.

* **Session of the live player** (`accounting0.log` of the game server): Lysandriel logged in 18:25:55, logged out 19:06:18 (40.4 min),
  no relogs. The agent logged in 18:25:59 and was logged out by command at 19:07:16
* **The party: 18:33:06 to the end; the hunt 18:34:30-19:06:18 (31.8 min)**
* **Place:** Enchanted Valley, northern part, the bottom of the valley (z about -4550): around 108860,38980, from 18:39:06 around
  113640,40968 and from 18:57:58 around 106280,42024, the last two chosen by the player. The monsters have twice the usual HP (3740-6275)
* **Characters:**
  * Lysandriel - Elven Elder (class 30), level 48 (49 at the end), **the live player**
  * Irielle - Elemental Summoner (class 28), level 48, agent (leads)
* **Counts (server log):** 61 kills, 115 an hour: Liele 31, Satyr 13, Fline 11, Valley Treant 4, Treasure Chest 2. No deaths

## Files

* `../playeraction20011.log` - the server's PlayerActionLogger lines of the two from the login to the logout of Lysandriel, unchanged. The
  agent's login lines (gear, skills) are in it
* `agents/` - the agent's side: `Irielle.*` with `events.jsonl`, `commands.jsonl`, `tuning.json`

## How the two played

* **The Elven Elder:** Recharge 79 (77 of them below 90 % of the summoner's MP, 48 % on average), Dryad Root 86, heals 10, Sleep 3, single
  buffs; 20 Mana Potions. Its own MP went down to nothing in the second ten minutes (18 % on average)
* **The summoner played as a nuker, not as a summoner** (the player's word, and the log agrees): 286 177 damage, 64 % by its own spells and
  36 % by the servitor, which did most of the damage in only 11 of the 61 fights. 5.8 spells a kill. The servitor was ordered at 59 of the 61 monsters, in half of the fights
  before the first spell. Its own skill (Hydro Screw) was ordered three times. MP below 5 % in 15 % of the lines
* **Why:** asked over the fight decisions of this log, the model before the RL stage (`bc_v11`) rates the order to the servitor above a spell in
  97 % of them, the model that plays (`rl_bc_v11q`) in 26 %. On the live player's own logs: 76 against 44 % (10011, Elemental Summoner), 65 against
  19 % (10015, Phantom Summoner), 49 against 40 % (10017, Warlock). The live player's servitor did 99 % of the damage in 10015

## For training: do not learn these

* **To 18:34:30:** the way to the meeting place, the meeting, the walk down
* **18:34:30-18:35:08:** the agent stands at a slope: the centre of the field given to it could not be reached
* **About 18:37:07-18:39:06 and 18:56:39-18:57:58:** the walks to the next place behind the player
* **The summoner's side as a whole** is an agent's play, not an example of a summoner

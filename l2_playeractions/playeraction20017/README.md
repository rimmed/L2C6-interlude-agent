# playeraction20017: party in the Catacomb of the Branded, 2026-12-23

A live player as the prophet (healer and buffer) with two agents: a tank and a blade dancer.

* **Session of the live player** (`accounting0.log` of the game server, UTC): Solmira logged in 19:40:42, logged out
  20:54:18 (73.6 min), no relogs. Test logins of the same character earlier that day are not in the log
* **Agents:** Gardric logged in 19:40:50, relogged 20:28:29-20:28:32 (soulshots refilled in the database); Vexara logged
  in 19:40:58, no relogs. Both logged out 20:54:59, after the end of the log. The party was formed at 19:43:34
* **Place:** Catacomb of the Branded, rooms of level 45-47 monsters (Lith / Gigant Commander, Grave Overlord / Priest)
  after a wing with Barrow Overlord / Priest, Lith Shaman and Gigant Confessor
* **Characters** (made for this game):
  * Solmira - Prophet (class 17), level 46 -> 47, **the live player** (heals, buffs)
  * Gardric - Paladin (class 5), 46 -> 47, agent (`lead`: tank, pulls)
  * Vexara - Blade Dancer (class 34), 46 -> 47, agent (`party_play` role `dps`: assists the tank, keeps the dances)
* **Counts (server log):** kills Gardric 71, Vexara 101; no deaths; no resurrection scroll used

## Files

* `../playeraction20017.log` - the server's PlayerActionLogger lines between the login and the logout of Solmira,
  19:40:42.281-20:54:14.694, unchanged; 24 059 lines (Gardric 11 613, Vexara 10 748, Solmira 1 698). The login lines
  (STATS / EQUIP / SKILLS) of all three are inside. No other character has lines in that time, nothing was left out;
  the session lies in one file of the server log (`playeraction0.log`, not rotated)
* `l2jc6_playeractions.parquet`, `l2jc6_characters.parquet`, `l2jc6_character_skills.parquet` - that log through
  `l2_agent/l2_NN/tools/playeraction_log2parquet.py` (23 131 frames x 91 columns: Gardric 11 261, Vexara 10 417,
  Solmira 1 453); not in git
* `agents/` - the agents' side: `<Name>.events.jsonl`, `<Name>.commands.jsonl`, `dialogs.jsonl` (the chat of the society),
  `Gardric.tuning.json` (the party-play numbers at the end)

## For training: when the agents did not play as usual

The behaviour of the agents changed during the game, by hot reloads (branch `claude/party-dancer`, `6980ff3b` at the
start, `34d33910` at the end). Times are UTC, when the agent took the change:

| Time | Change |
| --- | --- |
| 19:57:19 | Vexara: stuck 3 s without a hit -> walks to the tank |
| 20:06:12, 20:08:25 | that walk fired wrongly at least once (20:06:12): it counted the time before the target was chosen |
| 20:09:19 | that count fixed; a target in reach without a hit for 1.7 s is struck again; the tank says that it waits for MP |
| 20:11:44, 20:12:09 | the tank waits for the healer's MP only below 10 % (it was 25 %), then not at all |
| 20:21:19 | the place of a monster follows the blows |
| 20:25:19 | the tank no longer announces its pulls in the chat |
| 20:25:24-20:28:50 | no new pulls (`pull_hp` 1.5), for the shots |
| 20:43:38-20:44:59 | the same again |
| 20:44:32 | whoever fights hand to hand and stands 1.8 s before a target out of reach walks up to it |

* **Vexara had no soulshots** from some time between 20:16:13 (498 left) and 20:21:14 (0 left) until 20:27:13
* Shots handed over by trade: 20:26:56 (2 300) and 20:44:30 (3 200), Gardric to Vexara
* Until 20:12:09 the party stood idle between fights while the healer's MP was low, up to 79 s at a time
* Until 20:44:32 an attacker could stand at a corner or a pillar before a target out of reach: Gardric 20:40:25-20:40:35
  and 20:42:49-20:43:04, Vexara 19:43:50, 19:47:46, 19:49:01, 19:50:55, 19:51:21 (25 s), 20:32:19
* 20:18:56-20:19:26 Vexara ran back and forth between a monster and its old place around a corner

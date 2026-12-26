# playeraction20006: a healer and a mage at the Ivory Tower, 2026-12-26

A live player as the healer (roots, recharges, heals, buffs) with one agent, a mage that does the killing: the first party
log of a mage agent, and the first in an open field. No LLM: the agent plays and talks by rules. Party logs are numbered
from `20001` (solo logs `1xxxx`). Times are UTC.

* **Session of the live player** (`accounting0.log` of the game server): Lysandriel logged in 12:49:53, logged out 14:28:38
  (98.8 min), no relogs. The agent Caelyndra was in the game before (12:07:52) and logged out 14:04:54
* **The party: 12:51:26-13:58:45 (67.3 min).** What comes after is not the party: Lysandriel goes round the towns (teleports
  at 13:59, 14:02, 14:03, 14:05 and 14:12) and looks at the trade
* **Place:** the field south of the Ivory Tower, from the bridge at 85310 23000 -3512; Formor (45), Formor Elder (46),
  Tarlk Bugbear (47). The raid boss Iron Giant Totem (45) with its guards stands at 93120 19440
* **Characters:**
  * Lysandriel - Elven Elder (class 30), level 48, **the live player**
  * Caelyndra - Spellsinger (class 27), 48, 49 at the end, agent (all of the damage; leads the party, there is no tank)
* **Counts of the party (server log):** kills 308, all by Caelyndra, 275 an hour (Formor 111, Tarlk Bugbear 106, Formor Elder
  91). Deaths 3, all of Caelyndra, all by the guards of the raid boss (13:52:56, 13:53:18, 13:54:16)

## Files

* `../playeraction20006.log` - the server's PlayerActionLogger lines of both characters from the login to the logout of
  Lysandriel, unchanged. The agent was in the game before: the lines of its own login (gear) are not in it
* `agents/` - the agent's side of its whole session: `Caelyndra.events.jsonl`, `Caelyndra.commands.jsonl`,
  `Caelyndra.tuning.json`, `dialogs.jsonl` (the chat of the society)

## How the two played

* **The healer:** Dryad Root 145, Recharge 90 (at 86 % MP of the mage on average), Heal 11, Resurrection 3, buffs. 103 of the
  308 kills had been rooted before. Its own MP by ten minutes: 81, 81, 48, 52, 69, 59, 31 %
* **The mage:** Hydro Blast 330, Frost Bolt 246, Aqua Swirl 29, Self Heal 4. 396 of the 576 main spells from 400 or farther,
  109 from nearer than 200. MP never below 64 %. Median time between two kills 7.9 s, median distance to the healer 254
* **Damage taken by the mage:** 17 769, of it 10 538 in 16 blows by the raid boss's side; the monsters of the field 7 231,
  nearly all from nearer than 200. Against them its HP never fell below 58 %. The healer took 2 680, never below 83 %
* **The mage idle for more than 15 s at a time:** 23.4 min in 21 stretches; the longest are explained below

## Interventions

| Time | What |
| --- | --- |
| 12:50:38-12:51:26 | a helper outside the agent invites through the mind's commands; the party stands at 12:51:26 |
| 12:52:06 | GM: Inferno Staff - Acumen to Lysandriel (in hand 12:52:27) |
| 12:54:00 | GM: 10 Greater Haste Potions and 10 Greater Magic Haste Potions to each; Caelyndra drinks one of each by command |
| 12:56:35 | after "веди": command `lead` with radius 3000 |
| 13:18:39 | command `lead`: ends the sitting down and standing up |
| 13:25:58-13:52, 13:57-13:58:43 | a helper outside the agent watches for that loop and gives `lead` (13:28:52) |
| 13:36:48 | command `lead`: "веди" at 13:31:27 and 13:33:46 had done nothing |
| 13:53:58 | the helper takes an old "веди" for a new one and gives `lead`: **the third death is its fault** |
| 13:54:19 | the helper is stopped; command `lead` away from the raid boss, radius 2500 |
| 13:58:44 | command `hold` on the bridge |

Fixed after the game, not in this log: `4837a4c4` (an asked rest lasts, a question about a buff is no request to rest),
`8e9e4b8d` ("веди" in a field makes a damage dealer lead when there is no tank), `2d0809d6` (nobody begins a fight with a
raid boss or its guards),
`64780dc9` (potions by strength and before a fight).

## For training: do not learn these

* **12:51:26-12:56:58:** stands, the player buffs and gets ready
* **13:17:34-13:18:39, 13:24:20-13:25:14, 13:28:20-13:28:52:** sits down and stands up again and again
* **13:31:06-13:37:19:** follows and stands, "веди" is not understood
* **13:52:36-13:54:41:** the raid boss
* **13:58:45 to the end:** no party

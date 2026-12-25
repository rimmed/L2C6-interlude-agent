# playeraction20005: party in the Catacomb of the Branded, 2026-12-25 evening

A live player as the warcryer (chants, melee) with the same two agents as in `playeraction20004`: a dark elf tank and a
blade dancer, now with the tactics (`l2_agent/tactics`) switched on. No LLM: the agents play and talk by rules. Party logs
are numbered from `20001` (solo logs `1xxxx`). Times are UTC.

* **Session of the live player** (`accounting0.log` of the game server): Urkesh logged in 18:50:34, logged out 19:39:43
  (49.2 min), no relogs
* **Agents:** Drelvath logged in 18:50:44, Vexara 18:50:52; both relogged at 19:08:10-19:08:18 (see below). They stayed
  after the player had left; that is not in the log
* **Place:** Catacomb of the Branded: room 7 (eight level 45-47 monsters: Lith / Gigant Commander, Grave Overlord /
  Priest), rooms 13, 1 and 4 on the way, from 19:08:46 room 7 only
* **Characters:**
  * Urkesh - Warcryer (class 52), level 49, **the live player** (chants on the party, axe in melee)
  * Drelvath - Shillien Knight (class 33), 51, agent (tank, leads the party, pulls)
  * Vexara - Blade Dancer (class 34), 52, agent (damage, dances)
* **Counts (server log):** kills 112: Vexara 50, Drelvath 47, Urkesh 15. No deaths; the tank fell to 9 % HP at 18:58:44

## Files

* `../playeraction20005.log` - the server's PlayerActionLogger lines of the three characters from the login to the logout
  of Urkesh, 15 752 lines (Drelvath 6 529, Vexara 5 723, Urkesh 3 500), unchanged. The login of each character (gear,
  skills) is in it
* `agents/` - the agents' side from their login to the logout of Urkesh: `<Name>.events.jsonl`, `<Name>.tuning.json`,
  `dialogs.jsonl` (the chat of the society). The files of commands were cleared at the relog and are not here

## Interventions

| Time | What |
| --- | --- |
| 18:50:21-18:51:16 | a comparison of the tactics with these agents is broken off; both log out, are put beside Urkesh with full HP and MP and log in; party, tactics on, code `7e217631` |
| 18:52:06 | GM: soulshots (C) +600 to Drelvath, +1 700 to Vexara |
| 18:58:07, 18:58:28 | GM: +2 000 soulshots and +150 Greater Healing Potions to Urkesh, who had none left |
| 19:02:15-19:08:40 | a helper outside the agents answers trade requests of Urkesh through the mind's commands. Requests at 18:59:38, 19:00:03, 19:00:37 and 19:01:22 had been left without an answer |
| 19:05:04-19:05:12 | through it Drelvath takes 100 Greater Healing Potions of Urkesh |
| 19:08:00-19:08:40 | outside of a fight both agents relog where they stand, with new code: `7e217631` and `893b8a19` (the party stays with a member that stays in a room), `bea99e4e` (trades of the party are taken by the agents); the helper is stopped |
| 19:17:48 | GM: soulshots +2 000 to Drelvath, +1 300 to Vexara |
| 19:34:52 | GM: soulshots +1 700 to Drelvath, +1 500 to Vexara |

Fixed after the game: `88699eb4` (two agents that ask each other for a trade at once).

## For training: do not learn these

* **18:51-19:08:** a party of three in rooms too strong for it, up to five monsters at once, three fights lost without a
  death. **The even part is 19:08:40-19:39:43, room 7:** 84 kills in 31.1 min, no deaths, the tank never below 69 %
* **18:53:34-18:54:23: to and fro.** The agents left room 7 for room 13, came back for the player and left again, twice,
  with full HP and monsters around the player
* **18:59:38-19:01:36:** the player offers potions and nobody answers
* **19:17:02-19:17:43:** both agents stand for a deal of soulshots that does not open
* **19:18:56-19:23:07, whispers:** "сек, афк" of the agents to each other, five times, is an answer to an answer, not a talk

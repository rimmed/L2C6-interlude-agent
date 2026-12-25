# playeraction20004: party in the Catacomb of the Branded, 2026-12-25

A live player as the warcryer (chants, melee) with two agents: a dark elf tank and a blade dancer. No LLM: the agents
play and talk by rules. Party logs are numbered from `20001` (solo logs `1xxxx`). Times are UTC.

* **Session of the live player** (`accounting0.log` of the game server): Urkesh logged in 08:21:27, logged out 10:05:26
  (104.0 min), no relogs
* **Agents:** Drelvath logged in 08:10:16, Vexara 08:10:22; both relogged 08:37, 08:41 and 09:05 (see below). They stayed
  after the player had left; that is not in the log
* **Place:** Catacomb of the Branded: small rooms, then room 7 (eight level 45-47 monsters: Lith / Gigant Commander, Grave
  Overlord / Priest), room 13 and room 7 again
* **Characters:**
  * Urkesh - Warcryer (class 52), level 48 -> 49, **the live player** (chants on the party, axe in melee)
  * Drelvath - Shillien Knight (class 33), 50, agent (tank, leads the party, pulls)
  * Vexara - Blade Dancer (class 34), 50 -> 51, agent (damage, dances)
* **Counts (server log):** kills 192: Vexara 110, Drelvath 50, Urkesh 32. Deaths 6, all before 09:06: Drelvath 08:33:56,
  08:56:52, 09:01:26; Urkesh 08:34:28, 08:57:16; Vexara 08:36:31

## Files

* `../playeraction20004.log` - the server's PlayerActionLogger lines of the three characters, 28 034 lines (Drelvath
  11 767, Vexara 11 589, Urkesh 4 678), unchanged:
  * 08:21:27.061-10:05:26.999, the session of Urkesh: all lines, 27 933
  * before it 101 lines of the agents, from the login of each: gear, skills, a few steps and two cubics, no fight
  * the session lies in two files of the server log (rotated at 10:03:34)
* `agents/` - the agents' side from their login to the logout of Urkesh: `<Name>.events.jsonl`, `<Name>.tuning.json`,
  `dialogs.jsonl` (the chat of the society). The files of commands were cleared at the relogs and are not here

## Interventions

| Time | What |
| --- | --- |
| 08:21:54, 08:27:09 | «стій», «веди» of the player: the party waits for the chants |
| 08:32:17 | the room is chosen by hand (4): the agents did not understand «давай у цій кімнаті будемо» |
| 08:33:14 | the same for room 7 («займаємо цю кімнату»). Before it, after «за мною», both agents led at once |
| 08:36-08:41 | the agents go back to the entrance after the wipe; relogs at 08:37 and 08:41, the second with new code (`28f3bf38`: one leader in place of a player, a room is kept, the way of a rest) |
| 08:42:46-08:42:49 | GM: Urkesh is raised, moved to the entrance, healed |
| 08:49:53 | room 7 is chosen by hand (the player asked for a bigger one); the party fought in room 13 on the way |
| 09:02:53 | both agents are told to stand (no more changes of rooms) |
| 09:05:47-09:06:21 | relog: Drelvath (in town after its third death) and Vexara are put beside Urkesh, HP and MP full; new code (`b09e32fa`: a cleared room is kept until the respawn, rooms of six and more monsters, one retreat a fight) |
| 09:06:33, 09:12:02 | «стійте», «веди»: rest and chants |
| 09:21-09:27 | the player shares its soulshots: 1 400 to Drelvath, 368 to Vexara; 150 from Drelvath to Vexara |
| 09:30:15-09:30:28 | GM: +2 000 soulshots (C) each to Drelvath and Vexara |
| 09:32:18 | GM: +2 000 soulshots to Urkesh, which had none left |
| **09:36:31-09:47:02** | **the player is away (AFK)**: the agents fight on (25 kills) |
| 09:52:47 | GM: +2 000 soulshots each to Drelvath and Vexara |

The changes of the code after `b09e32fa` were not in this game.

## For training: do not learn these

* **08:33-09:06:** two lost fights in rooms too strong for the party (up to eight monsters at once), agents running between
  rooms, the regroupings. **The even part is 09:12-10:05:26, room 7** (until 09:14:45 room 4): 132 kills in 53.4 min, no deaths
* **The agents sometimes went to a respawned monster at once**: Drelvath took 8 of 96 as a target within 1 s of its
  appearance, Vexara 2 of 96, the player 0 of 71 (only where the log is dense enough to date the appearance)
* **Rests at high HP** (75-89 %) while monsters of the room were alive: 14 between 09:12 and 09:59, about 285 s
* The AFK time and the idle time around it are not a choice of the player
